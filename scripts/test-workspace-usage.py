#!/usr/bin/env python3
"""Read-only usage reports against synthetic ledgers and explicitly selected provider files."""

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "plugins/session-workspace/scripts"
TREES = [SCRIPTS, ROOT / "codex/plugins/session-workspace/scripts"]
if os.getenv("WORKSPACE_USAGE_TEST_SCRIPTS"):
    TREES = [Path(os.environ["WORKSPACE_USAGE_TEST_SCRIPTS"])]
T1, T2 = "task-1700000000-aabbccdd", "deadc0de"
SECRET = "private-body-do-not-report"
CLEAN = {k: v for k, v in os.environ.items()
         if not k.startswith(("SESSION_", "KNOWLEDGE_", "TMUX", "XDG_", "CLAUDE_", "CODEX_"))}


def events(*pairs):
    return [{"event": name, "ts": f"2026-01-01T10:00:{second:02d}Z", "actor": "agent", "note": SECRET}
            for second, name in pairs]


def write_log(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))


def chat(mid, status, task=None):
    fields = ["1000", mid, "one", "two", "dispatch", status, SECRET]
    if task is not None:
        fields.append(task)
    return "\t".join(fields) + "\n"


class Usage(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="usage-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "workspace"
        self.cfg = self.root / ".agent-workspace/workspace.json"
        self.cfg.parent.mkdir(parents=True)
        self.cfg.write_text(json.dumps({"project": "sample", "stores": {"base": "private stores"}}))
        self.tasks = self.root / "private stores/scheduler/tasks"
        self.log = self.root / "private stores/messages/sent-log.tsv"
        self.tasks.mkdir(parents=True)
        self.log.parent.mkdir(parents=True)
        self.env = dict(CLEAN, HOME=str(self.base), XDG_STATE_HOME=str(self.base / "state"))
        self.t1 = self.tasks / (T1 + ".json")
        self.t1.write_text(json.dumps({
            "id": T1, "status": "done", "name": SECRET,
            "history": events((0, "created"), (2, "assigned"), (3, "review"), (7, "blocked"),
                              (10, "assigned"), (15, "review"), (19, "done")),
            "meta": {"review_request_msg_id": "aaaabbbb", "verdict_events": {
                "v1": {"request_msg_id": "bbbbcccc"}, "v2": {"request_msg_id": "aaaabbbb"}}}}))
        self.t2 = self.tasks / (T2 + ".json")
        self.t2.write_text(json.dumps({
            "id": T2, "status": "done", "contract": {"version": 1}, "prompt": SECRET,
            "history": events((0, "dispatching"), (2, "contract-operation-finished"), (3, "verifying"),
                              (6, "contract-operation-finished"), (7, "blocked"), (8, "reconciled"),
                              (10, "dispatching"), (12, "contract-operation-finished"), (14, "verifying"),
                              (18, "contract-operation-finished"), (19, "review-dispatching"),
                              (20, "contract-operation-finished"), (21, "admitted"))}))
        self.log.write_text(chat("aaaabbbb", "live", "") * 2 + chat("bbbbcccc", "queued")
                            + chat("ccccdddd", "unsubmitted", T1) + chat("eeeeffff", "live"))
        self.codex = self.base / "one file.jsonl"
        self.claude = self.base / "two.jsonl"
        self.meta = {"type": "session_meta", "payload": {"id": "session-1", "cwd": str(self.root)}}
        counter = {"type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {
            "input_tokens": 100, "cached_input_tokens": 20, "output_tokens": 12}}}}
        context = {"type": "response_item", "payload": {"type": "message", "role": "developer",
                   "content": [{"type": "input_text", "text": SECRET + "é"}]}}
        call = {"type": "response_item", "payload": {"type": "function_call", "call_id": "a", "name": "spawn_agent"}}
        turns = [{"type": "event_msg", "payload": {"type": "task_complete", "turn_id": str(start),
                  "started_at": start, "completed_at": end}} for start, end in [(5, 9), (6, 8), (8, 10)]]
        write_log(self.codex, [self.meta, counter, counter, call, call, context, context, *turns])
        self.assistant = {"type": "assistant", "sessionId": "session-2", "cwd": str(self.root),
                          "requestId": "request-one", "message": {"id": "message-one", "usage": {
                              "input_tokens": 3, "cache_read_input_tokens": 4, "cache_creation_input_tokens": 8,
                              "output_tokens": 6}, "content": [{"type": "tool_use", "name": "Read", "id": "a"}]}}
        self.attachment = {"type": "attachment", "sessionId": "session-2", "cwd": str(self.root),
                           "attachment": {"type": "hook_additional_context", "content": [SECRET + "é"]}}
        write_log(self.claude, [self.assistant, self.assistant, self.attachment])
        self.a = ["--session", "codex", "executor", T1, str(self.codex)]
        self.b = ["--session", "claude", "reviewer", T2, str(self.claude)]

    def invoke(self, *args, success=True, human=False):
        outputs = []
        for tree in TREES:
            command = ["bash", str(tree / "workspace.sh"), "usage", "--config", str(self.cfg), *args]
            if not human:
                command.append("--json")
            p = subprocess.run(command, env=self.env, cwd=self.root, capture_output=True, text=True, timeout=60)
            self.assertEqual(p.returncode == 0, success, p.stderr + p.stdout)
            for marker in [SECRET, str(self.base), "Traceback", "request-one", "session-1", "aaaabbbb"]:
                self.assertNotIn(marker, p.stderr + p.stdout)
            if not success:
                self.assertEqual(p.stdout, "")
                self.assertIn("ERROR", p.stderr)
            outputs.append(p.stdout)
        self.assertEqual(len(set(outputs)), 1)
        if success:
            return outputs[0] if human else json.loads(outputs[0])

    def test_stores(self):
        before = {p: p.read_bytes() for p in self.base.rglob("*") if p.is_file()}
        data = self.invoke()
        self.assertEqual(before, {p: p.read_bytes() for p in self.base.rglob("*") if p.is_file()})
        self.assertEqual(data["project"], "sample")
        self.assertEqual(data["coverage"], {"scheduler": "available", "chat": "retained", "session_labels": "none"})
        self.assertIsNone(data["observed"]["input_tokens"])
        self.assertIsNone(data["observed"]["repeated_context_bytes"])
        by_task = {row["task"]: row for row in data["tasks"]}
        self.assertEqual(data["counts"], dict(review_requests=3, review_verdicts=3,
                                             messages=4, live=2, queued=1, unsubmitted=1))
        self.assertEqual(set(by_task), {T1, T2, None})
        self.assertEqual(by_task[None]["messages"], 1)
        self.assertIsNone(by_task[None]["review_requests"])
        self.assertEqual(by_task[T1], dict(task=T1, review_requests=2, review_verdicts=2,
                         messages=3, live=1, queued=1, unsubmitted=1, elapsed_seconds=17, wait_seconds=3,
                         active_seconds=None, unknown_seconds=14))
        self.assertEqual(by_task[T2], dict(task=T2, review_requests=1, review_verdicts=1,
                         messages=0, live=0, queued=0, unsubmitted=0, elapsed_seconds=21, wait_seconds=3,
                         active_seconds=7, unknown_seconds=11))
        summary = self.invoke("--task", T1, human=True)
        self.assertIn(T1, summary)
        self.assertNotIn(T2, summary)
        self.assertIn("Provider usage unknown", summary)

    def test_provider_totals(self):
        data = self.invoke(*self.a, *self.b, *self.a)
        self.assertEqual(len(data["sessions"]), 2)
        total = data["observed"]
        self.assertEqual((total["metered_sessions"], total["sessions"], total["partial_sessions"]), (2, 2, 0))
        self.assertEqual([total[x] for x in ("input_tokens", "cached_input_tokens", "cache_write_tokens",
                         "output_tokens", "agent_calls", "tool_calls")], [115, 24, 8, 18, 1, 1])
        self.assertEqual(total["elapsed_seconds"], 5)
        self.assertEqual(total["unknown_seconds"], 5)
        self.assertIsNone(total["active_seconds"])
        self.assertIsNone(total["wait_seconds"])
        self.assertEqual(total["context_blocks"], 3)
        self.assertEqual(total["repeated_context_bytes"], 2 * len((SECRET + "é").encode()))
        rows = {r["provider"]: r for r in data["sessions"]}
        self.assertEqual(rows["codex"]["role"], "executor")
        self.assertEqual(rows["claude"]["role"], "reviewer")
        self.assertEqual(rows["claude"]["repeated_context_bytes"], 0)
        self.assertIsNone(rows["codex"]["cache_write_tokens"])
        self.assertEqual(total["sessions_with_counter"]["cache_write_tokens"], 1)
        self.assertEqual(total["sessions_with_counter"]["input_tokens"], 2)
        human = self.invoke(*self.a, *self.b, human=True)
        self.assertIn("REPEAT_BYTES", human)
        self.assertIn("8*", human)
        selected = self.invoke("--task", T1, *self.a)
        self.assertEqual([r["task"] for r in selected["tasks"]], [T1])
        self.assertEqual(selected["observed"]["input_tokens"], 100)

    def test_dedup_scope(self):
        self.invoke(*self.a, "--session", "codex", "lead", T1, str(self.codex), success=False)
        self.invoke("--task", T2, *self.a, success=False)
        self.invoke("--session", "claude", "lead", "unknown", str(self.claude), success=False)
        self.invoke("--session", "claude", "invalid", T1, str(self.claude), success=False)
        second = self.base / "other.jsonl"
        write_log(second, [{**self.assistant, "sessionId": "other"}])
        shared = ["--session", "claude", "reviewer", T2, str(second)]
        self.assertEqual(self.invoke(*self.b, *shared)["observed"]["input_tokens"], 15)
        shared[2] = "lead"
        self.invoke(*self.b, *shared, success=False)
        write_log(self.codex, [self.meta])
        unknown = self.invoke("--session", "codex", "-", "-", str(self.codex))
        self.assertEqual(unknown["observed"]["partial_sessions"], 1)
        self.assertIsNone(unknown["sessions"][0]["role"])
        self.assertIsNone(unknown["sessions"][0]["task"])
        self.assertIsNone(unknown["observed"]["output_tokens"])

    def test_claude_alias_across_files(self):
        other = self.base / "earlier.jsonl"
        unpaired = dict(self.assistant, sessionId="session-3")
        del unpaired["requestId"]
        write_log(other, [unpaired])
        extra = ["--session", "claude", "reviewer", T2, str(other)]
        for argv in (extra + self.b, self.b + extra):
            observed = self.invoke(*argv)["observed"]
            self.assertEqual(observed["sessions"], 2)
            self.assertEqual((observed["input_tokens"], observed["output_tokens"]), (15, 6))
        write_log(other, [dict(unpaired, requestId="conflict")])
        self.invoke(*extra, *self.b, success=False)
        # Distinct request and message IDs are independent, even for identical usage.
        retry = dict(unpaired, requestId="other", message=dict(self.assistant["message"], id="fresh"))
        write_log(other, [retry])
        self.assertEqual(self.invoke(*extra, *self.b)["observed"]["input_tokens"], 30)

    def test_no_guesses(self):
        for role in ("lead", "orchestrator"):
            row, = self.invoke("--session", "codex", role, "-", str(self.codex))["sessions"]
            self.assertEqual(row["role"], role)
            self.assertIsNone(row["task"])
        write_log(self.claude, [self.assistant, {**self.assistant, "cwd": str(self.base)}])
        self.invoke(*self.b, success=False)
        self.claude.write_text(SECRET)
        self.invoke(*self.b, success=False)
        self.t2.write_text(json.dumps({"id": T2, "status": "blocked", "contract": {"version": 1},
                                     "history": events((0, "dispatching"), (2, "verifying"),
                                                       (3, "reconciled"), (5, "contract-operation-finished"))}))
        row, = self.invoke("--task", T2)["tasks"]
        for k in ("elapsed_seconds", "active_seconds", "wait_seconds", "unknown_seconds"):
            self.assertIsNone(row[k])

    def test_partial_and_unsafe_records(self):
        self.log.write_text(self.log.read_text() + chat("aaaabbbb", "live", T2) + "damaged\n")
        self.t2.write_text("{")
        data = self.invoke()
        self.assertEqual(data["coverage"]["scheduler"], "partial")
        self.assertEqual(data["coverage"]["chat"], "partial")
        self.assertEqual(sum(row["messages"] for row in data["tasks"]), 3)
        self.log.unlink()
        self.log.symlink_to(self.t1)
        os.link(self.t1, self.base / "duplicate")
        data = self.invoke()
        self.assertEqual(data["coverage"]["chat"], "unavailable")
        self.assertEqual(data["tasks"], [])
        self.invoke("--task", "../" + T1, success=False)
        self.invoke("--task", T1, success=False)

    def test_versioned_and_grants(self):
        for folder in ("component-a", "component-b"):
            (self.root / folder).mkdir()
        cfg = json.loads((SCRIPTS / "fixtures/valid/peers-v6.json").read_text())
        cfg["stores"]["base"] = "private stores"
        self.cfg.write_text(json.dumps(cfg))
        self.assertEqual(self.invoke()["coverage"]["scheduler"], "available")
        self.env.update(SESSION_WORKSPACE_PANE_NAME="sample-master", SESSION_WORKSPACE_ROLE="master",
                        SESSION_WORKSPACE_PROJECT_ROOT=str(self.root), SESSION_WORKSPACE_CONFIG=str(self.cfg),
                        SESSION_SCHEDULER_HOME=str(self.tasks.parent), SESSION_CHAT_TARGET_MESSAGES_DIR=str(self.log.parent))
        self.assertEqual(self.invoke()["coverage"]["chat"], "retained")
        self.env["SESSION_CHAT_TARGET_MESSAGES_DIR"] = str(self.base)
        data = self.invoke()
        self.assertEqual(data["coverage"]["chat"], "unavailable")
        self.assertIsNone(data["tasks"][0]["messages"])
        del self.env["SESSION_SCHEDULER_HOME"]
        self.assertEqual(self.invoke()["tasks"], [])
        self.env["SESSION_WORKSPACE_PROJECT_ROOT"] = str(self.base)
        self.invoke(success=False)

    def test_mismatched_scheduler_store(self):
        source = json.loads(self.t1.read_text())
        source["meta"]["scheduler_home"] = str(self.tasks.parent)
        self.t1.write_text(json.dumps(source))
        self.assertEqual(self.invoke()["coverage"]["scheduler"], "available")
        for scope in (source, source["meta"]):
            scope["scheduler_home"] = str(self.base / "unrelated")
            self.t1.write_text(json.dumps(source))
            data = self.invoke()
            self.assertEqual(data["coverage"]["scheduler"], "partial")
            self.assertIsNone(next(row for row in data["tasks"] if row["task"] == T1)["review_requests"])
            self.invoke(*self.a, success=False)
            del scope["scheduler_home"]

    def test_unusable_log_and_observed_zero(self):
        self.log.write_text("")
        data = self.invoke()
        self.assertEqual(data["counts"]["messages"], 0)
        self.log.write_text("short\n")
        data = self.invoke()
        self.assertEqual(data["coverage"]["chat"], "partial")
        self.assertIsNone(data["counts"]["messages"])
        for row in data["tasks"]:
            for field in ("messages", "live", "queued", "unsubmitted"):
                self.assertIsNone(row[field])

    def test_missing_stores_untouched(self):
        self.cfg.write_text(json.dumps({"project": "sample"}))
        data = self.invoke()
        self.assertEqual(data["tasks"], [])
        self.assertEqual(data["coverage"]["scheduler"], "unavailable")
        self.assertEqual(data["coverage"]["chat"], "unavailable")
        self.assertFalse((self.root / ".tmp").exists())

    def test_compact_text_full_json(self):
        for i in range(15):
            tid = f"extra-{i:02d}"
            (self.tasks / (tid + ".json")).write_text(json.dumps({
                "id": tid, "status": "created", "history": events((0, "created"))}))
        text = self.invoke(human=True)
        self.assertIn("12 of 18", text)
        self.assertNotIn("extra-00", text)
        self.assertIn("extra-14", text)
        self.assertEqual(len(self.invoke()["tasks"]), 18)
        self.assertIn("extra-00", self.invoke("--task", "extra-00", human=True))


