"""Authenticated loopback discovery for managed panes, with a browser-owned backend.

The public listener has no launch or shutdown RPC. Only the browser pane runs
Chrome and DevTools. Its private Unix socket disappears with the pane. Each
tool request opens a fresh connection, so stopped clients need no reconnect.
"""
import contextlib
import fcntl
import hashlib
import hmac
import http.client
import http.server
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time

SCRIPT = Path(__file__).resolve()
sys.path.insert(0, str(SCRIPT.parent))
from browser_backend import Backend

HOST = "127.0.0.1"
CHANNEL = "devtools.sock"  # Relative to a private cwd, including on macOS.
LIMIT = 1024 * 1024
TIMEOUT = 65


def state(root, port, mcp, package):
    key = hashlib.sha256(json.dumps([os.path.realpath(root), int(port), int(mcp), package]).encode()).hexdigest()
    return Path(".local/state/session-workspace") / ("mcp-" + key[:32])


def enter(directory, create):
    path = Path.home() / directory
    if create:
        path.mkdir(parents=True, mode=0o700, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise RuntimeError("unsafe MCP state directory")
    os.chdir(path)


def write_json(name, data):
    with tempfile.NamedTemporaryFile(mode="w", dir=".", delete=False) as out:
        json.dump(data, out)
    os.replace(out.name, name)


@contextlib.contextmanager
def lock(name, wait=True):
    with open(name, "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        yield


def unavailable(message):
    return {"isError": True, "content": [{"type": "text", "text": message}]}


def forward(params):
    # No automatic retries. In particular a write may have completed even
    # when its result was lost during browser shutdown.
    try:
        with socket.socket(socket.AF_UNIX) as stream:
            stream.settimeout(1)
            stream.connect(CHANNEL)
            stream.settimeout(TIMEOUT)
            # Calls in the local backlog must expire before the 60 second
            # upstream timeout can outlive the client-facing deadline.
            stream.sendall(json.dumps([time.monotonic() + 4, params]).encode() + b"\n")
            with stream.makefile("rb") as inp:
                return json.loads(inp.readline(32 * LIMIT))
    except (FileNotFoundError, ConnectionRefusedError):
        return unavailable("Workspace browser offline. Start its browser pane first.")
    except (OSError, ValueError):
        return unavailable("DevTools response unavailable. Check the outcome before retrying.")


class Handler(http.server.BaseHTTPRequestHandler):
    # No request logging, including headers, URLs or page content.
    def log_message(self, *args):
        pass

    def respond(self, status, obj=None):
        body = b"" if obj is None else json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        if body:
            self.send_header("Content-Type", "application/json")
        if status == 405:
            self.send_header("Allow", "POST")
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        return (self.path == "/mcp" and
                self.headers.get_all("Host") == [self.server.host] and
                "Origin" not in self.headers and
                hmac.compare_digest(self.headers.get("Authorization", "").encode(), self.server.auth))

    def do_GET(self):
        self.respond(405 if self.allowed() else 403)

    do_DELETE = do_GET

    def do_POST(self):
        if not self.allowed():
            return self.respond(403)
        if self.headers.get_content_type() != "application/json":
            return self.respond(415)
        try:
            size = int(self.headers.get("Content-Length", "-1"))
            if not 0 < size <= LIMIT or "Transfer-Encoding" in self.headers:
                return self.respond(413)
            request = json.loads(self.rfile.read(size))
            if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
                return self.respond(400)
            method, params = request.get("method"), request.get("params", {})
            if not isinstance(method, str) or not isinstance(params, dict):
                return self.respond(400)
        except (ValueError, RecursionError):
            return self.respond(400)
        if "id" not in request:
            return self.respond(202 if method.startswith("notifications/") else 400)
        response = {"jsonrpc": "2.0", "id": request["id"]}
        if method == "initialize":
            version = params.get("protocolVersion")
            response["result"] = {
                "protocolVersion": version if version in ("2025-03-26", "2025-06-18") else "2025-11-25",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "workspace-browser", "version": "1"},
            }
        elif method == "ping":
            response["result"] = {}
        elif method == "tools/list":
            response["result"] = self.server.catalog
        elif method == "tools/call":
            response["result"] = forward(params)
        else:
            response["error"] = {"code": -32601, "message": "Method not found"}
        self.respond(200, response)


class Gateway(http.server.ThreadingHTTPServer):
    slots = threading.BoundedSemaphore(32)

    def process_request(self, request, client_address):
        if not self.slots.acquire(False):
            self.shutdown_request(request)
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def get_request(self):
        conn, addr = super().get_request()
        conn.settimeout(10)
        return conn, addr

    def handle_error(self, request, client_address):
        # A disconnected client must not expose request details in a traceback.
        pass


def active():
    for pid in Path(".").glob("user-[0-9]*"):
        try:
            os.kill(int(pid.name[5:]), 0)
            return True
        except ProcessLookupError:
            pid.unlink(missing_ok=True)
    return False


def serve(port):
    with lock("gateway.lock", wait=False), Gateway((HOST, port), Handler) as http:
        http.host = f"{HOST}:{port}"
        http.catalog = json.loads(Path("catalog.json").read_text())
        token = "Bearer " + secrets.token_hex(32)
        http.auth = token.encode()
        write_json("headers.json", {"Authorization": token})
        http.timeout = 1
        while True:
            http.handle_request()
            if not active():
                with lock("join.lock"):
                    if not active():
                        http.server_close()
                        Path("headers.json").unlink(missing_ok=True)
                        return


def gateway_running():
    # Only trust our private lifetime lock. Never send credentials when
    # testing whether another process occupies the configured TCP port.
    if not Path("headers.json").is_file() or not Path("gateway.lock").exists():
        return False
    try:
        with open("gateway.lock", "r") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return False
    except BlockingIOError:
        return Path("headers.json").is_file()


def join(port):
    # Join before exec so the lease follows the actual pane process. PIDs
    # only bound the lifetime of the listener. They are never signalled.
    with lock("join.lock"):
        Path(f"user-{os.getpid()}").touch()
        if gateway_running():
            return
        Path("headers.json").unlink(missing_ok=True)
        proc = subprocess.Popen([sys.executable, "-IB", str(SCRIPT), "serve", str(port)],
                                env={"HOME": str(Path.home())}, start_new_session=True,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        for _ in range(100):
            if proc.poll() is not None:
                raise RuntimeError(f"cannot start MCP listener on {HOST}:{port}, check port and catalog")
            if gateway_running():
                return
            time.sleep(.025)
        raise RuntimeError("MCP listener startup timed out")


def free_port(port):
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind((HOST, port))


def wait_stopped(port):
    # tmux can remove the pane before the supervisor finishes cleanup.
    # A released lock alone does not prove the endpoint was freed.
    for _ in range(80):
        try:
            with lock("browser.lock", wait=False):
                free_port(port)
                return
        except OSError:
            time.sleep(.1)
    raise RuntimeError("could not confirm browser cleanup, check the managed pane and CDP port")


def cdp_ready(port):
    client = http.client.HTTPConnection(HOST, port, timeout=.5)
    try:
        client.request("GET", "/json/version")
        data = json.loads(client.getresponse().read(65536))
        return (isinstance(data, dict) and isinstance(data.get("Browser"), str)
                and str(data.get("webSocketDebuggerUrl")).startswith(f"ws://{HOST}:{port}/devtools/browser/"))
    except (OSError, ValueError, http.client.HTTPException):
        return False
    finally:
        client.close()


def handle_tool(conn, backend):
    conn.settimeout(5)
    with conn.makefile("rb") as inp:
        raw = inp.readline(8 * LIMIT)
    if not raw:
        return
    try:
        expires, params = json.loads(raw)
        if time.monotonic() > expires:
            result = unavailable("DevTools busy. This request was not started.")
        else:
            result = backend.call(params)
    except ValueError:
        result = unavailable("Invalid tool call. Check the tool name, arguments and pageId.")
    except RuntimeError:
        result = unavailable("DevTools call failed. Check the outcome before retrying.")
    conn.sendall(json.dumps(result).encode() + b"\n")


def run_browser(package, port, mcp, command, cwd):
    # Limit termination to our own direct child and the backend it owns.
    def stop(*_):
        for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, signal.SIG_IGN)
        raise SystemExit(0)

    for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, stop)
    with lock("browser.lock", wait=False):
        free_port(port)
        chrome = subprocess.Popen(command, cwd=cwd, start_new_session=True)
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if chrome.poll() is not None:
                    raise RuntimeError("Chrome exited before readiness")
                if cdp_ready(port):
                    break
                time.sleep(.1)
            else:
                raise RuntimeError("Chrome did not become ready")
            with Backend(package, port) as backend, socket.socket(socket.AF_UNIX) as channel:
                if chrome.poll() is not None:
                    raise RuntimeError("Chrome exited during MCP startup")
                write_json("catalog.json", backend.catalog)
                join(mcp)
                Path(CHANNEL).unlink(missing_ok=True)
                channel.bind(CHANNEL)
                channel.listen(16)
                channel.settimeout(.5)
                while chrome.poll() is None and backend.alive() and gateway_running():
                    try:
                        conn, _ = channel.accept()
                    except socket.timeout:
                        continue
                    with conn, contextlib.suppress(BrokenPipeError, ConnectionResetError, socket.timeout):
                        handle_tool(conn, backend)
                raise RuntimeError("browser or DevTools service exited")
        finally:
            Path(CHANNEL).unlink(missing_ok=True)
            if chrome.poll() is None:
                chrome.terminate()
                try:
                    chrome.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    chrome.kill()
                    chrome.wait()


