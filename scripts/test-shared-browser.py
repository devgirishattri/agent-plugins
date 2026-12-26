#!/usr/bin/env python3
"""Check opt-in DevTools sharing through both workspace CLIs with private fixtures."""
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins/session-workspace/scripts"))
import tmux_sandbox  # noqa: E402

PACKAGE = "chrome-devtools-mcp@1.8.0"

CHROME = r'''
from http.server import BaseHTTPRequestHandler, HTTPServer
import json, os, signal, sys, time

def slow_stop(*_):
    time.sleep(.6)
    sys.exit(0)

signal.signal(signal.SIGTERM, slow_stop)

port = int(next(a.split("=", 1)[1] for a in sys.argv if a.startswith("--remote-debugging-port=")))
class Chrome(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/json/version":
            return self.send_error(404)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"Browser": "chrome/1", "webSocketDebuggerUrl":
            f"ws://127.0.0.1:{port}/devtools/browser/{os.getpid()}"}).encode())

HTTPServer(("127.0.0.1", port), Chrome).serve_forever()
'''

NPX = r'''
import json, os, sys
from pathlib import Path

with Path(__file__).with_suffix(".log").open("a") as log:
    print(json.dumps([os.getpid(), *sys.argv[1:]]), file=log)
for line in sys.stdin:
    req = json.loads(line)
    if "id" not in req:
        continue
    if req["method"] == "initialize":
        result = {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}},
                  "serverInfo": {"name": "fake", "version": "1.8.0"}}
    elif req["method"] == "tools/list":
        result = {"tools": [{"name": "navigate_page", "inputSchema": {
            "type": "object", "properties": {"pageId": {"type": "number"}}, "required": ["pageId"]}}]}
    elif req["method"] == "tools/call":
        page = req["params"]["arguments"]["pageId"]
        result = {"content": [{"type": "text", "text": f"{os.getpid()}/{page}"}]}
    else:
        raise ValueError(req["method"])
    print(json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": result}), flush=True)
'''


def browser(port=9324, **fields):
    return dict(port=port, chrome_program="fake-chrome", mcp_package=PACKAGE, **fields)


def free_ports():
    with socket.socket() as one, socket.socket() as two:
        one.bind(("127.0.0.1", 0))
        two.bind(("127.0.0.1", 0))
        return one.getsockname()[1], two.getsockname()[1]


