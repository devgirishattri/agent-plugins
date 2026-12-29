#!/usr/bin/env python3
"""Optional task updates through both provider trees on private tmux servers.

Most cases replace only send_text, the last step that types into a pane, so a
test can stop, delay or fail a send at a chosen point. Everything else is the
shipped code. test_real_delivery uses the complete transport.
"""
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile
import time
import unittest

from tmux_test_fixtures import run_in_pane, start_recipient

ROOT = Path(__file__).resolve().parents[1]
TASK = "task-1797000000-0a1b2c3d"
EVENTS = ("routine", "acknowledgement", "milestone", "decision", "blocker", "handover", "completion")
CHANGE = "Turquoise parser is ready"
# SESSION_CHAT_TEST selects the fault. $$ is the sending script itself.
STUB = '''source {lib}
eval "real_$(declare -f delivery_enqueue)"
send_text() {{
  printf '%s\\n' "$2" >> "$HOME/pasted"
  case "${{SESSION_CHAT_TEST:-}}" in
    crash-paste) kill -9 $$ ;;
    slow) sleep 1 ;;
    busy) return 1 ;;
    staged) return 4 ;;
  esac
  return 0
}}
delivery_enqueue() {{
  case "${{SESSION_CHAT_TEST:-}}" in
    crash-early) kill -9 $$ ;;
    fail-once) if mkdir "$HOME/failed" 2>/dev/null; then sleep 1; return 1; fi ;;
  esac
  real_delivery_enqueue "$@"
}}
if [ "${{SESSION_CHAT_TEST:-}}" = crash-late ]; then log_sent_message() {{ kill -9 $$; }}; fi
if [ "${{SESSION_CHAT_TEST:-}}" = lost-setup ]; then
  eval "real_$(declare -f ensure_messages_dir)"
  ensure_messages_dir() {{ if [ -z "${{LOST:-}}" ]; then LOST=1; return 1; fi; real_ensure_messages_dir "$@"; }}
fi
'''