def main(action, *args):
    if action == "serve":
        serve(int(args[0]))
        return
    cwd = os.getcwd()
    if action == "agent":
        root, bindings, *command = args
        mask = os.umask(0o077)
        for spec in json.loads(bindings):
            enter(state(root, *spec), True)
            if Path("catalog.json").exists():
                join(int(spec[1]))
            else:
                print("Shared browser discovery needs browser-config --apply before agent startup.", file=sys.stderr)
        os.chdir(cwd)
        os.umask(mask)
        os.execvp(command[0], command)
    root, port, mcp, package, *command = args
    directory = state(root, port, mcp, package)
    if action == "headers":
        print(f'cat "$HOME/{directory}/headers.json"')
        return
    os.umask(0o077)
    if action == "check":
        if (Path.home() / directory).exists():
            enter(directory, False)
            if gateway_running():
                return
        try:
            free_port(int(mcp))
        except OSError as exc:
            raise RuntimeError(f"MCP port {mcp} unavailable. Check the listener or select a different port.") from exc
        return
    if action == "stopped" and not (Path.home() / directory).exists():
        free_port(int(port))  # A suppressed pane never created its state.
        return
    enter(directory, action in ("prepare", "browser"))
    if action == "stopped":
        wait_stopped(int(port))
    elif action == "prepare":
        if not Path("catalog.json").is_file():
            with lock("browser.lock", wait=False):
                with Backend(package, int(port)) as backend:
                    catalog = backend.catalog
                write_json("catalog.json", catalog)
    elif action == "browser":
        run_browser(package, int(port), int(mcp), command, cwd)
    elif action in ("ready", "wait"):
        for _ in range(400 if action == "wait" else 1):
            if gateway_running() and Path(CHANNEL).is_socket():
                with socket.socket(socket.AF_UNIX) as s:
                    s.settimeout(.5)
                    s.connect(CHANNEL)
                return
            if action == "wait":
                time.sleep(.1)
        raise RuntimeError("shared DevTools backend unavailable")
    else:
        raise ValueError("unknown browser action")


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except (OSError, RuntimeError, ValueError) as exc:
        sys.exit(f"Shared browser: {exc}")