class Accounting(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(SCRIPTS))
        self.addCleanup(sys.path.pop, 0)
        spec = importlib.util.spec_from_file_location("workspace_usage", SCRIPTS / "workspace-usage.py")
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)

    def test_overlap(self):
        result = self.module.times([(0, 20)], [(3, 10), (1, 5)], [(2, 11), (10, 13)])
        self.assertEqual(result, dict(elapsed_seconds=20, active_seconds=9, wait_seconds=3, unknown_seconds=8))

    def test_observation_limit_before_deduplication(self):
        entries = [("claude", "-", "-", "unused")]
        session = dict(session_id="session", partial=False, aliases={"message:m": "request:r"},
                       records=[{"id": "context:1", "contexts": [["x", 5], ["x", 5]]}])
        with patch.object(self.module, "read_session", return_value=session):
            self.module.MAX_OBSERVATIONS = 4
            _, observed = self.module.session_rows(entries, ROOT, {}, None)
            self.assertEqual(observed["repeated_context_bytes"], 5)
            with self.assertRaisesRegex(self.module.ReportError, "Too many observations"):
                self.module.session_rows(entries * 2, ROOT, {}, None)
            self.module.MAX_OBSERVATIONS = 3
            with self.assertRaisesRegex(self.module.ReportError, "Too many observations"):
                self.module.session_rows(entries, ROOT, {}, None)


if __name__ == "__main__":
    unittest.main()
