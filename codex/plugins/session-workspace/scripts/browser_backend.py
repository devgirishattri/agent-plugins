"""One supervised DevTools stdio connection per shared browser (Python 3.9+)."""
from contextlib import ExitStack, suppress
import errno
import json
import os
from pathlib import Path
import re
import select
import selectors
import signal
import subprocess
import sys
import tempfile
import threading
import time


PROTOCOL = "2025-11-25"
START_TIMEOUT = 30
CALL_TIMEOUT = 60
MAX_REQUEST = 1024 * 1024
MAX_RESPONSE = 16 * MAX_REQUEST
GLOBAL_TOOLS = {"new_page", "list_pages"}


def _exited(proc):
    """Observe exit without releasing the PID. Older macOS Python lacks waitid."""
    if proc.returncode is not None:
        raise ChildProcessError("DevTools group leader was already reaped")
    if hasattr(os, "waitid") and hasattr(os, "WNOWAIT"):
        return os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None
    return None


def _darwin_zombie_group(proc):
    # Darwin excludes zombies from killpg, even for signal zero. Confirm both
    # that our child exited and that no other group member remains before wait().
    try:
        import ctypes

        exited = _exited(proc)
        if exited is None:
            state = subprocess.check_output(
                ["/bin/ps", "-p", str(proc.pid), "-o", "stat="], env={"LC_ALL": "C"},
                stderr=subprocess.DEVNULL, timeout=1)
            exited = state.strip().startswith(b"Z")
        if not exited:
            return False
        # proc_listpgrppids counts PIDs, including zombies. Two slots suffice
        # to distinguish the sole leader from any larger (even truncated) group.
        members = (ctypes.c_int * 2)()
        query = ctypes.CDLL("/usr/lib/libproc.dylib").proc_listpgrppids
        query.argtypes = (ctypes.c_int, ctypes.c_void_p, ctypes.c_int)
        query.restype = ctypes.c_int
        return query(proc.pid, members, ctypes.sizeof(members)) == 1 and members[0] == proc.pid
    except (ImportError, AttributeError, OSError, subprocess.SubprocessError):
        return False


def _stop_group(proc):
    for sig in (signal.SIGTERM, signal.SIGKILL):
        _exited(proc)  # A zombie reserves its PID. A reaped child no longer does.
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            return
        except PermissionError as exc:
            if sys.platform == "darwin" and exc.errno == errno.EPERM and _darwin_zombie_group(proc):
                return
            raise
        if sig == signal.SIGTERM:
            time.sleep(0.2)


def _close_child(proc):
    # Reap only after the final group signal. Finish both pipes on errors too.
    try:
        with ExitStack() as cleanup:
            cleanup.callback(proc.stdout.close)
            cleanup.callback(_stop_group, proc)
            proc.stdin.close()
    except BaseException:
        # A live child may outlast a denied signal. Preserve the original error.
        with suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=2)
        raise
    proc.wait(timeout=2)


def _catalog(result):
    """Keep the server's schemas and annotations. Never rely on a shared current tab."""
    if not isinstance(result.get("tools"), list) or result.get("nextCursor"):
        raise RuntimeError("Expected one complete DevTools tool catalog")
    tools = {}
    for tool in result["tools"]:
        if not isinstance(tool, dict) or not isinstance(tool.get("name"), str):
            raise RuntimeError("Invalid DevTools tool descriptor")
        name = tool["name"]
        if name == "select_page":
            continue
        schema = tool.get("inputSchema")
        if name in tools or not isinstance(schema, dict):
            raise RuntimeError("Invalid or duplicate DevTools tool")
        if name not in GLOBAL_TOOLS:
            required = schema.get("required")
            properties = schema.get("properties")
            page = properties.get("pageId") if isinstance(properties, dict) else None
            if (not isinstance(required, list) or "pageId" not in required
                    or not isinstance(page, dict) or page.get("type") not in ("integer", "number")):
                raise RuntimeError("Shared DevTools requires explicit pageId routing")
        tools[name] = tool
    if "navigate_page" not in tools:
        raise RuntimeError("Shared DevTools requires navigate_page with pageId")
    return {"tools": list(tools.values())}


