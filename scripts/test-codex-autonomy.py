#!/usr/bin/env python3
"""Codex policy and packaged helpers, always on synthetic, isolated stores."""
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

PLUGINS = Path(__file__).resolve().parents[1] / "codex/plugins"
CHAT = PLUGINS / "session-chat/scripts"
SCHED = PLUGINS / "session-scheduler/scripts"
POLICY = runpy.run_path(str(PLUGINS / "session-workspace/scripts/harness-policy.py"))
REQUEST = "abcdef12"
SUBJECT = "a" * 64


class Cases(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.mail = self.base / "messages"
        self.mail.mkdir(mode=0o700)
        self.store = self.base / "scheduler"
        for folder in ("tasks", "prompts", "handoffs"):
            (self.store / folder).mkdir(mode=0o700, parents=True)
        self.env = dict(PATH=os.environ["PATH"], HOME=str(self.base),
                        SESSION_CHAT_TARGET_MESSAGES_DIR=str(self.mail), SESSION_SCHEDULER_HOME=str(self.store))
        self.people = ("owner", "worker", "auditor")
        self.task = dict(id="sample", status="review", assigner="owner", reviewer="auditor", assignee="worker",
                         history=[dict(event="review", actor="worker", note="REVIEW " + SUBJECT + " tests")],
                         meta=dict(review_request_msg_id=REQUEST, review_dispatch_status="queued",
                                   review_prompt_file=str(self.store / "prompts/sample-review.md")))
        self.path = self.store / "tasks/sample.json"
        self.save()

    def save(self):
        self.path.write_text(json.dumps(self.task))
        self.path.chmod(0o600)

    def context(self, role):
        return POLICY["Context"]("enforce", role, {"reviewer":"auditor", "orchestrator":"owner", "executor":"worker"}[role],
                                 self.base, self.base, self.base/"config", "owner", frozenset(["worker"]),
                                 frozenset(["auditor"]), (), (self.store,), (self.mail,), self.base/"a", self.base/"b",
                                 {}, scoped=True, peers=True, owner="owner", plan_panes=frozenset(self.people),
                                 scheduler_root=self.store, audit_ttl_minutes=10)

    def policy(self, script, args, allowed, role="orchestrator"):
        plugin = script.parents[1].name
        try:
            with patch.dict(os.environ, self.env, clear=True):
                POLICY["validate_helper"](self.context(role), plugin, script.name, args)
        except POLICY["PolicyFailure"] as error:
            self.assertFalse(allowed, (args, str(error)))
        else:
            self.assertTrue(allowed, args)

    def run_helper(self, script, args, success=True):
        result = subprocess.run(["bash", str(script), *args], env=self.env, cwd=self.base,
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode == 0, success, (script.name, args, result.stderr))
        return result.stdout

    def message(self, sender, seconds=1000000):
        name = f"{int(time.time())-seconds}-7-{REQUEST}-{sender}-to-auditor.md"
        path = self.mail / name
        path.write_text("synthetic")
        path.chmod(0o600)
        return path

    def test_scheduler_assignment_policy(self):
        self.task["status"] = "done"
        self.save()
        drafts = self.mail / "drafts"
        drafts.mkdir(mode=0o700)
        for actor in ("owner", "worker"):
            (drafts / actor).mkdir(mode=0o700)
            file = drafts / actor / "task.md"
            file.write_text("fixture")
            file.chmod(0o600)
        new = ["fixture", "--stage", "execute", "--workflow", "demo", "--meta", "approval_mode=git",
               "--reviewer", "auditor", "--assign", "worker"]
        for policy in [POLICY, runpy.run_path(str(PLUGINS.parents[1]/"plugins/session-workspace/scripts/harness-policy.py"))]:
            with patch.dict(globals(), POLICY=policy):
                for actor in ("owner", "worker"):
                    prompt = ["--prompt-file", str(drafts / actor / "task.md")]
                    self.policy(SCHED/"task-new.sh", new + prompt, actor == "owner")
                    self.policy(SCHED/"task-assign.sh", ["worker", "sample", *prompt], actor == "owner")
                self.policy(SCHED/"task-new.sh", new + ["--prompt", "test"], True)
                self.policy(SCHED/"task-new.sh", new + ["--prompt", "test"], False, "executor")
                for bad in (["--prompt", " "], ["--prompt", "a", "b"], ["--force", "yes", "--prompt", "task"]):
                    self.policy(SCHED/"task-new.sh", new + bad, False)
                for pane in ("foreign", "auditor"):
                    self.policy(SCHED/"task-new.sh", new[:-1] + [pane, "--prompt", "fixture"], False)
                for flag in ("--board", "--doctor"):
                    self.policy(SCHED/"task-status.sh", [flag], True)
                    self.policy(SCHED/"task-status.sh", [flag, "one"], False)
                for ttl in ("10", "11"):
                    self.policy(SCHED/"task-status.sh", ["sample", "--approval", REQUEST, SUBJECT, ttl], ttl == "10")

    def test_cleanup_store_binding(self):
        fallback = self.base / "provider/messages"
        fallback.mkdir(mode=0o700, parents=True)
        fake = fallback / "1-7-abcdef12-worker-to-auditor.md"
        fake.write_text("unrelated")
        for script, var in [(CHAT/"clean-messages.sh", "SESSION_CHAT_TARGET_MESSAGES_DIR"),
                            (SCHED/"tasks-clean.sh", "SESSION_SCHEDULER_HOME")]:
            self.policy(script, [], True)
            for path in ["", "relative", "/", str(self.base / "foreign")]:
                with self.subTest(script=script.name, path=path), patch.dict(self.env, {var:path, "CODEX_HOME":str(fallback.parent)}):
                    self.policy(script, [], False)
                    self.policy(script, ["--apply","--preview-sha256",SUBJECT], False)
                    if path in ("", "relative"):
                        self.run_helper(script, [], False)
            with patch.dict(self.env, {"CODEX_HOME":str(fallback.parent)}):
                del self.env[var]
                self.run_helper(script, ["--apply"], False)
                self.assertTrue(fake.exists())

    def test_ambiguous_message_identity(self):
        normal = self.message("worker")
        ambiguous = []
        for suffix in ("worker-to-team-to-auditor", "worker-to-to-auditor", "a-to-b-to-c-to-d"):
            f = self.mail / f"1-7-abcdef12-{suffix}.md"
            f.write_text("retain")
            f.chmod(0o600)
            ambiguous.append(f)
        for script in [CHAT/"list-messages.sh", CHAT/"clean-messages.sh"]:
            for args in [[], ["--recipient","auditor"], ["--sender","worker"]]:
                output = self.run_helper(script, args)
                self.assertIn(normal.name, output)
                self.assertTrue(all(f.name not in output for f in ambiguous), output)
        clean = CHAT/"clean-messages.sh"
        token = re.search(r"Preview SHA256\s+([a-f0-9]{64})", self.run_helper(clean, []))[1]
        self.run_helper(clean, ["--apply","--preview-sha256",token])
        self.assertFalse(normal.exists())
        self.assertTrue(all(f.exists() for f in ambiguous))

    def test_changed_under_cleanup_lock(self):
        # Inject a cooperating change just after acquisition, before removal.
        # Use the packaged lock protocol and a private copy of the scheduler.
        import shutil
        scripts = self.base / "copy"
        shutil.copytree(SCHED, scripts)
        clean = scripts / "tasks-clean.sh"
        self.task.update(status="done", updated_at="2001-01-01T00:00:00Z")
        self.save()
        previous = self.store / "tasks/earlier.json"
        previous.write_text(json.dumps({**self.task, "id":"earlier"}))
        orphan = self.store / "handoffs/zz-orphan"
        orphan.mkdir()
        os.utime(orphan,(1,1))
        args = ["--older-than","7d","--status","done"]
        with (scripts/"lib.sh").open("a") as f:
            f.write("""
eval "$(declare -f acquire_task_lock | sed '1s/acquire_task_lock/fixture_lock/')"
acquire_task_lock() {
  fixture_lock "$1" || return 1
  if [ "$1" = "$CHANGE_ON" ]; then
    printf late > "$ADDED_FILE"
  fi
}
""")
        for key, target in [("sample", self.store/"prompts/sample-review.md"), ("zz-orphan", orphan/".late")]:
            with self.subTest(target=target.name), patch.dict(self.env, CHANGE_ON=key, ADDED_FILE=str(target)):
                preview = self.run_helper(clean,args)
                token = re.search(r"Preview SHA256\s+([a-f0-9]{64})", preview)[1]
                self.run_helper(clean,args+["--apply","--preview-sha256",token],False)
                self.assertTrue(target.exists() and self.path.exists() and previous.exists() and orphan.exists())
                self.assertFalse(any((self.store/"locks").iterdir()))
                target.unlink()
                os.utime(orphan,(1,1))

    def test_dependency_creation_during_cleanup(self):
        # Simulate a cleanup that already holds the parent lock at its
        # final selection check. Creation must wait or refuse publication.
        lock = self.store / "locks/sample.lock"
        lock.mkdir(mode=0o700, parents=True)
        (lock / "pid").write_text(f"{os.getpid()}\n")
        create = SCHED / "task-new.sh"
        args = ["Dependent", "--depends-on", "sample,sample"]
        with patch.dict(self.env, SESSION_SCHEDULER_LOCK_TIMEOUT_SECS="0"):
            self.run_helper(create, args, False)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        self.assertEqual(list(lock.parent.iterdir()), [lock])
        (lock / "pid").unlink()
        lock.rmdir()
        self.task.update(status="done", updated_at="2001-01-01T00:00:00Z")
        self.save()
        cmd = SCHED / "tasks-clean.sh"
        options = ["--older-than", "7d", "--status", "done"]
        token = re.search(r"Preview SHA256\s+([a-f0-9]{64})", self.run_helper(cmd, options))[1]
        self.assertIn("Created task", self.run_helper(create, args))
        self.assertFalse(any(lock.parent.iterdir()))
        self.run_helper(cmd, options + ["--apply", "--preview-sha256", token], False)
        self.assertIn("kept sample (referenced by", self.run_helper(cmd, options))
        self.assertTrue(self.path.exists())

    def test_shared_prompts_and_indirect_dependencies(self):
        # A survivor protects a cycle. Its outgoing dependencies survive too,
        # while an incoming edge from another old task does not protect that task.
        self.task["depends_on"] = ["alpha"]
        self.save()
        for key, deps in [("alpha", ["beta"]), ("beta", ["alpha", "leaf"]),
                          ("leaf", []), ("beta-ack", ["alpha"]), ("other", [])]:
            path = self.path.with_name(key + ".json")
            path.write_text(json.dumps(dict(id=key, status="done", depends_on=deps,
                                            updated_at="2001-01-01T00:00:00Z")))
        # beta-ack's review file is also beta's review acknowledgement.
        shared = self.store / "prompts/beta-ack-review.md"
        shared.write_text("retained")
        own = self.store / "prompts/other-ack-review.md"
        own.write_text("removed")
        clean = SCHED / "tasks-clean.sh"
        args = ["--older-than", "7d", "--status", "done"]
        preview = self.run_helper(clean, args)
        token = re.search(r"Preview SHA256\s+([a-f0-9]{64})", preview)[1]
        self.run_helper(clean, args + ["--apply", "--preview-sha256", token])
        self.assertEqual({p.stem for p in self.path.parent.glob("*.json")}, {"alpha", "beta", "leaf", "sample"})
        self.assertTrue(shared.exists())
        self.assertFalse(own.exists())

    def test_cleanup_scope_and_late_child(self):
        planner = runpy.run_path(str(SCHED / "cleanup/selection.py"))
        self.task.update(status="done", updated_at="2001-01-01T00:00:00Z")
        self.save()
        folder = self.store / "handoffs/sample"
        nested = folder / "tasks"
        nested.mkdir(mode=0o700, parents=True)
        (nested / "old").write_text("old")
        hidden = [self.store / "prompts/.ignored.md", self.store / "handoffs/.ignored",
                  self.store / "tasks/.ignored.json"]
        hidden[0].write_text("unrelated")
        hidden[1].mkdir()
        hidden[2].write_text("unrelated")
        for path in hidden:
            os.utime(path, (1, 1))
        def plan():
            return planner["selection"](self.store, "7d", 604800, "done")[2]
        entries = plan()
        self.assertTrue(all(path not in entries for path in hidden))
        late = folder / ".late"
        late.write_text("preserve")
        with self.assertRaises((OSError, ValueError)):
            planner["remove"](entries)
        self.assertTrue(late.exists() and self.path.exists())
        # A fresh selection includes hidden children of a confirmed directory.
        planner["remove"](plan())
        self.assertFalse(folder.exists() or self.path.exists())
        self.assertTrue(all(path.exists() for path in hidden))

    def test_owner_redelivery(self):
        path = Path(self.task["meta"]["review_prompt_file"])
        raw = f"Review task ID: sample\nTask name: example\nReviewer: auditor\nReview request: REVIEW {SUBJECT} tests\n"
        path.write_text(raw)
        path.chmod(0o600)
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        helper = SCHED/"task-status.sh"
        def delivery(sender, uid, recipient="auditor"):
            name = f"12345-7-{uid}-{sender}-to-{recipient}.md"
            file = self.mail/name
            wire = f"[re:{REQUEST}] " + raw if sender == "owner" else raw
            file.write_text(wire)
            file.chmod(0o600)
            return ["sample","--review-delivery",name,hashlib.sha256(wire.encode()).hexdigest()]
        original = delivery("worker",REQUEST)
        forwarded = delivery("owner","deadbeef")
        self.policy(CHAT / "dispatch-to-session.sh", ["--reply-to", REQUEST, "auditor", str(path)], True)
        for args in [original, forwarded]:
            self.policy(helper,args,True,"reviewer")
            self.policy(helper,args,False,"executor")
            result = self.evidence("auditor",args)
            self.assertIn(raw,result)
            self.assertIn("Review request\t"+REQUEST,result)
            self.evidence("worker",args,False)
        for args in [delivery("worker","1234abcd"), delivery("other","deadbeef"),
                     delivery("owner","deadbeef","worker"), ["sample","--review-delivery","../bad",sha]]:
            self.policy(helper,args,False,"reviewer")
            self.evidence("auditor",args,False)
        with patch.dict(self.env,SESSION_CHAT_TARGET_MESSAGES_DIR=str(self.base/"other")):
            self.policy(helper,forwarded,False,"reviewer")
            self.evidence("auditor",forwarded,False)
        copy = self.mail/forwarded[2]
        # Reissuing the very same packet must invalidate an earlier owner copy.
        self.task["meta"]["review_request_msg_id"] = "01234567"
        self.save()
        self.evidence("auditor",forwarded,False)
        self.task["meta"]["review_request_msg_id"] = REQUEST
        self.save()
        for body in [raw, "[re:01234567] "+raw, f"[re:{REQUEST}] [re:{REQUEST}] "+raw,
                     f"[re:{REQUEST}] "+raw+"changed"]:
            copy.write_text(body)
            self.evidence("auditor",forwarded[:3]+[hashlib.sha256(copy.read_bytes()).hexdigest()],False)
        copy.write_text(raw+"changed")
        self.evidence("auditor",forwarded,False)
        self.evidence("auditor",forwarded[:3]+[hashlib.sha256(copy.read_bytes()).hexdigest()],False)
        copy.unlink()
        copy.symlink_to(path)
        self.policy(helper,forwarded,False,"reviewer")
        self.evidence("auditor",forwarded,False)

    def test_session_discovery(self):
        # Exercise the public Bash gate. Only the selected provider lookup
        # is stubbed. The other provider uses the same helper basenames.
        import shlex
        gate = POLICY["validate_bash"]
        def check(name, args, allow, role="orchestrator", provider="codex"):
            path = self.base / "plugins/cache/fixture/session-manager/1/scripts" / name
            command = shlex.join(["bash", str(path), *args])
            def selected(ctx, token):
                self.assertEqual(token, str(path))
                return provider, "session-manager", name
            with self.subTest(name=name, args=args, role=role, provider=provider):
                with patch.dict(gate.__globals__, trusted_script=selected):
                    if allow:
                        gate(self.context(role), command, {"command": command})
                    else:
                        with self.assertRaises(POLICY["PolicyFailure"]):
                            gate(self.context(role), command, {"command": command})

        tool = "list-sessions.sh"
        check(tool, [], True)
        check(tool, ["--archived-only"], True)
        check(tool, [str(self.base / "sample space"), "--archived-only", "--json"], True)
        check(tool, ["--archived", "--json"], True)
        check(tool, ["--json"], False, "reviewer")
        check(tool, ["--archived-only"], False, "executor")
        check(tool, ["--archived", "--archived-only"], False)
        check(tool, ["--json", "--json"], False)
        check(tool, ["--project=/sample"], False)
        check(tool, ["--typo"], False)
        check(tool, ["all", "--archived-only"], False, provider="claude")
        check(tool, ["sample"], True, provider="claude")

        # Selection is read-only. The internal lookup is never a direct skill call.
        preview = "prepare-delete.sh"
        check(preview, [], True)
        check(preview, [""], True)
        check(preview, ["sample title"], True)
        check(preview, ["sample title"], False, "reviewer")
        check(preview, ["sample title"], False, "executor")
        check(preview, ["sample title"], False, provider="claude")
        check(preview, ["sample", "--archived"], False)
        check(preview, ["--all"], False)
        check("search-sessions.sh", ["sample title"], False)
        check("delete-session.sh", ["--archived-only", "--json"], False)
        bulk = "delete-all-sessions.sh"
        check(bulk, ["--plan"], True)
        check(bulk, ["--plan"], False, provider="claude")
        for provider in ("codex", "claude"):
            check(bulk, ["--confirmed"], True, provider=provider)
            check(bulk, [], False, provider=provider)
            check(bulk, ["--confirmed", "/other-project"], False, provider=provider)
            check(bulk, ["--archived"], False, provider=provider)
            check(bulk, ["--confirmed"], False, "executor", provider)
            check(bulk, ["--confirmed"], False, "reviewer", provider)

    def test_pilot(self):
        summarize = runpy.run_path(str(Path(__file__).with_name("codex-pilot-summary.py")))["summarize"]
        skill = "session-chat:reply"
        row = dict(date="2026-12-01", role="reviewer", skill=skill, profile="full",
                   choice="skill", reads=1, operations=2, refusal="policy", recovered=True, outcome="verified")
        start = date(2026, 12, 1)
        sample = [json.dumps({**row, "date": "2026-12-%02d" % n}) for n in (1,30,31)]
        result, = summarize(sample, start, {skill})
        self.assertEqual((result["eligible"], result["operations"], result["recovered"]), (2,4,2))
        for invalid in [dict(note="synthetic text"), dict(outcome="failed"), dict(skill="unknown")]:
            with self.assertRaisesRegex(ValueError, "invalid anonymous observation"):
                summarize([json.dumps({**row, **invalid})], start, {skill})

    def test_filters(self):
        old = self.message("worker")
        other = self.message("owner", 10)
        for name in ["list-messages.sh", "clean-messages.sh"]:
            script = CHAT / name
            for args in [[], ["--sender", "worker", "--recipient", "auditor"], ["--older-than", "7d"]]:
                self.policy(script, args, True)
                output = self.run_helper(script, args)
                self.assertIn(old.name, output)
                self.assertEqual(other.name in output, not args and name == 'list-messages.sh')
            aliases = ["--from", "worker", "--to", "auditor"]
            listing = name == "list-messages.sh"
            self.policy(script, aliases, listing)
            result = self.run_helper(script, aliases, listing)
            if listing:
                self.assertIn(old.name, result)
                self.assertNotIn(other.name, result)
            for args in [["--from","worker","--sender","owner"], ["--to","worker","--recipient","owner"],
                         ["--sender"], ["--recipient","--apply"],
                         ["--sender","worker","--sender","owner"], ["--older-than","99999999999999999999d"]]:
                self.policy(script, args, False)
                self.run_helper(script, args, False)
        self.assertTrue(old.exists() and other.exists())
        # Codex may see both selected caches. Never suggest Codex-only flags
        # to an executable using the other basename.
        for name in ("messages-list.sh", "messages-clean.sh"):
            self.policy(CHAT / name, ["--from", "worker", "--to", "auditor"], True)
            self.policy(CHAT / name, ["--sender", "worker"], False)
            self.policy(CHAT / name, ["--older-than", "7d"], False)
            self.policy(CHAT / name, ["--older-than", "7"], name == "messages-clean.sh")
            self.policy(CHAT / name, ["--apply", "--preview-sha256", SUBJECT], False)

    def test_preview(self):
        msg = self.message("worker")
        self.task.update(status="done", updated_at="2001-01-01T00:00:00Z")
        self.save()
        for script in [CHAT / "clean-messages.sh", SCHED / "tasks-clean.sh"]:
            args = ["--older-than", "7d"]
            self.policy(script, args, True)
            self.policy(script, args + ["--apply"], False)
            self.policy(script, args, False, "reviewer")
            self.policy(script, ["--older-than","7"], True)
            bare = self.run_helper(script, ["--older-than", "7"])
            self.assertIn("older-than=7s\tseconds=7" if script.parent == CHAT else "older-than=7d\tseconds=604800", bare)
            prev = self.run_helper(script, args)
            self.assertIn("older-than=7d\tseconds=604800", prev)
            token = re.search(r"Preview SHA256\s+([a-f0-9]{64})", prev)[1]
            apply = ["--apply","--preview-sha256", token]
            self.policy(script, args + apply, True)
            self.policy(script, ["--older-than","7"] + apply, False)
            self.policy(script, ["--older-than","7d","--older-than","1d"] + apply, False)
            self.run_helper(script, ["--older-than","6d"] + apply, False)
            if script.parent == CHAT:
                added = self.message("owner")
            else:
                added = self.store / "prompts/extra.md"
                added.write_text("orphan")
                os.utime(added,(1,1))
            self.run_helper(script, args + apply, False)
            self.assertTrue(added.exists())
            self.assertTrue((msg if script.parent == CHAT else self.path).exists())
            token = re.search(r"Preview SHA256\s+([a-f0-9]{64})", self.run_helper(script, args))[1]
            self.run_helper(script, args + ["--apply", "--preview-sha256",token])
            self.assertFalse(added.exists())
            self.assertFalse((msg if script.parent == CHAT else self.path).exists())

    def test_context(self):
        script = PLUGINS / "knowledge/scripts/remove-context.sh"
        for flag in ["--dry-run", "--confirmed"]:
            self.policy(script, ["sample", flag], True)
            self.policy(script, ["sample", flag], False, "reviewer")
        self.policy(script, ["sample", "--dry-run","--confirmed"], False)

    def test_search(self):
        ctx = self.context("reviewer")
        for cmd in ["rg --no-config -n -e 'sample' src", "sed -n '10,30p' src/sample.py"]:
            POLICY["validate_reviewer_exact"](ctx, cmd, self.base)
        with self.assertRaises(POLICY["PolicyFailure"]):
            POLICY["validate_reviewer_exact"](ctx, "rg -n -e sample src", self.base)

    def evidence(self, actor, args, allowed=True):
        result = subprocess.run(["python3","-I","-B",str(SCHED/"review/evidence.py"), actor, *args],
                                env=self.env, capture_output=True, text=True, timeout=8)
        self.assertEqual(result.returncode == 0, allowed, result.stderr)
        if not allowed:
            self.assertEqual(result.stdout, "")
        return result.stdout

    def test_verdict_forms(self):
        # The ordinary cases exercise literal user notes. Their short IDs
        # grant no reviewed Git approval. Test that separate workflow below.
        draft = self.mail / "drafts/auditor/verdict.md"
        draft.parent.mkdir(parents=True, mode=0o700)
        draft.write_text("fixture")
        draft.chmod(0o600)
        for operation, note in [("done", "APPROVE aa33bb7"), ("block", "Duplicate callback at sample.py:20"),
                                ("block", "Old response overwrites view at screen.py:42")]:
            helper = SCHED / f"task-{operation}.sh"
            self.policy(helper, ["sample", note], True, "reviewer")
            self.policy(helper, ["sample", "--note-file", str(draft)], True, "reviewer")
            self.policy(helper, ["sample", "--note-file", str(draft), note], False, "reviewer")
            self.policy(helper, ["sample", "--force", note], False, "reviewer")
        for n, tail in [(8, ["--note-file", str(draft)]), (9, ["APPROVE 38f205f"])]:
            self.task["contract"] = dict(generation=n, owner="owner", reviewer="auditor")
            self.save()
            self.policy(SCHED / "task-done.sh", ["sample", "--generation", str(n), *tail], True, "reviewer")

    def test_packet(self):
        reviewer = self.context("reviewer")
        target = self.message("worker")
        self.assertTrue(POLICY["own_message_readable"](reviewer, target, target))
        unrelated = target.with_name(target.name.replace("-to-auditor.", "-to-another."))
        self.assertNotEqual(target, unrelated)
        unrelated.write_bytes(target.read_bytes())
        unrelated.chmod(0o600)
        self.assertFalse(POLICY["own_message_readable"](reviewer, unrelated, unrelated))
        owner = self.message("owner")
        self.assertTrue(POLICY["own_message_readable"](reviewer, owner, owner))
        packet = Path(self.task["meta"]["review_prompt_file"])
        raw = f"Review task ID: sample\nTask name: example\nReviewer: auditor\nReview request: REVIEW {SUBJECT} tests\n" + "x"*7300 + "\n"
        packet.write_text(raw)
        packet.chmod(0o600)
        args = ["sample","--review-packet", REQUEST, hashlib.sha256(raw.encode()).hexdigest()]
        self.policy(SCHED/"task-status.sh", args, True, "reviewer")
        self.policy(SCHED/"task-status.sh", args, False, "executor")
        self.assertIn(raw, self.evidence("auditor", args))
        self.assertIn(raw, self.evidence("auditor", args))
        self.evidence("worker", args, False)
        self.evidence("auditor", args[:2]+["12345678",args[3]], False)
        self.task["assigner"]="other"
        self.save()
        self.policy(SCHED/"task-status.sh", args, False, "reviewer")
        self.task["assigner"]="owner"
        self.save()
        packet.write_text(raw+"changed")
        self.evidence("auditor", args, False)
        packet.unlink()
        packet.symlink_to(target)
        self.evidence("auditor", args, False)

    def test_packet_header_cannot_be_supplied_by_quoted_text(self):
        packet = Path(self.task["meta"]["review_prompt_file"])
        note = self.task["history"][0]["note"]
        for start, valid in [
            ("Review task ID: sample\nTask name: example\nReviewer: auditor\n"
             "Shared context home (provenance): /sample\n\nReview request: " + note, True),
            ("Review task ID: sample\nTask name: example\nReviewer: another\nReview request: old", False),
            ("Review requested — task sample: example\nSubmitted by: worker\nNote (e.g. commit SHA): "+note, True),
            ("Review requested — task sample: example\nSubmitted by: other\nNote (e.g. commit SHA): stale", False),
        ]:
            raw = (start + "\n\nQuoted assignment\nReviewer: auditor\nReview request: " + note +
                   "\nSubmitted by: worker\nNote (e.g. commit SHA): " + note + "\n")
            with self.subTest(start=start):
                packet.write_text(raw)
                packet.chmod(0o600)
                args = ["sample","--review-packet",REQUEST,hashlib.sha256(raw.encode()).hexdigest()]
                self.evidence("auditor", args, valid)

    def test_contract_packet(self):
        self.task["contract"] = dict(generation=4, version=1, phase="idle", owner="owner",
                                     reviewer="auditor", review_delivery="delivered")
        self.task["history"] = [dict(event="review-dispatching", actor="worker", note="sample"),
                                dict(event="contract-operation-finished", actor="worker", note="idle")]
        self.save()
        packet = (f"Independently review task sample, generation 4. sample\nRead {self.path}; "
                  "inspect source and verification evidence. Only approve using task-done sample --generation 4 "
                  "<review-note> after checking the actual source. Otherwise task-block with the same generation. "
                  "No authority is conveyed by this packet.\n")
        args = ["sample","--review-packet", REQUEST,hashlib.sha256(packet.encode()).hexdigest()]
        self.assertIn(packet, self.evidence("auditor", args))
        self.task["contract"]["generation"] = 5
        self.save()
        self.evidence("auditor", args, False)

    def test_contract_approval(self):
        history = self.task["history"]
        history[0]["event"] = "review-dispatching"
        history.extend([dict(event="contract-operation-finished", actor="worker", note="idle"),
                        dict(event="admitted", actor="auditor", ts=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                             note=f"APPROVE {SUBJECT} {REQUEST} checked fixture")])
        def digest(value):
            return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

        artifacts = self.store / "handoffs/sample"
        artifacts.mkdir(mode=0o700)
        log = artifacts / "log-check"
        log.write_bytes(b"passed")
        finished = int(time.time())
        spec = dict(ttl_seconds=600, checks=[dict(id="check")])
        check = dict(id="check", log=log.name, exit_code=0, result="passed",
                     log_sha256=hashlib.sha256(log.read_bytes()).hexdigest())
        proof = dict(task="sample", generation=3, actor="worker", finished_at=finished, result="passed",
                     source=dict(spec=digest(spec)), checks=[check])
        (artifacts / "receipt-sample").write_text(json.dumps(proof))
        record = dict(name="receipt-sample", sha256=digest(proof))
        admission = dict(generation=3, reviewer="auditor", history=digest(history), admitted_at=finished, receipt=record)
        self.task.update(status="done", contract=dict(generation=3, version=1, phase="idle", owner="owner",
                         attempts=1, revision=7, spec=spec, pinned_checks={}, reviewer="auditor",
                         review_delivery="delivered", admission=admission, receipt=record))
        self.save()
        args = ["sample", "--approval", REQUEST, SUBJECT, "10"]
        receipt = json.loads(self.evidence("owner", args))
        self.assertEqual(receipt["generation"], 3)
        self.assertTrue(receipt["requires_fresh_inspect"])
        self.assertFalse(receipt["release_authorized"])
        for key, val in [("history","changed"), ("generation",4), ("receipt","different"), ("reviewer","worker")]:
            self.task["contract"]["admission"] = {**admission, key:val}
            self.save()
            self.evidence("owner", args, False)

        self.task["contract"]["admission"] = admission
        self.save()
        log.write_bytes(b"changed")
        self.evidence("owner", args, False)

    def test_file_approval(self):
        key = "0123456789abcdef"
        path = self.store / "prompts" / f"sample-verdict-{key}.md"
        path.write_text(f"APPROVE {SUBJECT} {REQUEST} all checks passed\n")
        path.chmod(0o600)
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        self.task["status"] = "done"
        self.task["meta"]["verdict_events"] = {key:dict(
            event_id=key,transition="done",request_msg_id=REQUEST,generation=None,actor="auditor",
            artifact=str(path),artifact_sha256=sha)}
        self.task["history"].append(dict(ts=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                         event="done",actor="auditor",note=f"summary (verdict {path} sha256:{sha})"))
        self.save()
        args = ["sample","--approval",REQUEST,SUBJECT,"10"]
        self.assertFalse(json.loads(self.evidence("owner", args))["release_authorized"])
        path.write_text("changed")
        self.evidence("owner", args, False)

    def test_approval(self):
        self.task["status"]="done"
        verdict = dict(ts=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), event="done", actor="auditor",
                       note=f"APPROVE {SUBJECT} {REQUEST} checks passed")
        self.task["history"].append(verdict)
        self.save()
        args = ["sample","--approval",REQUEST,SUBJECT,"10"]
        self.policy(SCHED/"task-status.sh",args,True)
        self.policy(SCHED/"task-status.sh",args,False,"reviewer")
        self.policy(SCHED/"task-status.sh",args[:-1]+["11"],False)
        for other in ["", str(self.base)]:
            with patch.dict(self.env, SESSION_SCHEDULER_HOME=other):
                self.policy(SCHED/"task-status.sh",args,False)
        self.assertIn("Review request\t" + REQUEST, self.run_helper(SCHED/"task-status.sh", ["sample"]))
        receipt = json.loads(self.evidence("owner",args))
        self.assertEqual(receipt["subject"], SUBJECT)
        self.assertEqual(receipt["request"], REQUEST)
        self.assertEqual(receipt["reviewer_evidence"], "checks passed")
        self.evidence("owner",args[:3]+["b"*64,"10"],False)
        for key,value in [("actor","worker"),("ts","2001-01-01T12:00:00Z"),("ts","2099-01-01T00:00:00Z"),
                          ("note","APPROVE"),("note","do not "+verdict["note"]),("note",verdict["note"].replace(REQUEST,"deadbeef"))]:
            self.task["history"][-1]={**verdict,key:value}
            self.save()
            self.evidence("owner",args,False)