class Cases:
    def setUp(self):
        self.box = tmux_sandbox.Sandbox(agent_stubs=True)
        self.addCleanup(self.box.teardown)
        self.root = self.box.root
        self.env = self.box.env({"PATH": os.environ["PATH"], "LANG": "en_US.UTF-8"})
        self.env.update(XDG_STATE_HOME=str(self.root / "state"), TMPDIR=str(self.box.tmpdir),
                        SESSION_WORKSPACE_STOP_GRACE_SECONDS="0", SESSION_WORKSPACE_AGENT_READY_TIMEOUT="12",
                        SESSION_WORKSPACE_AGENT_READY_SETTLE_MS="200", PYTHONDONTWRITEBYTECODE="1")
        self.config = self.root / ".agent-workspace/workspace.json"
        self.config.parent.mkdir()
        self.layout = {"project": "sample", "browser": browser()}
        for name, body in [("npx", NPX), ("fake-chrome", CHROME)]:
            exe = self.box.bin / name
            exe.write_text("#!/usr/bin/env python3\n" + body)
            exe.chmod(0o700)
        for provider, prompt in (("codex", "›"), ("claude", "❯")):
            (self.box.bin / provider).write_text(f"#!/bin/sh\nprintf 'stand-in agent\\n\\n{prompt} \\n'\nexec sleep 180\n")
        self.starts = self.box.bin / "npx.log"

    def cli(self, *args, reject=False):
        self.config.write_text(json.dumps(self.layout))
        cmd = ["bash", str(self.scripts / "workspace.sh"), *args, "--config", str(self.config)]
        run = subprocess.run(cmd, env=self.env, cwd=self.root, timeout=120, text=True, capture_output=True)
        self.assertEqual(run.returncode != 0, reject, run.stdout + run.stderr)
        return run.stdout

    def launches(self, count):
        rows = self.starts.read_text().splitlines()
        self.assertEqual(len(rows), count)
        port = self.layout["browser"]["port"]
        pids = []
        for row in rows:
            pid, *args = json.loads(row)
            self.assertEqual(args, ["-y", PACKAGE, f"--browser-url=http://127.0.0.1:{port}",
                                    "--page-id-routing", "--no-usage-statistics", "--no-performance-crux",
                                    "--redact-network-headers"])
            pids.append(pid)
        return pids

    def test_default_and_opt_in(self):
        preview = json.loads(self.cli("browser-config", "--json"))
        self.assertEqual(preview["claude"]["entry"], {
            "type": "stdio", "command": "npx", "args": ["-y", PACKAGE, "--browser-url=http://127.0.0.1:9324"]})
        self.assertIn('command = "npx"', preview["codex"]["block"])
        self.assertIn(f'args = ["-y", "{PACKAGE}", "--browser-url=http://127.0.0.1:9324"]',
                      preview["codex"]["block"])
        self.layout["browser"]["mcp_port"] = 9931
        self.check_http(9931)
        self.assertFalse(self.starts.exists())
        self.assertFalse((self.root / ".mcp.json").exists())
        self.assertFalse((self.root / ".codex/config.toml").exists())
        unmanaged = '{"mcpServers":{"chrome-devtools":{"command":"local"}}}'
        (self.root / ".mcp.json").write_text(unmanaged)
        self.cli("browser-config", "--apply", reject=True)
        self.assertEqual((self.root / ".mcp.json").read_text(), unmanaged)
        self.assertFalse((self.root / ".codex/config.toml").exists())
        self.assertFalse(self.starts.exists())

    def check_http(self, port, *args):
        raw = self.cli("browser-config", "--json", *args)
        url = f"http://127.0.0.1:{port}/mcp"
        preview = json.loads(raw)
        entry = preview["claude"]["entry"]
        self.assertEqual((entry["type"], entry["url"]), ("http", url))
        self.assertTrue(entry["headersHelper"])
        self.assertIn(url, preview["codex"]["block"])
        self.assertIn("http_headers_helper", preview["codex"]["block"])
        self.assertIn(entry["headersHelper"], preview["codex"]["block"])
        self.assertNotIn("npx", raw)
        self.assertNotIn("Bearer ", raw)

    def test_versioned_browser(self):
        self.layout = json.loads((self.scripts / "fixtures/valid/browser.json").read_text())
        cdp, mcp = free_ports()
        self.layout["browser"].update(browser(cdp, mcp_port=mcp))
        self.assertEqual(json.loads(self.cli("plan", "--json"))["browser"]["mcp_port"], mcp)
        self.check_http(mcp)
        # The v1 plan has only .browser. A launcher reading .browsers[]
        # alone would launch Chrome successfully and silently omit DevTools.
        self.cli("start", "browser", "--no-attach")
        self.launches(1)
        self.cli("stop", "browser", "--confirmed", "--no-save")
        self.layout["browser"]["mcp_port"] = self.layout["browser"]["port"]
        self.cli("plan", "--json", reject=True)

    def assert_listening(self, listener):
        # macOS exposes SO_ACCEPTCONN but can reject getsockopt with ENOPROTOOPT.
        # Accept our own probe on the original socket, past any queued port checks.
        with socket.create_connection(listener.getsockname(), timeout=2) as probe:
            deadline = time.monotonic() + 2
            while (remaining := deadline - time.monotonic()) > 0:
                listener.settimeout(remaining)
                connection, address = listener.accept()
                connection.close()
                if address == probe.getsockname():
                    return
        self.fail("the original listener did not accept the probe")

    def test_unavailable_listener_does_not_stop_another_process(self):
        cdp, mcp = free_ports()
        self.layout["browser"] = browser(cdp, mcp_port=mcp)
        self.cli("start", "browser", "--no-services", "--no-attach")
        with socket.socket() as foreign:
            foreign.bind(("127.0.0.1", mcp))
            foreign.listen()
            self.cli("restart", "browser", "--no-save", "--no-attach", reject=True)
            self.assertTrue(json.loads(self.cli("status", "browser", "--json"))[0]["session_exists"])
            self.assert_listening(foreign)
            self.assertFalse(self.starts.exists())
        self.cli("stop", "browser", "--confirmed", "--no-save")

    def test_unclaimed_browser_can_stop(self):
        cdp, mcp = free_ports()
        claims = Path(self.env["XDG_STATE_HOME"]) / "session-workspace/browser-ports"
        claims.mkdir(parents=True, exist_ok=True)
        owner = claims / str(cdp)
        owner.write_text("other\n")
        with socket.socket() as foreign:
            foreign.bind(("127.0.0.1", cdp))
            foreign.listen()
            for fields in ({}, {"mcp_port": mcp}):
                with self.subTest(fields=fields):
                    self.layout["browser"] = browser(cdp, **fields)
                    self.cli("start", "browser", "--no-services", "--no-attach")
                    self.cli("stop", "browser", "--confirmed", "--no-save")
                    self.assertEqual(owner.read_text(), "other\n")
                    self.assert_listening(foreign)

    def test_distinct_profiles_and_ports(self):
        first = browser(session_id="first", mcp_port=9931)
        second = browser(9325, session_id="second", mcp_server_name="second", mcp_port=9932)
        self.layout = {"project": "sample", "browsers": [first, second],
                       "services": {"main": {"port": 8123, "command": ["sleep", "10"]}}}
        browsers = json.loads(self.cli("plan", "--json"))["browsers"]
        self.assertEqual([b["mcp_port"] for b in browsers], [9931, 9932])
        self.assertNotEqual(browsers[0]["profile_dir"], browsers[1]["profile_dir"])
        for b in browsers:
            self.check_http(b["mcp_port"], "--browser", b["session_id"])
        for invalid in [0, 65536, True, None, 1.25, "9931", 8123, 9324, 9325, 9932]:
            with self.subTest(invalid=invalid):
                first["mcp_port"] = invalid
                self.cli("plan", "--json", reject=True)

    def rpc(self, method, *, reject_headers=None, **params):
        transport = HTTPConnection("127.0.0.1", self.layout["browser"]["mcp_port"], timeout=5)
        try:
            payload = {"jsonrpc": "2.0", "id": 7, "method": method, "params": params}
            headers = self.headers if reject_headers is None else reject_headers
            transport.request("POST", "/mcp", json.dumps(payload), headers)
            response = transport.getresponse()
            if reject_headers is not None:
                self.assertEqual(response.status, 403)
                return
            self.assertEqual(response.status, 200)
            message = json.load(response)
            self.assertEqual(message["id"], 7)
            return message
        finally:
            transport.close()

    def test_agent_before_browser_and_reuse_after_restart(self):
        cdp, mcp = free_ports()
        self.layout["browser"] = browser(cdp, mcp_port=mcp)
        self.layout["runtimes"] = {"orchestrator": self.runtime}
        unrelated = {"other": {"command": "stand-in"}}
        (self.root / ".mcp.json").write_text(json.dumps({"mcpServers": unrelated}))
        self.cli("browser-config", "--apply")
        servers = json.loads((self.root / ".mcp.json").read_text())["mcpServers"]
        self.assertEqual(servers["other"], unrelated["other"])
        self.assertIn(f"http://127.0.0.1:{mcp}/mcp", (self.root / ".codex/config.toml").read_text())
        discovery, = self.launches(1)
        self.cli("start", "development", "--no-attach")
        self.assertEqual(self.launches(1), [discovery])
        server = servers["chrome-devtools"]
        public = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}

        def initialize(client):
            helper = subprocess.run(["bash", "-c", server["headersHelper"]], env=self.env, cwd=self.root,
                                    capture_output=True, check=True, text=True, timeout=5)
            self.headers = {**public, **json.loads(helper.stdout)}
            init = self.rpc("initialize", protocolVersion="2025-11-25", capabilities={},
                            clientInfo={"name": client, "version": "1"})
            self.assertIn("tools", init["result"]["capabilities"])

        initialize("first")
        self.assertEqual(self.rpc("tools/list")["result"]["tools"][0]["name"], "navigate_page")
        self.rpc("tools/list", reject_headers=public)
        self.rpc("tools/list", reject_headers={**self.headers, "Origin": "https://example.invalid"})

        def navigate(page):
            return self.rpc("tools/call", name="navigate_page", arguments={"pageId": page})

        def offline():
            result = navigate(8)
            self.assertTrue("error" in result or result["result"].get("isError"))
            with socket.socket() as probe:
                self.assertNotEqual(probe.connect_ex(("127.0.0.1", cdp)), 0)

        offline()
        self.cli("start", "browser", "--no-attach")
        row, = json.loads(self.cli("status", "browser", "--json"))
        self.assertEqual(row["readiness"], "ready")
        self.assertTrue(row["endpoint"]["mcp_ready"])
        self.assertEqual(row["endpoint"]["mcp_port"], mcp)
        _, pid = self.launches(2)
        self.assertEqual(navigate(8)["result"]["content"][0]["text"], f"{pid}/8")
        self.cli("start", "development-2", "--no-attach")
        initialize("second")
        self.cli("start", "browser", "--no-attach")
        self.assertEqual(navigate(5)["result"]["content"][0]["text"], f"{pid}/5")
        self.assertEqual(self.launches(2), [discovery, pid])
        self.cli("restart", "browser", "--no-save", "--no-attach")
        _, _, new_pid = self.launches(3)
        self.assertNotEqual(new_pid, pid)
        self.assertEqual(navigate(8)["result"]["content"][0]["text"], f"{new_pid}/8")
        self.cli("stop", "browser", "--confirmed", "--no-save")
        for child in (pid, new_pid):
            for _ in range(50):
                try:
                    os.kill(child, 0)
                except ProcessLookupError:
                    break
                time.sleep(0.1)
            else:
                self.fail("DevTools process still alive after stop")
        offline()
        self.assertEqual(self.launches(3), [discovery, pid, new_pid])


class Claude(Cases, unittest.TestCase):
    scripts = ROOT / "plugins/session-workspace/scripts"
    runtime = "claude"


class Codex(Cases, unittest.TestCase):
    scripts = ROOT / "codex/plugins/session-workspace/scripts"
    runtime = "codex"


if __name__ == "__main__":
    unittest.main()
