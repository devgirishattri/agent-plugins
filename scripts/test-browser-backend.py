#!/usr/bin/env python3
"""Exercise each shared browser backend with an isolated stdio test process."""
from concurrent.futures import ThreadPoolExecutor
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "chrome-devtools-mcp@1.8.0"
FAKE = r'''#!/usr/bin/env python3
import fcntl, json, os, signal, sys, time
from pathlib import Path
root = Path(__file__).parent
case = (root / "case").read_text()


def log(value):
    with (root / "wire").open("a") as out:
        print(json.dumps(value), file=out)


log(dict(argv=sys.argv[1:], cwd=os.getcwd(), home=os.getenv("HOME"),
         secret=os.getenv("TEST_PRIVATE"), pid=os.getpid(), pgid=os.getpgrp()))
if case == "reject_flag" and "--redact-network-headers" in sys.argv:
    sys.exit(1)
if case == "orphan":
    # Prove we can shut down a descendant even after its group leader exits.
    if os.fork():
        sys.exit(0)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    held = (root / "held").open("w")
    fcntl.flock(held, fcntl.LOCK_EX)
    log("locked")
    print("invalid", flush=True)
    time.sleep(10)
    sys.exit(1)

for line in sys.stdin:
    req = json.loads(line)
    log(req)
    if req["method"] == "notifications/initialized":
        continue
    if req["method"] == "initialize":
        result = {"protocolVersion": "2025-11-25"}
    elif req["method"] == "tools/list":
        schema = {"type": "object", "properties": {"pageId": {"type": "number"}},
                  "required": [] if case == "fallback" else ["pageId"]}
        result = {"tools": [
            {"name": "select_page", "inputSchema": schema},
            {"name": "navigate_page", "inputSchema": schema, "annotations": {"readOnlyHint": False}},
            {"name": "list_pages", "inputSchema": {"type": "object"}}]}
    else:
        if case == "hang":
            time.sleep(10)
        if case == "missing":
            sys.exit(1)
        if case == "wrong":
            req["id"] += 1
        print(json.dumps({"jsonrpc": "2.0", "method": "notifications/message"}))
        result = {"content": [{"type": "text", "text": json.dumps(req["params"])}]}
        if case == "overflow":
            result["content"][0]["text"] = "x" * 4096
    print(json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": result}), flush=True)
'''


class Cases:
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        npx = self.root / "npx"
        npx.write_text(FAKE)
        npx.chmod(0o700)
        self.mode("ok")
        clean = patch.dict(os.environ, {"HOME": str(self.root), "TEST_PRIVATE": "secret",
                                       "PATH": str(self.root) + os.pathsep + os.environ["PATH"]}, clear=True)
        clean.start()
        self.addCleanup(clean.stop)
        spec = importlib.util.spec_from_file_location(
            "browser_backend", self.tree / "session-workspace/scripts/browser_backend.py")
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)

    def mode(self, name):
        (self.root / "case").write_text(name)

    def wire(self):
        return [json.loads(line) for line in (self.root / "wire").read_text().splitlines()]

    def test_routing(self):
        with self.module.Backend(PACKAGE, 9123) as server:
            self.assertTrue(server.alive())
            startup, init, notice, discover = self.wire()
            self.assertEqual(startup["pid"], startup["pgid"])
            self.assertNotEqual(startup["pgid"], os.getpgrp())
            self.assertEqual(startup["argv"], ["-y", PACKAGE, "--browser-url=http://127.0.0.1:9123",
                                               "--page-id-routing", "--no-usage-statistics", "--no-performance-crux",
                                               "--redact-network-headers"])
            self.assertEqual(startup["cwd"], startup["home"])
            self.assertTrue(Path(startup["cwd"]).is_dir())
            self.assertIsNone(startup["secret"])
            self.assertEqual([init["method"], notice["method"], discover["method"]],
                             ["initialize", "notifications/initialized", "tools/list"])
            self.assertNotIn("id", notice)
            tools = server.catalog["tools"]
            self.assertEqual([t["name"] for t in tools], ["navigate_page", "list_pages"])
            self.assertEqual(tools[0]["annotations"], {"readOnlyHint": False})
            for bad in ({}, {"name": "select_page", "arguments": {"pageId": 1}},
                        {"name": "navigate_page"}, {"name": "navigate_page", "arguments": {"pageId": True}}):
                with self.assertRaises(ValueError):
                    server.call(bad)
            calls = [{"name": "navigate_page", "arguments": {"pageId": i}, "_meta": {"test": "å"}}
                     for i in range(1, 9)] + [{"name": "list_pages"}]
            with ThreadPoolExecutor(max_workers=4) as clients:
                results = clients.map(server.call, calls)
                self.assertEqual([json.loads(r["content"][0]["text"]) for r in results], calls)
            self.assertEqual([r["id"] for r in self.wire()[4:]], list(range(3, 3 + len(calls))))
        self.assertFalse(server.alive())
        self.assertFalse(Path(startup["cwd"]).exists())

    def test_unsupported(self):
        for package in ("chrome-devtools-mcp@latest", "other@1.2.3"):
            with self.assertRaises(ValueError):
                self.module.Backend(package, 9123)
        for version in ("0.20.0", "1.7.0", "1.8.0-rc.1"):
            with self.subTest(version=version), self.assertRaisesRegex(ValueError, "1[.]8[.]0"):
                self.module.Backend("chrome-devtools-mcp@" + version, 9123)
        newer = "chrome-devtools-mcp@1.10.0"
        self.assertEqual(self.module.Backend(newer, 9123).argv[2], newer)
        self.mode("fallback")
        with self.assertRaisesRegex(RuntimeError, "pageId"):
            with self.module.Backend(PACKAGE, 9123):
                self.fail("a package without explicit tab routing must fail startup")
        self.assertEqual(self.wire()[-1]["method"], "tools/list")

    def test_no_retry_without_redaction(self):
        self.mode("reject_flag")
        with self.assertRaises(RuntimeError):
            with self.module.Backend(PACKAGE, 9123):
                self.fail("startup succeeded without redaction")
        startup, = self.wire()
        self.assertEqual(startup["argv"].count("--redact-network-headers"), 1)

    def test_loss_never_replays(self):
        self.module.MAX_RESPONSE = 1024
        for index, case in enumerate(("ok", "missing", "wrong", "hang", "overflow"), 1):
            with self.subTest(case=case):
                self.mode(case)
                with self.module.Backend(PACKAGE, 9123) as server:
                    self.module.CALL_TIMEOUT = 0.25
                    call = {"name": "list_pages"}
                    if case == "ok":
                        self.assertIn("content", server.call(call))
                    else:
                        with self.assertRaises(RuntimeError):
                            server.call(call)
                        self.assertFalse(server.alive())
                        with self.assertRaises(RuntimeError):
                            server.call(call)
                    self.assertEqual(sum(i.get("method") == "tools/call" for i in self.wire()), index)

    def test_cleans_descendants_on_handshake_failure(self):
        self.mode("orphan")
        with self.assertRaises(RuntimeError):
            with self.module.Backend(PACKAGE, 9123):
                self.fail("malformed response accepted")
        self.assertEqual(self.wire()[-1], "locked")
        with (self.root / "held").open() as held:
            for _ in range(100):
                try:
                    fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return
                except BlockingIOError:
                    time.sleep(0.01)
        self.fail("descendant still holds its lease")


class Claude(Cases, unittest.TestCase):
    tree = ROOT / "plugins"


class Codex(Cases, unittest.TestCase):
    tree = ROOT / "codex/plugins"


if __name__ == "__main__":
    unittest.main()