class Delivery(unittest.TestCase):
    def fixture(self, provider):
        test = runpy.run_path(str(Path(__file__).with_name("test-verdict-events.py")))["Verdicts"]()
        test.setUp()
        self.addCleanup(test.tearDown)
        f = test.fixture(provider, "workflow")
        (f["messages"] / "drafts/master").mkdir(mode=0o700)
        return test, f

    def test_reviewed_workflow(self):
        for provider in ("codex", "claude"):
            with self.subTest(provider=provider):
                test, f = self.fixture(provider)
                def call(actor, operation, *args, **kwargs):
                    return test.run_helper(f, actor, "task-" + operation + ".sh", *args, **kwargs)
                draft = test.draft(f, b"Verify two lines.\nKeep $HOME literal.\n", actor="master")
                args = ["example", "--workflow", "demo", "--stage", "execute", "--reviewer", "reviewer",
                        "--meta", "approval_mode=git", "--assign", "executor", "--prompt-file"]
                failed = call("master", "new", *args, str(test.draft(f, actor="foreign")), ok=False)
                self.assertNotEqual(failed.returncode, 0)
                store = Path(f["env"]["SESSION_SCHEDULER_HOME"]) / "tasks"
                self.assertEqual(list(store.glob("*.json")), [])
                call("master", "new", *args, str(draft))
                path, = store.glob("*.json")
                tid = path.stem
                packet = (f["log"]/"payload.md").read_text()
                self.assertIn(draft.read_text().strip(), packet)
                self.assertIn("task-review", packet)
                self.assertNotIn("session-scheduler:task-done", packet)
                self.assertEqual((f["log"]/"dispatch.log").read_text(), "executor\n")
                def deny(actor, operation, *args):
                    before = path.read_bytes()
                    self.assertNotEqual(call(actor, operation, *args, ok=False).returncode, 0)
                    self.assertEqual(path.read_bytes(), before)
                deny("executor", "done", tid, "--force", "bypass")
                deny("master", "assign", "executor", tid, "--stage", "plan", "bypass")
                deny("executor", "review", tid, "incomplete")
                deny("foreign", "review", tid, f"REVIEW {SUBJECT} passed")
                call("executor", "review", tid, f"REVIEW {SUBJECT} passed")
                meta = test.data(f, tid)["meta"]
                request = meta["review_request_msg_id"]
                wire = Path(meta["review_prompt_file"]).read_bytes().rstrip(b"\n") + b"\n"
                peer = PLUGINS if provider == "claude" else PLUGINS.parents[1] / "plugins"
                other = dict(f, scripts=peer / "session-scheduler/scripts")
                view = test.run_helper(other, "reviewer", "task-status.sh", tid, "--review-packet",
                                       request, hashlib.sha256(wire).hexdigest())
                self.assertEqual(view.stdout.encode(), wire)
                approval = f"APPROVE {SUBJECT} {request} verified"
                deny("executor", "done", tid, approval)
                deny("reviewer", "done", tid, "--force", approval.replace(SUBJECT, "b"*64))
                deny("reviewer", "done", tid, approval.replace(request, "deadbeef"))
                if provider == "claude":
                    call("reviewer", "done", tid, "--note-file", str(test.draft(f, approval.encode())))
                else:
                    call("reviewer", "done", tid, approval)
                receipt = json.loads(call("master", "status", tid, "--approval", request, SUBJECT, "10").stdout)
                self.assertEqual(receipt["reviewer_evidence"], "verified")
                self.assertFalse(receipt["release_authorized"])
                deny("master", "status", tid, "--approval", "deadbeef", SUBJECT, "10")

    def test_assignment_recovery_and_correction(self):
        for provider in ("codex", "claude"):
            with self.subTest(provider=provider):
                test, f = self.fixture(provider)
                def master(script, *args, **kwargs):
                    return test.run_helper(f, "master", "task-"+script+".sh", *args, **kwargs)
                setup = ["--workflow", "demo"]
                assign = ["--assign", "executor", "--prompt", "verify example"]
                result = master("new", "original", *setup, *assign, ok=False, extra={"PROBE_DISPATCH":"fail"})
                self.assertNotEqual(result.returncode, 0)
                store = Path(f["env"]["SESSION_SCHEDULER_HOME"]) / "tasks"
                original, = store.glob("*.json")
                self.assertIn(original.stem, result.stderr)
                self.assertEqual(json.loads(original.read_text())["status"], "created")
                self.assertEqual((f["log"]/"dispatch.log").read_text(), "executor\n")
                master("assign", "executor", original.stem, "--prompt", "retry safely")
                test.run_helper(f, "executor", "task-block.sh", original.stem, "needs a correction")
                master("new", "fix", *setup, "--meta", "fix_of="+original.stem, *assign)
                fix, = set(store.glob("*.json"))-{original}
                test.run_helper(f, "executor", "task-done.sh", fix.stem, "resolved")
                status = master("status", "--workflow", "demo").stdout
                self.assertIn("done=1  blocked=1", status)
                self.assertIn(f"Correction\t{original.stem}\t{fix.stem}\tdone\tlinked", status)
                self.assertEqual(json.loads(original.read_text())["status"], "blocked")
                self.assertIn(original.stem, master("status", "--board").stdout)
                result = master("status", "--doctor", ok=False)
                self.assertIn("session-chat", result.stdout + result.stderr)
                master("new", "follow up", "--depends-on", fix.stem, "--workflow", "demo",
                       "--assign", "executor", "--eta", "10", "--context", "auto", "--prompt", "verify changes")
                follow, = set(store.glob("*.json")) - {original, fix}
                task = test.data(f, follow.stem)
                self.assertEqual(task["status"], "assigned")
                self.assertTrue(Path(task["meta"]["handoff_file"]).is_file())
                self.assertEqual(task["depends_on"], [fix.stem])

    def test_review_to_approval_with_installed_forms(self):
        # Reuse the recording transport and synthetic pane ancestry from the
        # cross-provider suite. No real recipient, store or active workspace.
        fixture = runpy.run_path(str(Path(__file__).with_name("test-verdict-events.py")))["Verdicts"]()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        for kind in ("inline", "draft"):
            with self.subTest(kind=kind):
                f = fixture.fixture("codex", kind)
                task = fixture.new(f, review=False)
                fixture.run_helper(f, "executor", "task-review.sh", task, f"REVIEW {SUBJECT} tested fixture")
                meta = fixture.data(f, task)["meta"]
                request = meta["review_request_msg_id"]
                packet = Path(meta["review_prompt_file"]).read_bytes().rstrip(b"\n") + b"\n"
                sha = hashlib.sha256(packet).hexdigest()
                view = fixture.run_helper(f, "reviewer", "task-status.sh", task, "--review-packet", request, sha)
                self.assertEqual(view.stdout.encode(), packet)
                if kind == "draft":
                    # Carry a verified owner relay all the way through the
                    # verdict and the owner's approval check.
                    relay_id = "cafefade" if request != "cafefade" else "feedface"
                    relay = f["messages"] / f"987654-9-{relay_id}-master-to-reviewer.md"
                    wire = f"[re:{request}] ".encode() + packet
                    relay.write_bytes(wire)
                    relay.chmod(0o600)
                    delivery = fixture.run_helper(f, "reviewer", "task-status.sh", task, "--review-delivery",
                                                  relay.name, hashlib.sha256(wire).hexdigest())
                    first, content = delivery.stdout.split("\n", 1)
                    self.assertEqual(first, "Review request\t" + request)
                    self.assertEqual(content.encode(), packet)
                    self.assertNotEqual(first.split("\t")[1], relay_id)
                note = f"APPROVE {SUBJECT} {request} verified fixture"
                args = [note] if kind == "inline" else ["--note-file", str(fixture.draft(f, note.encode()))]
                fixture.run_helper(f, "reviewer", "task-done.sh", task, *args)
                result = fixture.run_helper(f, "master", "task-status.sh", task, "--approval", request, SUBJECT, "10")
                receipt = json.loads(result.stdout)
                self.assertEqual(receipt["reviewer_evidence"], "verified fixture")
                self.assertFalse(receipt["release_authorized"])
                before = fixture.task_path(f, task).read_bytes()
                refused = fixture.run_helper(f, "reviewer", "task-done.sh", task, note, ok=False)
                self.assertNotEqual(refused.returncode, 0)
                self.assertEqual(before, fixture.task_path(f, task).read_bytes())


if __name__ == "__main__":
    unittest.main()