class Cases:
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cu-", dir="/tmp")  # short socket path
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.chat = self.root / "messages"
        self.chat.mkdir(mode=0o700)
        self.sched = self.root / "scheduler"
        (self.sched / "tasks").mkdir(parents=True, mode=0o700)
        self.real = self.tree / "session-chat/scripts"
        self.stub = self.root / "scripts"
        self.stub.mkdir()
        (self.stub / "send-update.sh").write_bytes((self.real / "send-update.sh").read_bytes())
        (self.stub / "lib.sh").write_text(STUB.format(lib=shlex.quote(str(self.real / "lib.sh"))))
        command = ["tmux", "-f", "/dev/null", "-S", str(self.root / "s")]
        clean = {k: v for k, v in os.environ.items() if k in ("PATH", "LANG", "LC_ALL")}

        def tmux(*args):
            r = subprocess.run([*command, *args], capture_output=True, text=True, timeout=20, env=clean)
            self.assertEqual(r.returncode, 0, r.stderr)
            return r.stdout.strip()

        self.tmux = tmux
        self.addCleanup(subprocess.run, [*command, "kill-server"], capture_output=True, env=clean)
        self.pane = {}
        for name in ("orchid", "iris", "olive"):
            self.pane[name] = tmux("new-session", "-d", "-s", name, "-x", "200", "-y", "50",
                                   "-P", "-F", "#{pane_id}", "cat")
            tmux("set-option", "-p", "-t", self.pane[name], "@name", name)
        self.channel = start_recipient(tmux, self.pane["iris"], self.root)
        # A short wait budget keeps the unconfirmed cases quick.
        self.env = dict(clean, HOME=str(self.root), TMPDIR=str(self.root),
                        TMUX=tmux("display-message", "-p", "#{socket_path},#{pid},0"),
                        SESSION_CHAT_TARGET_MESSAGES_DIR=str(self.chat), SESSION_CHAT_ALLOW_SHELL_TARGET="1",
                        SESSION_CHAT_SETTLE_MS="0", SESSION_CHAT_VERIFY_TIMEOUT_MS="4000",
                        SESSION_CHAT_SEND_RETRIES="0", SESSION_CHAT_SUBMIT_VERIFY_MS="0",
                        SESSION_SCHEDULER_HOME=str(self.sched))
        self.assign("2026-01-01T00:00:00+00:00")

    def assign(self, *times, task=TASK, **fields):
        history = [{"event": "created", "ts": "2025-12-31T00:00:00+00:00"},
                   *({"event": "assigned", "ts": ts} for ts in times), {"event": "review", "ts": "2026-02-01T00:00:00+00:00"}]
        (self.sched / "tasks" / (task + ".json")).write_text(json.dumps({"id": task, "history": history, **fields}))

    def contract(self, generation, events=("dispatching",), **fields):
        """A contracted task never gets an "assigned" event; only its generation moves."""
        history = [{"event": event, "ts": "2026-01-01T00:00:00Z"} for event in ("created", "contract-attached", *events)]
        (self.sched / "tasks" / (TASK + ".json")).write_text(json.dumps(
            {"id": TASK, "status": "assigned", "history": history,
             "contract": {"version": 1, "generation": generation, "phase": "idle", **fields}}))

    def command(self, *extra, event="milestone", evidence="commit-1", task=TASK, change=CHANGE, to="iris", real=False):
        return ["bash", str((self.real if real else self.stub) / "send-update.sh"), "--event", event, "--task", task,
                "--evidence", evidence, "--change", change, "--next", "Review the diff", *extra, to]

    def run_pane(self, args, sender="orchid", code=0, **env):
        r = run_in_pane(self.tmux, self.pane[sender], args, {**self.env, **env}, self.root)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r

    def update(self, *extra, sender="orchid", code=0, env=None, **fields):
        return self.run_pane(self.command(*extra, **fields), sender, code, **(env or {}))

    def pasted(self):
        path = self.root / "pasted"
        return path.read_text().splitlines() if path.exists() else []

    def records(self):
        folder = self.chat / "updates"
        return sorted(folder.iterdir()) if folder.is_dir() else []

    def queued(self):
        path = self.chat / "queue/iris.tsv"
        return path.read_text().splitlines() if path.exists() else []

    def receive(self, prompt):
        plugin = self.tree / "session-chat"
        args = ["bash", str(plugin / "scripts/detect-incoming-message.sh")]
        r = run_in_pane(self.tmux, self.pane["iris"], args,
                        {**self.env, "PLUGIN_ROOT": str(plugin), "CLAUDE_PLUGIN_ROOT": str(plugin)}, self.root,
                        channel=self.channel, input=json.dumps({"hook_event_name": "UserPromptSubmit", "prompt": prompt}))
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_real_delivery(self):
        # No composer on the fixture pane. The real hook receives the body once.
        uid = "1234567890abcdef"
        out = self.update("--fallback", "Scope: parser only", "--reply-to", uid, real=True).stdout
        self.assertRegex(out, r"\AQueued to iris .*Message id: [a-f0-9]{16}\n\Z")
        sent = out.split()[-1]
        body = (f"[re:{uid}] [task:{TASK}] milestone update: {CHANGE} | Evidence: commit-1 | "
                "Next: Review the diff | If you cannot open the task: Scope: parser only")
        self.assertEqual(self.queued()[0].split("\t")[-1], body)
        self.assertNotIn(body, self.tmux("capture-pane", "-p", "-t", self.pane["iris"]))
        row = (self.chat / "sent-log.tsv").read_text().split("\t")
        self.assertEqual((row[1:6], row[7]), ([sent, "orchid", "iris", "send", "queued"], TASK + "\n"))
        # The new state has an ID and a process ID. It has no message text.
        record, = self.records()
        self.assertRegex(record.name, r"\A[a-f0-9]{64}\Z")
        self.assertRegex(record.read_text(), rf"\A{sent}\t\d+\n\Z")
        self.assertEqual((record.stat().st_mode & 0o777, record.parent.stat().st_mode & 0o777), (0o600, 0o700))
        again = self.update(real=True).stdout
        self.assertEqual(again, f"Already sent to iris as {sent} (queued). Not sent again.\n")
        self.assertEqual(len(self.queued()), 1)
        self.assertIn(body, self.receive("Continue"))
        self.assertEqual(self.queued(), [])
        self.assertEqual(self.receive(f"[chat:{sent}]"), "")

    def test_only_an_explicit_false_mutes(self):
        for event in EVENTS:
            with self.subTest(muted=event):
                out = self.update(event=event, env={"SESSION_CHAT_NOTIFICATIONS": json.dumps({event: False})}).stdout
                self.assertTrue(out.startswith(f"Muted: {event} updates are off"), out)
        self.assertEqual((self.pasted(), self.records()), ([], []))
        self.assertFalse((self.chat / "sent-log.tsv").exists())
        # A bad call fails the same way when its event is muted.
        muted = {"SESSION_CHAT_NOTIFICATIONS": '{"milestone":false}'}
        for bad in ({"task": "../x"}, {"reply": "not-hex"}):
            extra = ("--reply-to", bad.pop("reply")) if "reply" in bad else ()
            for env in (muted, {}):
                with self.subTest(bad=bad or extra, muted=bool(env)):
                    self.assertNotIn("Muted", self.update(*extra, code=1, env=env, **bad).stdout)
        self.assertEqual(self.pasted(), [])
        others = {event: False for event in EVENTS if event != "routine"}
        settings = [None, "", "{}", "not json", "[]", "false", '{"routine":true}', '{"routine":"false"}',
                    '{"routine":null}', '{"routine":0}', '{"Routine":false}', '{"other":false}',
                    '{"routine":false} {"routine":false}', '{"routine":false', json.dumps(others)]
        for number, value in enumerate(settings, 1):
            with self.subTest(sends=value):
                env = {} if value is None else {"SESSION_CHAT_NOTIFICATIONS": value}
                self.assertIn("Queued to iris (quiet)", self.update(event="routine", evidence=f"r{number}", env=env).stdout)
                self.assertEqual((len(self.records()), self.pasted()), (number, []))
        # Turning a muted event on again sends it.
        self.assertIn("Submitted wake to iris", self.update(event="blocker").stdout)

    def test_unknown_events_always_pass(self):
        env = {"SESSION_CHAT_NOTIFICATIONS": json.dumps({"urgent": False, **{e: False for e in EVENTS}})}
        for count in (1, 2):
            result = self.update(event="urgent", env=env)
            self.assertIn("Submitted wake to iris", result.stdout)
            self.assertIn("unknown event", result.stderr)
            self.assertEqual(len(self.pasted()), count)
        self.assertEqual(self.records(), [])

    def test_required_routes_ignore_the_setting_and_duplicates(self):
        env = {"SESSION_CHAT_NOTIFICATIONS": json.dumps({e: False for e in EVENTS}), "SESSION_CHAT_SKIP_VERIFY": "1"}
        packet = self.root / "packet.md"
        packet.write_text("Required review\n")
        self.assertIn("Muted", self.update(env=env).stdout)
        routes = {"send": ["send-message.sh", "--task", TASK, "iris", "blocker: required"],
                  "reply": ["send-message.sh", "--reply-to", "1234567890abcdef", "iris", "routine acknowledgement"],
                  "dispatch": ["dispatch-to-session.sh", "--task", TASK, "iris", str(packet)]}
        log = self.chat / "sent-log.tsv"
        for name, (script, *args) in routes.items():
            with self.subTest(route=name):
                before = len(log.read_text().splitlines()) if log.exists() else 0
                for _ in range(2):
                    self.run_pane(["bash", str(self.real / script), *args], **env)
                rows = [row.split("\t") for row in log.read_text().splitlines()[before:]]
                self.assertEqual([row[5] for row in rows], ["queued", "queued"])
                self.assertEqual(len({row[1] for row in rows}), 2)
        self.assertEqual(self.records(), [])

    def test_one_copy_per_revision_and_assignment(self):
        self.assign("2026-01-01T00:00:00+00:00", task="task-other")
        self.update()
        same = {"replay": {}, "new wording": {"change": "Reworded"}}
        fresh = {"evidence": {"evidence": "commit-2"}, "event": {"event": "completion"}, "recipient": {"to": "olive"},
                 "sender": {"sender": "olive"}, "task": {"task": "task-other"}}
        for name, fields in {**same, **fresh}.items():
            with self.subTest(change=name):
                before = len(self.pasted())
                expected = "Already sent to iris as" if name in same else "Submitted wake to "
                self.assertTrue(self.update(**fields).stdout.startswith(expected))
                self.assertEqual(len(self.pasted()), before + (name in fresh))
                self.assertTrue(self.update(**fields).stdout.startswith("Already sent to "))
        # A new assignment is a new scope. A later status change is not.
        first = "2026-01-01T00:00:00+00:00"
        for times in ((first, first), (first, "2026-01-02T00:00:00+00:00")):
            with self.subTest(assignment=times):
                self.assign(*times)
                self.assertIn("Submitted wake to iris", self.update().stdout)
                self.assign(*times, status="done")
                self.assertIn("Already sent", self.update().stdout)

    def test_contract_generation_is_the_assignment(self):
        for generation in (1, 2):
            with self.subTest(generation=generation):
                self.contract(generation)
                result = self.update()
                self.assertIn("Submitted wake to iris", result.stdout)
                self.assertNotIn("duplicate check", result.stderr)
                self.contract(generation, ("dispatching", "contract-operation-finished", "review-dispatching"), phase="uncertain")
                self.assertIn("Already sent", self.update().stdout)
        self.assertEqual(len(self.pasted()), 2)
        # Not assigned yet, or not a readable contract: sent unchecked.
        for generation, fields in ((0, {}), ("2", {}), (None, {}), (1.5, {}), (2, {"version": 2})):
            with self.subTest(generation=generation, **fields):
                self.contract(generation, **fields)
                before = len(self.pasted())
                self.assertIn("without a duplicate check", self.update().stderr)
                self.assertEqual(len(self.pasted()), before + 1)

    def test_unreadable_assignment_sends_unchecked(self):
        path = self.sched / "tasks" / (TASK + ".json")
        good = path.read_text()
        other = self.root / "other.json"
        other.write_text(good)

        def swap(target, plant):
            target.unlink() if target.is_file() else target.rename(self.root / ("moved-" + target.name))
            plant()

        def restore():
            tasks, moved = path.parent, self.root / "moved-tasks"
            if tasks.is_symlink():
                tasks.unlink()
                moved.rename(tasks)
            path.unlink(missing_ok=True)
            path.write_text(good)

        cases = {"unassigned": self.assign, "other task": lambda: path.write_text(good.replace(TASK, "task-x")),
                 "malformed": lambda: path.write_text("{"), "two values": lambda: path.write_text(good * 2),
                 "link": lambda: swap(path, lambda: path.symlink_to(other)),
                 "second hard link": lambda: swap(path, lambda: os.link(other, path)),
                 "named pipe": lambda: swap(path, lambda: os.mkfifo(path)),
                 "linked parent": lambda: swap(path.parent, lambda: path.parent.symlink_to(self.root / "moved-tasks")),
                 "missing": path.unlink, "no store": lambda: None}
        if os.geteuid():  # root can read any file
            cases["no read permission"] = lambda: path.chmod(0)
        for name, change in cases.items():
            with self.subTest(assignment=name):
                change()
                env = {"SESSION_SCHEDULER_HOME": ""} if name == "no store" else {}
                before = len(self.pasted())
                for _ in range(2):
                    result = self.update(env=env)
                    self.assertIn("Submitted wake to iris", result.stdout)
                    self.assertIn("without a duplicate check", result.stderr)
                self.assertEqual(len(self.pasted()), before + 2)
                restore()
        self.assertEqual(self.records(), [])
        # Control: the restored record is checked again.
        self.assertNotIn("duplicate check", self.update().stderr)
        self.assertIn("Already sent", self.update().stdout)

    def test_scheduler_store_is_only_read(self):
        task = self.sched / "tasks" / (TASK + ".json")
        paths = (task, task.parent, self.sched)

        def state():
            # The change time also shows a chmod that kept the same mode.
            return [(oct(p.stat().st_mode & 0o777), p.stat().st_ctime_ns) for p in paths], sorted(os.listdir(self.sched))

        for number, modes in enumerate(((0o400, 0o500, 0o500), (0o640, 0o750, 0o750), (0o600, 0o700, 0o700))):
            with self.subTest(modes=[oct(m) for m in modes]):
                for path, mode in zip(paths, modes):
                    path.chmod(mode)
                    self.addCleanup(path.chmod, 0o700)
                before = state()
                result = self.update(evidence=f"commit-{number}")
                self.assertIn("Submitted wake to iris", result.stdout)
                self.assertNotIn("duplicate check", result.stderr)
                self.assertIn("Already sent", self.update(evidence=f"commit-{number}").stdout)  # the record was used
                self.assertEqual(state(), before)

    def test_queued_and_staged_updates_are_not_resent(self):
        out = self.update(env={"SESSION_CHAT_TEST": "busy"}).stdout
        uid = re.search(r"\AQueued to iris .* id: ([a-f0-9]{16})\n\Z", out)[1]
        self.assertIn(f"as {uid} (queued)", self.update().stdout)
        self.assertEqual((len(self.queued()), len(self.pasted())), (1, 1))
        self.assertIn(CHANGE, self.receive("Continue"))
        self.assertEqual(self.queued(), [])
        self.assertIn(f"as {uid} (queued)", self.update().stdout)
        self.assertEqual((self.queued(), len(self.pasted())), ([], 1))
        out = self.update(evidence="commit-2", code=4, env={"SESSION_CHAT_TEST": "staged"}).stdout
        self.assertIn("Unsubmitted to iris", out)
        for _ in range(2):
            self.assertRegex(self.update(evidence="commit-2", code=4).stdout, r"\AUnsubmitted or uncertain wake to iris .* Not sent again\.\n\Z")
        self.assertEqual((len(self.queued()), len(self.pasted())), (1, 2))
        # Without the sent log, the sender's own archive row and the queue row
        # cannot tell a staged copy from a delivered one.
        log, kept = self.chat / "sent-log.tsv", self.root / "sent-log-kept"
        log.rename(kept)
        for durable in ("queue and archive", "archive"):
            with self.subTest(left=durable):
                if durable == "archive":
                    (self.chat / "queue/iris.tsv").rename(self.root / "queue-kept")
                self.assertRegex(self.update(evidence="commit-2", code=5).stdout, r"\AUnconfirmed: .* a durable copy but no recorded result")
        (self.root / "queue-kept").rename(self.chat / "queue/iris.tsv")
        kept.rename(log)
        self.assertTrue(self.update(evidence="commit-2", code=4).stdout.startswith("Unsubmitted or uncertain wake to iris"))  # control
        # The recipient gets the durable copy, and that receipt settles it.
        self.assertIn("commit-2", self.receive("Continue"))
        self.assertIn("(received). Not sent again", self.update(evidence="commit-2").stdout)
        self.assertEqual((self.queued(), len(self.pasted())), ([], 2))

    def test_interrupted_sends_are_reconciled_from_receipts(self):
        # Stopped after the durable copy: the text can be staged or only queued.
        self.update(code=137, env={"SESSION_CHAT_TEST": "crash-paste"})
        self.assertIn("a durable copy but no recorded result", self.update(code=5).stdout)
        self.assertEqual((len(self.queued()), len(self.pasted())), (1, 1))
        self.receive(self.pasted()[0])  # it was staged, and someone submits it
        self.assertIn("(received). Not sent again", self.update().stdout)
        self.assertEqual(len(self.pasted()), 1)
        # Stopped before the durable copy, or after delivery but before the log:
        # nothing proves either result, so it is reported and never repeated.
        for number, fault in enumerate(("crash-early", "crash-late"), 2):
            with self.subTest(fault=fault):
                evidence = f"commit-{number}"
                self.update(evidence=evidence, code=137, env={"SESSION_CHAT_TEST": fault})
                before = self.pasted()
                for _ in range(2):
                    self.assertTrue(self.update(evidence=evidence, code=5).stdout.startswith("Unconfirmed: "))
                self.assertEqual(self.pasted(), before)
        # The recipient's own receipt settles the delivered one.
        self.receive(self.pasted()[-1])
        self.assertIn("(received). Not sent again", self.update(evidence="commit-3").stdout)
        # Control: new evidence is not held back by the uncertain ones.
        self.assertIn("Submitted wake to iris", self.update(evidence="commit-4").stdout)

    def unsafe_store(self, **fields):
        """An unsafe shared record: never a second copy, and never "Already sent"."""
        before = self.pasted()
        result = self.update(code=self.unsafe_code, **fields)
        self.assertIn(self.unsafe_text, result.stdout + result.stderr)
        self.assertNotIn("Already sent", result.stdout)
        self.assertEqual(self.pasted(), before)

    def test_unsafe_or_damaged_receipts_prove_nothing(self):
        log, archive, outside = self.chat / "sent-log.tsv", self.chat / "archive", self.root / "outside"
        self.update()
        self.receive(self.pasted()[0])
        good = log.read_text()
        archive.rename(self.root / "archive-kept")  # leaves the sent log as the only receipt
        uid = good.split("\t")[1]

        def damaged_row():
            cells = good.split("\t")
            cells[5] = ""
            log.write_text("\t".join(cells))

        def link():
            outside.write_text(good)
            log.unlink()
            log.symlink_to(outside)

        def hard_link():
            outside.write_text(good)
            log.unlink()
            os.link(outside, log)

        for name, damage in {"damaged row": damaged_row, "link": link, "second hard link": hard_link}.items():
            with self.subTest(sent_log=name):
                damage()
                if name == "damaged row":
                    self.assertTrue(self.update(code=5).stdout.startswith(f"Unconfirmed: a send of this update to iris as {uid} "))
                else:
                    self.unsafe_store()
                log.unlink()
                log.write_text(good)
                outside.unlink(missing_ok=True)
                self.assertIn(f"as {uid} (submitted)", self.update().stdout)  # control
        # A linked archive is no receipt. The same archive in its place is one.
        log.unlink()
        archive.symlink_to(self.root / "archive-kept")
        self.unsafe_store()
        archive.unlink()
        (self.root / "archive-kept").rename(archive)
        self.assertIn("(received)", self.update().stdout)
        self.assertEqual(len(self.pasted()), 1)
        # A failed send frees its claim only if the receipts can be read.
        log.symlink_to(outside)
        self.unsafe_store(evidence="commit-2", to="poppy")
        claims = len(self.records())
        self.assertEqual(claims, 2 if self.unsafe_code == 5 else 1)
        log.unlink()
        self.update(evidence="commit-3", to="poppy", code=1)
        self.assertEqual(len(self.records()), claims)

    def test_clean_failure_can_be_retried(self):
        result = self.update(to="poppy", code=1)
        self.assertIn("No pane named 'poppy'", result.stderr)
        self.assertEqual((self.records(), self.pasted()), ([], []))
        self.tmux("set-option", "-p", "-t", self.pane["olive"], "@name", "poppy")
        self.assertIn("Submitted wake to poppy", self.update(to="poppy").stdout)
        # A claim is identified by the verified pane, not by a claimed name.
        self.assertIn("disagrees", self.update(code=1, env={"SESSION_CHAT_PANE_NAME": "iris"}).stderr)

    def test_concurrent_callers_send_once(self):
        def race(evidence, **env):
            line = shlex.join(self.command(evidence=evidence))
            script = "; ".join(f"{{ {line}; echo rc=$?; }} >\"$HOME/race-{n}\" 2>&1 &" for n in range(3)).replace("&;", "&")
            self.run_pane(["bash", "-c", script + " wait"], **env)
            return sorted((self.root / f"race-{n}").read_text() for n in range(3))

        # This is also the first use of a new store by all three callers.
        out = race("commit-1", SESSION_CHAT_TEST="slow")
        self.assertEqual([text.split(" to ")[0] for text in out], ["Already sent", "Already sent", "Submitted wake"])
        self.assertTrue(all("rc=0" in text for text in out))
        self.assertEqual(len(self.pasted()), 1)
        # The first caller fails before it queues anything. One waiting caller
        # takes over, and the others see that result.
        out = race("commit-2", SESSION_CHAT_TEST="fail-once")
        self.assertEqual(sum("rc=1" in text for text in out), 1)
        self.assertEqual(sum(text.startswith("Submitted wake to iris") for text in out), 1)
        self.assertEqual(sum(text.startswith("Already sent") for text in out), 1)
        self.assertEqual(len(self.pasted()), 2)
        # The same collision during store setup, made certain for one caller.
        self.assertIn("Submitted wake to iris", self.update(evidence="commit-3", env={"SESSION_CHAT_TEST": "lost-setup"}).stdout)

    def test_unsafe_state_is_refused(self):
        outside = self.root / "outside"
        outside.mkdir()
        folder = self.chat / "updates"
        self.update()
        folder.rename(self.root / "updates-kept")
        folder.symlink_to(outside)
        for evidence in ("commit-1", "commit-2"):
            self.assertTrue(self.update(evidence=evidence, code=5).stdout.startswith("Unconfirmed: "))
        self.assertEqual((list(outside.iterdir()), len(self.pasted())), ([], 1))
        folder.unlink()
        (self.root / "updates-kept").rename(folder)
        record, = self.records()
        kept = record.read_text()
        # No planted, shared or damaged record leads to a second copy.
        victim = outside / "victim"
        victim.write_text(kept)
        quick = {"SESSION_CHAT_VERIFY_TIMEOUT_MS": "100"}
        for name, plant in {"link": lambda: record.symlink_to(victim), "second hard link": lambda: os.link(victim, record),
                            "empty": lambda: record.write_text(""), "damaged": lambda: record.write_text("x\ty\n")}.items():
            with self.subTest(record=name):
                record.unlink()
                plant()
                self.assertTrue(self.update(code=5, env=quick).stdout.startswith("Unconfirmed: "))
        self.assertEqual((victim.read_text(), len(self.pasted())), (kept, 1))
        record.unlink()
        record.write_text(kept)
        self.assertIn("Already sent", self.update().stdout)  # control

    def test_only_expired_generated_records_are_removed(self):
        folder = self.chat / "updates"
        folder.mkdir(mode=0o700)
        (folder / "nested").mkdir()
        generated = "0123456789abcdef\t4321\n"
        expired, recent = folder / ("a" * 64), folder / ("b" * 64)
        # Keep the uppercase hex name distinct from expired on case-insensitive filesystems.
        kept = [folder / name for name in ("a" * 63, "a" * 65, "AB" * 32, "a" * 64 + ".md", "notes", "nested/" + "a" * 64)]
        content = {"c": "", "d": "my notes\n", "e": generated + "my notes\n" * 9, "f": "0123456789abcdef\n",
                   "2": generated + "note\n", "3": "note\n" + generated, "4": generated * 2, "5": generated[:-1],
                   "6": generated + "x", "7": "0123456789abcdef\t43\0" + "21\n", "8": " " + generated}
        other = {folder / (key * 64): text for key, text in content.items()}
        for path in (expired, recent, *kept):
            path.write_text(generated)
        for path, text in other.items():
            path.write_text(text)
        shared = folder / ("1" * 64)
        shared.write_text(generated)
        os.link(shared, self.root / "shared")
        for path in (expired, *kept, *other, shared):
            os.utime(path, (time.time() - 40 * 86400,) * 2)
        self.update()
        self.assertFalse(expired.exists())
        self.assertEqual([p.name for p in (recent, *kept, *other, shared) if not p.exists()], [])

    def test_sweep_never_removes_a_fresh_claim(self):
        self.update()
        old, = self.records()
        for path in (self.chat / "sent-log.tsv", *(self.chat / "archive").iterdir()):
            path.unlink()  # the receipts have expired too
        os.utime(old, (time.time() - 40 * 86400,) * 2)
        # A second caller repeats the expired update while the first caller is
        # between checking the old record (grep or a shell read) and removing it.
        nested = shlex.join(self.command())
        shims = self.root / "shims"
        shims.mkdir()
        for tool, order in (("grep", '"$real" "$@"; rc=$?; nested; exit $rc'), ("rm", 'nested; exec "$real" "$@"')):
            (shims / tool).write_text(f"""#!/bin/bash
PATH="${{PATH#*:}}"; real=$(command -v {tool})
nested() {{ if mkdir "$HOME/nested" 2>/dev/null; then {nested} >"$HOME/nested/out" 2>&1; fi; }}
case "$*" in */updates/*) {order} ;; esac
exec "$real" "$@"
""")
            (shims / tool).chmod(0o700)
        path = f"{shims}:{self.env['PATH']}"
        self.assertIn("Submitted wake to iris", self.update(evidence="commit-2", env={"PATH": path}).stdout)
        self.assertTrue((self.root / "nested/out").read_text().startswith(("Unconfirmed: ", "Submitted wake to iris")))  # it ran
        self.update()
        self.assertIn("Already sent", self.update().stdout)
        # The terminal sees only wake IDs. Look up evidence in the private rows.
        ids = {wake[6:-1] for wake in self.pasted()[1:]}
        repeats = [row for row in self.queued() if row.split("\t")[0] in ids and "Evidence: commit-1 " in row]
        self.assertEqual(len(repeats), 1)

    def test_one_sweep_at_a_time(self):
        folder = self.chat / "updates"
        folder.mkdir(mode=0o700)
        expired, lock = folder / ("a" * 64), folder / ".sweep"
        expired.write_text("0123456789abcdef\t4321\n")
        os.utime(expired, (time.time() - 40 * 86400,) * 2)
        lock.mkdir()
        (lock / "pid").write_text(f"{os.getpid()}\n")
        self.assertIn("Submitted wake to iris", self.update().stdout)  # a busy sweep never delays a send
        self.assertTrue(expired.exists())
        ended = subprocess.Popen(["true"])
        ended.wait()
        (lock / "pid").write_text(f"{ended.pid}\n")
        self.update(evidence="commit-2")
        self.assertEqual((expired.exists(), lock.exists()), (False, False))

    def test_lock_file_that_returns_during_the_check(self):
        lock = self.chat / "updates/.sweep"
        lock.mkdir(parents=True, mode=0o700)
        lock.parent.chmod(0o700)
        (lock / "pid").write_text(f"{os.getpid()}\n")
        # The first size check misses the file. The second one finds it again.
        shims = self.root / "shims"
        shims.mkdir()
        (shims / "stat").write_text("""#!/bin/bash
case "$*" in "-c %s "*/.sweep/pid) touch "$HOME/missed"; exit 1 ;; esac
PATH="${PATH#*:}"; exec stat "$@"
""")
        (shims / "stat").chmod(0o700)
        result = self.update(env={"PATH": f"{shims}:{self.env['PATH']}"})
        self.assertTrue((self.root / "missed").exists())  # control: the check ran
        self.assertIn("Submitted wake to iris", result.stdout)
        self.assertEqual(result.stderr, "")
        self.assertEqual((lock / "pid").read_text(), f"{os.getpid()}\n")

    def test_sweep_lock_keeps_unrelated_entries(self):
        folder = self.chat / "updates"
        folder.mkdir(mode=0o700)
        expired, lock = folder / ("a" * 64), folder / ".sweep"
        ended = subprocess.Popen(["true"])
        ended.wait()
        stale = f"{ended.pid}\n"

        def tree():
            return {str(p.relative_to(lock)): p.read_text() if p.is_file() else None for p in lock.rglob("*")}

        cases = {"note": {"note": "keep\n"}, "subdirectory": {"sub/note": "keep\n"}, "hidden note": {".note": "keep\n"},
                 "note beside a stale holder": {"pid": stale, "note": "keep\n"}, "note named pid": {"pid": "keep\n"},
                 "holder with a note": {"pid": stale + "keep\n"}, "large file": {"pid": "1" * 100000 + "\n"}}
        for number, (name, files) in enumerate(cases.items()):
            with self.subTest(lock=name):
                expired.write_text("0123456789abcdef\t4321\n")
                os.utime(expired, (time.time() - 40 * 86400,) * 2)
                for path, text in files.items():
                    (lock / path).parent.mkdir(parents=True, exist_ok=True)
                    (lock / path).write_text(text)
                before = tree()
                self.assertIn("Submitted wake to iris", self.update(evidence=f"commit-{number}").stdout)
                self.assertTrue(lock.is_dir())
                self.assertEqual(tree(), before)
                self.assertTrue(expired.exists())  # skipped
            if lock.exists():
                lock.rename(self.root / f"lock-{number}")
        # A note that appears during a sweep survives its release.
        shims = self.root / "shims"
        shims.mkdir()
        (shims / "rm").write_text(f"""#!/bin/bash
case "$*" in *{expired.name}) echo keep > "$SESSION_CHAT_TARGET_MESSAGES_DIR/updates/.sweep/note" ;; esac
PATH="${{PATH#*:}}"; exec rm "$@"
""")
        (shims / "rm").chmod(0o700)
        self.update(evidence="during", env={"PATH": f"{shims}:{self.env['PATH']}"})
        self.assertFalse(expired.exists())
        self.assertEqual(tree(), {"note": "keep\n"})
        # Control: without the note, the sweep and its cleanup work again.
        (lock / "note").unlink()
        expired.write_text("0123456789abcdef\t4321\n")
        os.utime(expired, (time.time() - 40 * 86400,) * 2)
        self.update(evidence="after")
        self.assertEqual((expired.exists(), lock.exists()), (False, False))

    def test_arguments(self):
        # The longest accepted fields still fit the default send limit.
        longest = ("--fallback", "x" * 320, "--next", "n" * 160, "--reply-to", "1234567890abcdef")
        self.update(*longest, event="acknowledgement", evidence="e" * 128, change="c" * 240)
        self.assertIn("If you cannot open the task: x", self.queued()[0])
        self.assertEqual(self.pasted(), [])  # information types nothing
        self.update(evidence="plain")
        self.assertRegex(self.pasted()[0], r"^\[chat:[0-9a-f]{16}\]$")
        self.assertNotIn("cannot open", self.queued()[1])
        for fields in ({"change": "two\nlines"}, {"change": "c" * 241}, {"evidence": "two words"}, {"task": "../x"},
                       {"event": "Bad Event"}, {"to": "../x"}, {"change": ""}):
            with self.subTest(**fields):
                self.update(code=1, **fields)
        self.run_pane(["bash", str(self.stub / "send-update.sh"), "--event", "routine", "iris"], code=1)
        self.assertEqual((len(self.queued()), len(self.pasted())), (2, 1))


class Claude(Cases, unittest.TestCase):
    tree = ROOT / "plugins"
    unsafe_code, unsafe_text = 5, "Unconfirmed: "


class Codex(Cases, unittest.TestCase):
    tree = ROOT / "codex/plugins"
    # This library refuses the whole store before the update route reads it.
    unsafe_code, unsafe_text = 1, "Nothing was sent."


if __name__ == "__main__":
    unittest.main()