class Backend:
    """Serialize calls over one pipe. An interrupted exchange is never replayed."""

    def __init__(self, package, port):
        pin = re.fullmatch(r"chrome-devtools-mcp@([0-9]+\.[0-9]+\.[0-9]+)([-.][A-Za-z0-9.]+)?", package)
        if not pin:
            raise ValueError("DevTools needs an exact package version")
        version = tuple(map(int, pin[1].split(".")))
        if version < (1, 8, 0) or (version == (1, 8, 0) and pin[2]):
            raise ValueError("Shared DevTools requires chrome-devtools-mcp 1.8.0 or later "
                             "for page routing and header redaction")
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("Invalid browser port")
        self.argv = ["npx", "-y", package, f"--browser-url=http://127.0.0.1:{port}",
                     "--page-id-routing", "--no-usage-statistics", "--no-performance-crux",
                     "--redact-network-headers"]
        self._serial = threading.Lock()
        self._closing = threading.Lock()
        self._process = None
        self._scratch = None
        self._next = 0

    def __enter__(self):
        if self._process is not None:
            raise RuntimeError("DevTools already running")
        deadline = time.monotonic() + START_TIMEOUT
        self._pending = bytearray()
        self._scratch = tempfile.TemporaryDirectory()
        try:
            # Never run npx inside a checkout. Keep npm's download cache, but
            # do not pass on agent credentials, project settings or user npmrc.
            env = {"PATH": os.environ.get("PATH", os.defpath),
                   "HOME": self._scratch.name, "TMPDIR": self._scratch.name,
                   "npm_config_cache": str(Path.home() / ".npm"),
                   "npm_config_ignore_scripts": "true", "npm_config_prefer_offline": "true",
                   "npm_config_update_notifier": "false", "npm_config_logs_max": "0",
                   "CHROME_DEVTOOLS_MCP_NO_UPDATE_CHECKS": "1"}
            if os.environ.get("npm_config_offline") == "true":
                env["npm_config_offline"] = "true"
            self._process = subprocess.Popen(
                self.argv, cwd=self._scratch.name, env=env, start_new_session=True,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
            os.set_blocking(self._process.stdin.fileno(), False)
            os.set_blocking(self._process.stdout.fileno(), False)
            hello = self._request("initialize", {
                "protocolVersion": PROTOCOL, "capabilities": {},
                "clientInfo": {"name": "session-workspace", "version": "1"},
            }, deadline)
            if hello.get("protocolVersion") != PROTOCOL:
                raise RuntimeError("Unsupported DevTools MCP protocol")
            self._request("notifications/initialized", {}, deadline, notify=True)
            self.catalog = _catalog(self._request("tools/list", {}, deadline))
            self._names = {tool["name"] for tool in self.catalog["tools"]}
            return self
        except BaseException:
            self.close()
            raise

    def __exit__(self, *_):
        self.close()

    def alive(self):
        # Do not reap the leader here. Its PID must remain reserved until
        # cleanup has signalled the entire private process group (including node).
        with self._closing:
            if self._process is None or self._process.stdin.closed or _exited(self._process):
                return False
            poll = select.poll()
            poll.register(self._process.stdout, 0)
            return not poll.poll(0)  # HUP or ERR even without an event mask

    def close(self):
        with self._closing:
            proc = self._process
            try:
                if proc is not None:
                    _close_child(proc)
            finally:
                # On timeout retain the handle and scratch for a later close.
                if proc is None or proc.returncode is not None:
                    self._process = None
                    if self._scratch is not None:
                        self._scratch.cleanup()
                        self._scratch = None

    def call(self, params):
        if (not isinstance(params, dict) or not isinstance(params.get("name"), str)
                or params["name"] not in self._names):
            raise ValueError("Unknown shared DevTools tool")
        args = params.get("arguments", {})
        if not isinstance(args, dict):
            raise ValueError("DevTools arguments must be an object")
        if params["name"] not in GLOBAL_TOOLS:
            page = args.get("pageId")
            if type(page) is not int or not 1 <= page <= 2**53 - 1:
                raise ValueError("Use an explicit pageId from list_pages")
        deadline = time.monotonic() + CALL_TIMEOUT
        if not self._serial.acquire(timeout=CALL_TIMEOUT):
            raise RuntimeError("Shared DevTools is busy")
        try:
            result = self._request("tools/call", params, deadline)
            if not isinstance(result.get("content"), list):
                raise RuntimeError("Missing tool result")
            return result
        finally:
            self._serial.release()

    def _request(self, method, params, deadline, notify=False):
        proc = self._process
        if proc is None or proc.stdin.closed:
            raise RuntimeError("Shared DevTools is offline")
        message = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notify:
            self._next += 1
            message["id"] = self._next
        data = json.dumps(message, allow_nan=False, separators=(",", ":")).encode() + b"\n"
        if len(data) > MAX_REQUEST:
            raise ValueError("DevTools request too large")
        if time.monotonic() >= deadline:
            raise RuntimeError("DevTools deadline elapsed before transmission")
        try:
            with selectors.DefaultSelector() as ready:
                ready.register(proc.stdin, selectors.EVENT_WRITE)
                pending = memoryview(data)
                while pending:
                    seconds = deadline - time.monotonic()
                    if seconds <= 0 or not ready.select(seconds):
                        raise TimeoutError
                    pending = pending[os.write(proc.stdin.fileno(), pending):]
                if notify:
                    return
                ready.unregister(proc.stdin)
                ready.register(proc.stdout, selectors.EVENT_READ)
                return self._response(ready, proc.stdout, deadline)
        except (OSError, ValueError, RecursionError) as exc:
            # A timeout or framing error leaves the outcome unknown. A late
            # response must not become another caller's result.
            self.close()
            raise RuntimeError("Lost DevTools response, check browser state before retrying") from exc

    def _response(self, ready, stream, deadline):
        # A single read may also contain part of the next notification.
        # Charge all traffic, including notifications, to the response limit.
        pending = self._pending
        remaining = MAX_RESPONSE - len(pending)
        offset = 0
        while time.monotonic() < deadline:
            end = pending.find(b"\n", offset)
            if end < 0:
                if remaining <= 0:
                    raise ValueError("Exceeded DevTools response limit")
                if not ready.select(max(0, deadline - time.monotonic())):
                    raise TimeoutError
                chunk = os.read(stream.fileno(), min(65536, remaining))
                if not chunk:
                    raise BrokenPipeError
                remaining -= len(chunk)
                offset = len(pending)
                pending.extend(chunk)
                continue
            reply = json.loads(pending[:end])
            del pending[:end + 1]
            offset = 0
            if not isinstance(reply, dict) or reply.get("jsonrpc") != "2.0":
                raise ValueError("Invalid DevTools response")
            if "id" not in reply and "method" in reply:  # backend notification
                continue
            if type(reply.get("id")) is not int or reply["id"] != self._next:
                raise ValueError("Unexpected DevTools response ID")
            if "error" in reply:
                raise RuntimeError("DevTools rejected the request")
            if not isinstance(reply.get("result"), dict):
                raise ValueError("Missing DevTools response")
            return reply["result"]
        raise TimeoutError
