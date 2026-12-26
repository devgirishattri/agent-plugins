#!/usr/bin/env python3
"""Isolated native transcript fixtures for both copies of the usage reader."""

from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]


def load(tree):
    path = tree / "plugins/session-workspace/scripts/usage_records.py"
    spec = importlib.util.spec_from_file_location("usage_records", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


READERS = [load(ROOT), load(ROOT / "codex")]


def event(kind, **payload):
    return {"type": "event_msg", "payload": {"type": kind, **payload}}


def item(kind, **payload):
    return {"type": "response_item", "payload": {"type": kind, **payload}}


def snapshot(**tokens):
    return event("token_count", info={"total_token_usage": tokens,
                                      "last_token_usage": {"input_tokens": 9999}})


def measurements(result, key):
    return [entry[key] for entry in result["records"] if key in entry]


class UsageRecords(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "workspace"
        self.inner = self.root / "subdirectory"
        self.inner.mkdir(parents=True)
        self.outside = self.base / "workspace-other"
        self.outside.mkdir()
        self.path = self.base / "private-record.jsonl"
        self.meta = {"type": "session_meta",
                     "payload": {"id": "private-session", "cwd": str(self.root)}}
        self.usage = dict(input_tokens=10, cache_read_input_tokens=7,
                          cache_creation_input_tokens=5, output_tokens=3)
        self.bound = {"sessionId": "private-session", "cwd": str(self.inner)}

    def assistant(self, mid="private-message", **fields):
        message = {"usage": self.usage, "content": [], "id": mid}
        return {"type": "assistant", "message": message, **self.bound, **fields}

    def write(self, *rows):
        self.path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    def read(self, provider, *rows):
        self.write(*rows)
        before = self.path.read_bytes()
        result, twin = [reader.read_session(provider, self.path, self.root) for reader in READERS]
        self.assertEqual(result, twin)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertNotIn("private-", json.dumps(result))
        self.assertNotIn(str(self.base), json.dumps(result))
        self.assertRegex(result["session_id"], "^[0-9a-f]{64}$")
        ids = [record["id"] for record in result["records"]]
        self.assertEqual(len(ids), len(set(ids)))
        return result

    def reject(self, provider="codex", path=None):
        for reader in READERS:
            with self.assertRaises(ValueError) as caught:
                reader.read_session(provider, path or self.path, self.root)
            self.assertEqual(str(caught.exception), "Unsafe, unreadable or unbound provider transcript")

    def test_codex_latest_cumulative_snapshot(self):
        first = snapshot(input_tokens=4, cached_input_tokens=0, output_tokens=1)
        latest = snapshot(input_tokens=20, cached_input_tokens=12, cache_write_input_tokens=2,
                          output_tokens=5, reasoning_output_tokens=2, total_tokens=25)
        result = self.read("codex", self.meta, first, first, latest, latest, event("token_count", info=None))
        self.assertFalse(result["partial"])
        self.assertEqual(len(result["records"]), 1)
        self.assertEqual({k: v for k, v in result["records"][0].items() if k != "id"},
                         dict(input_tokens=20, cached_input_tokens=12, cache_write_tokens=2, output_tokens=5))
        regressed = self.read("codex", self.meta, latest, first)
        self.assertTrue(regressed["partial"])
        self.assertEqual(regressed["records"], result["records"])
        no_total = self.read("codex", self.meta, event("token_count", info={"last_token_usage": self.usage}))
        self.assertTrue(no_total["partial"])
        self.assertEqual(no_total["records"], [])
        # Codex can emit a synthetic full-window event after a context overflow.
        full_window = snapshot(input_tokens=0, output_tokens=0, cached_input_tokens=0, total_tokens=1000)
        self.assertEqual(self.read("codex", self.meta, full_window)["records"], [])
        self.assertEqual(self.read("codex", self.meta, latest, full_window), regressed)
        incomplete = snapshot(input_tokens=30)
        self.assertEqual(self.read("codex", self.meta, latest, incomplete), regressed)

    def test_claude_stream_aliases_retries_and_result(self):
        first = self.assistant()
        segmented = self.assistant(requestId="private-request")
        segmented["message"]["usage"] = {**self.usage, "output_tokens": 8}
        repeated = self.assistant(mid="private-fragment", requestId="private-request")
        repeated["message"]["usage"] = segmented["message"]["usage"]
        retry = self.assistant(mid="private-retry", requestId="private-next")
        total = {"type": "result", "usage": {"input_tokens": 9876}}
        result = self.read("claude", first, segmented, repeated, retry, retry, total)
        self.assertFalse(result["partial"])
        self.assertEqual(measurements(result, "input_tokens"), [22, 22])
        self.assertEqual(measurements(result, "cached_input_tokens"), [7, 7])
        self.assertEqual(measurements(result, "cache_write_tokens"), [5, 5])
        self.assertEqual(measurements(result, "output_tokens"), [8, 3])
        self.assertEqual(self.read("claude", segmented, repeated, retry)["records"], result["records"])
        self.assertEqual(measurements(self.read("claude", first, first), "input_tokens"), [22])

    def test_claude_conflicting_request_ids(self):
        first = self.assistant(requestId="private-one")
        other = self.assistant(requestId="private-two")
        self.assertEqual(measurements(self.read("claude", first, first), "input_tokens"), [22])
        self.write(first, self.assistant(), other)
        self.reject("claude")

    def test_opaque_aliases_for_cross_file_deduplication(self):
        row = self.assistant(requestId="private-request")
        stream = self.assistant(mid="private-fragment", requestId="private-request")
        expected = {"message:" + sha256(mid).hexdigest(): "request:" + sha256(b"private-request").hexdigest()
                    for mid in (b"private-message", b"private-fragment")}
        for rows in ((self.assistant(), row, stream), (row, stream, self.assistant())):
            result = self.read("claude", *rows)
            self.assertEqual(result.get("aliases"), expected)
            self.assertEqual(measurements(result, "input_tokens"), [22])
            self.assertEqual(result["records"][0]["id"], next(iter(expected.values())))
        self.assertEqual(self.read("claude", self.assistant())["aliases"], {})
        self.assertEqual(self.read("codex", self.meta)["aliases"], {})

    def test_codex_history_markers_include_zero_ordinal(self):
        usage = snapshot(input_tokens=10, cached_input_tokens=2, output_tokens=3)
        for field, value in (("history_base", {}), ("subagent_history_start_ordinal", 0),
                             ("forked_from_ordinal_exclusive", 0)):
            with self.subTest(field=field):
                meta = {**self.meta, "payload": {**self.meta["payload"], field: None}}
                control = self.read("codex", meta, usage)
                self.assertFalse(control["partial"])
                self.assertEqual(measurements(control, "input_tokens"), [10])
                meta["payload"][field] = value
                child = self.read("codex", meta, usage)
                self.assertTrue(child["partial"])
                self.assertEqual(child["records"], [])

    def test_unknowns_invalid_counters_and_actual_zeroes(self):
        for bad in (None, 0.25, -1, False, "2", 2**64):
            row = self.assistant()
            row["message"]["usage"] = {**self.usage, "cache_creation_input_tokens": bad}
            result = self.read("claude", row)
            self.assertTrue(result["partial"])
            self.assertEqual(measurements(result, "input_tokens"), [])
            self.assertEqual(measurements(result, "cache_write_tokens"), [])
            self.assertEqual(measurements(result, "output_tokens"), [3])
        missing = self.read("claude", self.assistant(mid=None))
        self.assertEqual(missing["records"], [])
        self.assertTrue(missing["partial"])
        zero = self.read("codex", self.meta, snapshot(input_tokens=0, cached_input_tokens=0, output_tokens=0))
        self.assertFalse(zero["partial"])
        self.assertEqual(measurements(zero, "output_tokens"), [0])
        self.assertEqual(measurements(zero, "cache_write_tokens"), [])
        bad_cache = self.read("codex", self.meta, snapshot(input_tokens=1, cached_input_tokens=2))
        self.assertTrue(bad_cache["partial"])
        self.assertEqual(measurements(bad_cache, "cached_input_tokens"), [])

    def test_native_calls_exclude_outputs_aggregate_and_inherited_history(self):
        call = item("function_call", call_id="private-1", name="spawn_agent")
        tool = item("custom_tool_call", call_id="private-2", name="private-tool")
        output = item("function_call_output", call_id="private-3", name="spawn_agent")
        for marker in ({"parent_thread_id": "private-parent"}, {"forked_from_id": "private-parent"},
                       {"thread_source": "subagent"},
                       {"session_id": "private-parent"},
                       {"source": {"subagent": {}}}):
            child = {**self.meta, "payload": {**self.meta["payload"], **marker}}
            result = self.read("codex", child, call, tool, snapshot(input_tokens=42))
            self.assertTrue(result["partial"])
            self.assertEqual(result["records"], [])
        codex = self.read("codex", self.meta, call, call, output, tool, tool)
        row = self.assistant()
        row["message"]["content"] = [
            {"type": "tool_use", "name": "Task", "id": "private-1"},
            {"type": "tool_use", "name": "private-tool", "id": "private-2"},
            {"type": "tool_result", "name": "Agent", "id": "private-3"}]
        claude = self.read("claude", row, row, self.assistant(mid="private-child", isSidechain=True),
                           self.assistant(mid="private-nested", agentId="private-agent"))
        self.assertTrue(claude["partial"])
        self.assertEqual(measurements(claude, "input_tokens"), [22])
        for report in (codex, claude):
            self.assertEqual(measurements(report, "agent_calls"), [1])
            self.assertEqual(measurements(report, "tool_calls"), [1])

    def test_structured_context_only(self):
        text = "private-é"
        block = [[sha256(text.encode()).hexdigest(), len(text.encode())]]
        message = item("message", role="developer", content=[{"type": "input_text", "text": text}])
        copied = item("message", role="user", content=message["payload"]["content"])
        result = self.read("codex", self.meta, message, copied, message)
        self.assertEqual(measurements(result, "contexts"), [block, block])
        attachment = {"type": "attachment", **self.bound, "uuid": "private-1",
                      "attachment": {"type": "hook_additional_context", "content": [text]}}
        copy = {**attachment, "type": "user", "uuid": "private-2"}
        duplicate = {**attachment, "uuid": "private-3"}
        result = self.read("claude", attachment, attachment, copy, duplicate)
        self.assertEqual(measurements(result, "contexts"), [block, block])

    def test_only_explicit_turn_elapsed(self):
        timed = event("task_complete", turn_id="private-turn", started_at=20, completed_at=22, duration_ms=1750)
        other = event("turn_complete", turn_id="private-other", started_at=21, completed_at=27)
        missing = event("task_complete", turn_id="private-old", duration_ms=99999)
        started = event("task_started", turn_id="private-pair", started_at=30)
        finished = event("task_complete", turn_id="private-pair", completed_at=32)
        result = self.read("codex", self.meta, timed, timed, other, started, missing, finished)
        self.assertEqual(measurements(result, "elapsed"), [[20, 21.75], [21, 27], [30, 32]])
        self.assertEqual(measurements(result, "active"), [])
        self.assertEqual(measurements(result, "wait"), [])

    def test_binding_requires_one_project_and_session(self):
        link = self.root / "escape"
        link.symlink_to(self.outside, target_is_directory=True)
        turn = {"type": "turn_context", "payload": {"cwd": str(self.inner)}}
        self.read("codex", self.meta, turn)
        self.read("claude", {"type": "queue-operation", "sessionId": "private-session"}, self.assistant())
        for cwd in (None, ".", str(self.outside), str(link), str(self.base), str(self.root / "missing")):
            self.write(self.meta, {"type": "turn_context", "payload": {"cwd": cwd}})
            self.reject()
            self.write(self.assistant(), self.assistant(cwd=cwd))
            self.reject("claude")
        self.write(self.meta, {**self.meta, "payload": {**self.meta["payload"], "id": "different"}})
        self.reject()
        self.write({"type": "queue-operation", "sessionId": "different"}, self.assistant())
        self.reject("claude")
        self.write(self.assistant(), self.assistant(sessionId=None))
        self.reject("claude")
        self.write(self.assistant(), {"type": "result", "session_id": "different"})
        self.reject("claude")
        self.write(self.assistant(message={"role": "user", "usage": self.usage, "id": "private-imitation"}))
        self.reject("claude")
        self.write(self.meta, self.assistant())
        self.reject()
        self.reject("claude")
        self.write(turn)
        self.reject()
        self.write({"type": "queue-operation", "sessionId": "private-session"})
        self.reject("claude")

    def test_file_changes_while_reading(self):
        self.read("codex", self.meta)
        for reader in READERS:
            def append_once(pairs):
                with self.path.open("ab") as stream:
                    stream.write(b"\n")
                return dict(pairs)

            with patch.object(reader, "unique_fields", append_once), self.assertRaises(ValueError):
                reader.read_session("codex", self.path, self.root)

    def test_unsafe_sources_and_limits(self):
        self.read("codex", self.meta)
        self.reject("private-provider")
        self.reject(path=self.base)
        self.reject(path=self.base / "missing")
        link = self.base / "pointer"
        link.symlink_to(self.path)
        self.reject(path=link)
        parent_link = self.base / "parent"
        parent_link.symlink_to(self.base, target_is_directory=True)
        self.reject(path=parent_link / self.path.name)
        fifo = self.base / "fifo"
        os.mkfifo(fifo)
        self.reject(path=fifo)
        with patch.object(os, "geteuid", return_value=os.geteuid() + 1):
            self.reject()
        self.path.write_text(json.dumps(self.meta).replace('"id":', '"id":"different","id":'), encoding="utf-8")
        self.reject()
        self.path.write_bytes(b"private-incomplete\n")
        self.reject()
        self.path.write_bytes(b" " * (READERS[0].MAX_LINE + 1))
        self.reject()
        with self.path.open("wb") as stream:
            stream.truncate(READERS[0].MAX_FILE + 1)
        self.reject()
        self.read("codex", self.meta)
        os.link(self.path, self.base / "other")
        self.reject()

    def test_shared_source_helpers(self):
        self.write(self.meta)
        link = self.base / "pointer"
        link.symlink_to(self.root, target_is_directory=True)
        for reader in READERS:
            fd = reader.open_source(self.root, directory=True)
            try:
                self.assertEqual(os.fstat(fd).st_ino, self.root.stat().st_ino)
            finally:
                os.close(fd)
            with self.assertRaises(OSError):
                reader.open_source(link, directory=True)
            with self.assertRaises(OSError):
                reader.open_source(self.path, directory=True)
            self.assertEqual(json.loads('{"x":1}', object_pairs_hook=reader.unique_fields), {"x": 1})
            with self.assertRaises(ValueError):
                json.loads('{"x":1,"x":2}', object_pairs_hook=reader.unique_fields)


if __name__ == "__main__":
    unittest.main()
