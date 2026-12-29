#!/usr/bin/env python3
"""Cross-provider compact delivery using real tmux, helpers, hooks, Git and a local CI hook.

The provider CLIs are terminal stand-ins. Only the private driver supplies
commands. Chat carries data and never runs it. No paid sessions or network.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
PROVIDERS = {"claude": ROOT / "plugins", "codex": ROOT / "codex/plugins"}
sys.path.insert(0, str(PROVIDERS["codex"] / "session-workspace/scripts"))
from tmux_sandbox import Sandbox  # noqa: E402

# Keep the real pane identity, cwd, store grants and process ancestry throughout.
# Like an agent terminal, echo the paste and clear the composer on submission.
TERMINAL = r'''#!/usr/bin/env python3
import json, os, select, subprocess, sys
from pathlib import Path

name = os.environ["SESSION_CHAT_PANE_NAME"]
box = Path.home() / name
box.mkdir()
provider = Path(sys.argv[0]).name
prompt = "❯ " if provider == "claude" else "› "
def ready(submitted=""):
    transcript = prompt + submitted if submitted else ""
    print("\033[2J\033[H" + transcript + prompt, end="", flush=True)
(box / "launch").write_text(json.dumps([provider, sys.argv[1:], str(Path.cwd()),
    os.environ["SESSION_CHAT_TARGET_MESSAGES_DIR"], os.environ["SESSION_SCHEDULER_HOME"]]))
ready()
while True:
    if select.select([sys.stdin], [], [], 0.03)[0]:
        line = sys.stdin.readline()
        if not line:
            sys.exit()
        with (box / "received").open("a") as stream:
            stream.write(line)
        ready(line)
    job = box / "job"
    if job.is_file():
        argv, data, env = json.loads(job.read_text())
        job.unlink()
        result = subprocess.run(argv, input=data, capture_output=True, text=True, timeout=60,
                                env=dict(os.environ, **env))
        out = box / "tmp"
        out.write_text(json.dumps([result.returncode, result.stdout, result.stderr]))
        out.rename(box / "result")
'''

# Only the foreground label is synthetic. Use Workspace's actual runtime
# marker for the Python stand-in and delegate to the socket-pinned wrapper.
# Capture, cursor, visibility, process ancestry and every key remain real.
COMPOSER = r'''#!/usr/bin/env bash
if [ "$1" = display-message ] && [[ "${!#}" = *'#{cursor_x}'* ]]; then
    format="${!#}"
    set -- "$1" "$2" "$3" "$4" "${format//'#{pane_current_command}'/'#{@session_workspace_runtime}'}"
fi
exec "${0%/*}/pinned-tmux" "$@"
'''

# Check the received object, never the checkout. The driver verifies the
# named SHA separately because a post-receive failure does not reject a push.
CI = """#!/bin/sh
while read -r old new ref; do
    [ "$ref" = refs/heads/topic ] || continue
    outcome=failed
    if [ "$(git show "$new:answer")" = 42 ]; then outcome=passed; fi
    echo "$outcome" > "ci-$new"
done
"""


class Guidance(unittest.TestCase):
    def test_authorization_boundaries(self):
        for tree in PROVIDERS.values():
            guide = tree / "session-workspace/skills/workspace-orchestrator"
            text = " ".join((guide / "references/lifecycle.md").read_text().split())
            compact, rest = text.split("**Versioned schemas 4–6 only.**")
            versioned, common = rest.split("## Review evidence")
            with self.subTest(provider=tree):
                self.assertIn("standing project authorization", compact)
                self.assertIn("independent change audit", compact)
                self.assertNotIn("explicit user confirmation", compact)
                self.assertIn("explicit user confirmation", versioned)
                self.assertIn("explicit user commit request", versioned)
                self.assertIn("explicit user push request", versioned)
                self.assertIn("`peers.advisory` nor `orchestration.advisory`", versioned)
                self.assertIn("--approval REQUEST SUBJECT AUDIT_TTL_MINUTES", common)
                self.assertIn("separate explicit user request for deployment", common)

    def test_orchestrator_scope(self):
        for tree in PROVIDERS.values():
            guide = tree / "session-workspace/skills/workspace-orchestrator"
            skill = (guide / "SKILL.md").read_text().split("## Versioned projects")[0]
            lifecycle = (guide / "references/lifecycle.md").read_text()
            shared, authorization = lifecycle.split("## Authorization")
            for name, section in (("compact skill", skill), ("all reviewed targets", shared)):
                with self.subTest(provider=tree, section=name):
                    text = " ".join(section.split())
                    self.assertIn("Never stop or restart the session holding your own pane", text)
                    self.assertIn("stop_scope", text)
            for name, section in (("skill", skill), ("lifecycle", authorization.split("**Versioned")[0]),
                                  ("targets", (guide / "references/reviewed-git.md").read_text())):
                with self.subTest(provider=tree, policy=name):
                    text = " ".join(section.split())
                    self.assertIn("before the task", text)
                    self.assertIn("cannot expand", text)
            with self.subTest(provider=tree, assignment=True):
                assignment = " ".join(lifecycle.split("## Review evidence")[1].split("## Commit")[0].split())
                self.assertIn("target checkout", assignment)
                self.assertIn("commit, push, merge or deploy", assignment)

    def test_scoped_claude_commands(self):
        # Wrappers are optional. Check each one that ships, including its
        # helper's existence, without assuming a particular installed version.
        for name in ("session-workspace", "session-chat", "session-scheduler"):
            plugin = PROVIDERS["claude"] / name
            for command in (plugin / "commands").glob("*.md"):
                _, header, body = command.read_text().split("---", 2)
                expected = set(re.findall(r'bash "\$\{CLAUDE_PLUGIN_ROOT\}/scripts/([a-z-]+\.sh)"', body))
                if command.stem in ("workspace-start", "workspace-stop", "workspace-restart"):
                    expected.add("workspace.sh")  # Delegates to the matching skill.
                granted = set()
                for grants in re.findall(r"^allowed-tools: (.+)$", header, re.M):
                    for grant in grants.split(", "):
                        match = re.fullmatch(
                            r'Bash\(bash "\$\{CLAUDE_PLUGIN_ROOT\}/scripts/([a-z-]+\.sh)"(?: [a-z-]+)* \*\)',
                            grant)
                        self.assertIsNotNone(match, (command, grant))
                        self.assertTrue((plugin / "scripts" / match[1]).is_file(), grant)
                        granted.add(match[1])
                self.assertEqual(granted, expected, command)


class Compact(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox()
        self.addCleanup(self.box.teardown)
        wrapper = self.box.bin / "tmux"
        wrapper.rename(self.box.bin / "pinned-tmux")
        wrapper.write_text(COMPOSER)
        wrapper.chmod(0o700)
        self.home = self.box.home
        self.root = self.box.root / "project"
        self.repo = self.root / "web"
        self.remote = self.box.root / "remote.git"
        self.repo.mkdir(parents=True)
        for path in (".agent-workspace", ".tmp/scheduler", ".tmp/messages", ".tmp/contexts", ".agents/memory"):
            (self.root / path).mkdir(parents=True, mode=0o700)
        self.env = self.box.env(dict(PATH=os.environ["PATH"], SHELL="/bin/bash",
                                    LANG=os.environ.get("LANG") or "C.UTF-8",
                                    GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0",
                                    SESSION_WORKSPACE_AGENT_READY_SETTLE_MS="100",
                                    SESSION_WORKSPACE_AGENT_READY_TIMEOUT="15"))
        self.installs = {}
        for runtime, tree in PROVIDERS.items():
            stub = self.box.bin / runtime
            stub.write_text(TERMINAL)
            stub.chmod(0o700)
            for plugin in ("session-chat", "session-scheduler", "session-workspace"):
                src = tree / plugin
                manifest = f".{runtime}-plugin/plugin.json"
                version = json.loads((src / manifest).read_text())["version"]
                cache = self.home / f".{runtime}/plugins/cache/girishattri-plugins" / plugin / version
                self.installs[runtime, plugin] = shutil.copytree(src, cache)

        def git(*args):
            return subprocess.check_output(["git", *args], cwd=self.repo, env=self.env, text=True).strip()
        git("init", "-q", "--bare", str(self.remote))
        git("init", "-q", "-b", "main")
        git("config", "user.name", "Example")
        git("config", "user.email", "example@example.invalid")
        (self.repo / "AGENTS.md").write_text(
            "Dispatch and commit reviewed changes. Push topic normally to origin and verify CI. No release.\n")
        (self.repo / "answer").write_text("0\n")
        git("add", "AGENTS.md", "answer")
        git("commit", "-qm", "Initial")
        git("switch", "-qc", "topic")
        git("remote", "add", "origin", str(self.remote))
        hook = self.remote / "hooks/post-receive"
        hook.write_text(CI)
        hook.chmod(0o700)
        git("push", "-q", "origin", "main", "topic")
        self.base = git("rev-parse", "HEAD")
        self.assertEqual((self.remote / ("ci-" + self.base)).read_text().strip(), "failed")

    def test_release_strategies(self):
        (self.root / "api").mkdir()
        config = self.root / ".agent-workspace/workspace.json"
        coords = dict(remote="origin", work_branch="topic", release_branch="main")
        targets = dict(web=dict(coords, strategy="ff-only-v1"), api=coords)
        layout = dict(project="x", repos=dict(web="web", api="api"), reviewed_git=dict(targets=targets))
        for runtime in PROVIDERS:
            ws = PROVIDERS[runtime] / "session-workspace/scripts/workspace.sh"

            def run(action, valid=True):
                result = subprocess.run(["bash", ws, action, "--json"], cwd=self.root, env=self.env,
                                        capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode == 0, valid, (result.stdout, result.stderr))
                if action == "doctor":
                    return {c["id"]: c for c in json.loads(result.stdout)["checks"]}
                if valid:
                    return json.loads(result.stdout)["orchestration"]

            with self.subTest(provider=runtime):
                targets["web"] = dict(coords, strategy="ff-only-v1")
                config.write_text(json.dumps(layout))
                plan = run("plan")
                self.assertTrue(plan["advisory"])
                self.assertEqual({t["id"]: t["deploy"] for t in plan["targets"]}, {
                    "web": dict(strategy="ff-only-v1", align_work_after_release=False),
                    "api": dict(strategy="merge-no-ff-v1", align_work_after_release=False)})
                checks = run("doctor")
                self.assertEqual(checks["config.validation"]["status"], "OK")
                for name, strategy in (("web", "ff-only-v1"), ("api", "merge-no-ff-v1")):
                    self.assertIn(strategy, checks["orchestration." + name]["message"])
                self.assertEqual(json.loads(config.read_text()), layout)
                for bad in (dict(strategy="fast"), dict(strategy=None), dict(strategy=False),
                            dict(strategy="ff-only-v1", align_work_after_release=True),
                            dict(strategy="ff-only-v1", align_work_after_release=0),
                            dict(strategy="ff-only-v1", command="echo")):
                    targets["web"] = dict(coords, **bad)
                    config.write_text(json.dumps(layout))
                    run("plan", valid=False)
                targets["web"] = dict(coords, strategy="ff-only-v1", align_work_after_release=True)
                config.write_text(json.dumps(layout))
                errors = run("doctor", valid=False)
                self.assertEqual(errors["config.validation"]["status"], "ERROR")
                self.assertNotIn("orchestration.web", errors)

    def wait_file(self, path):
        deadline = time.monotonic() + 70
        while not path.is_file():
            if time.monotonic() > deadline:
                self.fail(f"Timed out waiting for {path.name} in {path.parent.name}")
            time.sleep(0.03)
        return path.read_text()

    def invoke(self, pane, *args, data="", env=None, ok=True):
        folder = self.home / pane
        draft = folder / "staging"
        draft.write_text(json.dumps([list(map(str, args)), data, env or {}]))
        draft.rename(folder / "job")
        result = folder / "result"
        status, out, err = json.loads(self.wait_file(result))
        result.unlink()
        self.assertEqual(status == 0, ok, (pane, args, status, out, err))
        return out

    def helper(self, pane, action, *args, **kwargs):
        plugin = "session-scheduler" if action.startswith("task-") else "session-chat"
        path = self.installs[self.runtimes[pane], plugin] / "scripts" / (action + ".sh")
        return self.invoke(pane, "bash", path, *args, **kwargs)

    def receive(self, pane, sender, request=None, notice=True):
        runtime = self.runtimes[pane]
        chat = self.installs[runtime, "session-chat"]
        # A wake contains no sender or body. Check the bound record first.
        queue = self.root / ".tmp/messages/queue" / (pane + ".tsv")
        ids = []
        for row in queue.read_text().splitlines():
            key, _, name, _ = row.split("\t", 3)
            if name == sender and (request is None or request == key):
                ids.append(key)
        self.assertTrue(ids, (sender, pane, request))
        uid = ids[-1]
        before = self.helper(sender, "delivery-status", uid)
        self.assertIn(f"sender={sender}@", before)
        self.assertIn(f"recipient={pane}@", before)
        self.assertIn("instance=matching", before)
        self.assertIn("state=pending", before)
        self.assertIn("transport=submitted", before)
        lines = self.wait_file(self.home / pane / "received").splitlines()
        for line in lines:
            self.assertRegex(line, r"^\[chat:[a-f0-9]{16}\]$")
        prompt = f"[chat:{uid}]"
        self.assertEqual(lines.count(prompt), 1)
        data = json.dumps(dict(hook_event_name="UserPromptSubmit", prompt=prompt), separators=(",", ":"))
        var = "CLAUDE_PLUGIN_ROOT" if runtime == "claude" else "PLUGIN_ROOT"
        raw = self.helper(pane, "detect-incoming-message", "UserPromptSubmit", data=data, env={var: str(chat)})
        history = self.helper(sender, "delivery-status", uid, "--history")
        self.assertIn("state=received", history)
        # Every notice of Scheduler has its mark, and an ordinary message has none.
        marks = re.findall(r"\tadopted\ttask:(task-[0-9a-f-]+):(assigned|(?:review|done|blocked):[0-9]+)\n", history)
        self.assertEqual((len(marks), history.count("\tadopted\t")), (notice, notice), history)
        if marks and marks[0][1] == "assigned":
            task = json.loads((self.root / f".tmp/scheduler/tasks/{marks[0][0]}.json").read_text())
            self.assertEqual([entry["event"] for entry in task["history"] if entry.get("message") == uid], ["assigned"])
        self.assertNotIn(uid, queue.read_text())
        shown = json.loads(raw)["hookSpecificOutput"]["additionalContext"]
        # Follow the read command of a shortened dispatch, as the agent does.
        path = re.search(r"Read the full text before you act: cat '([^']+)'", shown)
        return prompt + "\n" + shown + (Path(path[1]).read_text() if path else "")

    def launch(self, runtime, other, *, visible=True):
        owner, worker, reviewer = "x-orchestrator-1", "x-web-executor-a", "x-web-reviewer-b"
        self.runtimes = {owner: runtime, worker: runtime, reviewer: other}
        config = dict(project="x", repos={"web": "web"},
                      runtimes=dict(orchestrator=runtime, executor=runtime, reviewer=other),
                      reviewed_git=dict(targets=dict(web=dict(remote="origin", work_branch="topic",
                                                             release_branch="main", align_work_after_release=True))))
        (self.root / ".agent-workspace/workspace.json").write_text(json.dumps(config))
        ws = ["bash", self.installs[runtime, "session-workspace"] / "scripts/workspace.sh"]
        result = subprocess.run([*ws, "start", "--no-attach"], cwd=self.root, env=self.env,
                                text=True, capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.wait_file(self.home / owner / "launch")
        plan = json.loads(self.invoke(owner, *ws, "plan", "--json"))
        self.assertTrue(plan["peers"]["advisory"] and plan["orchestration"]["advisory"])
        target, = plan["orchestration"]["targets"]
        self.assertEqual(target["deploy"], dict(strategy="merge-no-ff-v1", align_work_after_release=True))
        self.assertEqual(target["cwd"], str(self.repo))
        self.assertEqual((target["remote"], target["work_branch"], target["release_branch"]),
                         ("origin", "topic", "main"))
        self.assertIn("Dispatch and commit reviewed changes. Push topic normally to origin",
                      self.invoke(owner, "cat", "web/AGENTS.md"))
        for role, label in (("executor", "a"), ("reviewer", "b")):
            self.invoke(owner, *ws, "start", "--checkout", "web", "--role", role, "--label", label,
                        "--show" if visible else "--hide")
        rows = json.loads(self.invoke(owner, *ws, "status", "--json"))
        for pane in (worker, reviewer):
            record, = [r["worker"] for r in rows if r["pane"] == pane]
            self.assertEqual((record["owner"], record["checkout"]), (owner, "web"))
            provider, argv, cwd, mail, ledger = json.loads(self.wait_file(self.home / pane / "launch"))
            self.assertEqual((provider, cwd), (self.runtimes[pane], str(self.repo)))
            self.assertEqual((mail, ledger), tuple(str(self.root / ".tmp" / d) for d in ("messages", "scheduler")))
            dirs = ([argv[i+1] for i, a in enumerate(argv) if a == "--add-dir"] if provider == "codex"
                    else json.loads(argv[argv.index("--settings")+1])["permissions"]["additionalDirectories"])
            self.assertIn(mail, dirs)
            self.assertIn(ledger, dirs)
        return owner, worker, reviewer, str(plan["orchestration"]["gates"]["audit_ttl_minutes"])

    def drive(self, runtime, other):
        objective = "Set answer to 42"
        owner, worker, reviewer, ttl = self.launch(runtime, other)
        h = self.helper
        # A hard failure after creation leaves a recoverable, unassigned ID.
        h(owner, "task-new", objective, "--stage", "execute", "--workflow", "demo",
          "--reviewer", reviewer, "--meta", "approval_mode=git", "--assign", "missing",
          "--prompt", objective, ok=False)
        task, = (self.root / ".tmp/scheduler/tasks").glob("*.json")
        tid = task.stem
        self.assertEqual(json.loads(task.read_text())["status"], "created")
        requests = []
        for value in ("41", "42"):
            h(owner, "task-assign", worker, tid, objective)
            assignment = self.receive(worker, owner)
            self.assertIn(objective, assignment)
            self.assertIn("Use existing grants", assignment)
            self.assertNotIn("on the first attempt", assignment)
            self.assertIn("Limit changes to the assigned checkout", assignment)
            self.assertIn("Do not commit, push, merge or deploy during implementation", assignment)
            self.assertIn("independent review and authorization for each", assignment)
            self.invoke(worker, "sh", "-c", 'cat > answer', data=value + "\n")
            self.invoke(worker, "git", "add", "answer")

            def subject(pane):
                diff = self.invoke(pane, "git", "diff", "--cached", "--binary")
                self.assertIn("+" + value, diff)
                return hashlib.sha256(diff.encode()).hexdigest()

            sha = subject(worker)
            h(worker, "task-review", tid, f"REVIEW {sha} staged answer")
            hint = self.receive(reviewer, worker)
            match = re.search(r"task-status (\S+) --review-delivery (\S+) ([0-9a-f]{64})", hint)
            self.assertIsNotNone(match, hint)
            self.assertNotIn("staged answer", hint)
            ident, basename, digest = match.groups()
            self.assertEqual(ident, tid)
            packet = h(reviewer, "task-status", tid, "--review-delivery", basename, digest)
            self.assertIn(f"REVIEW {sha}", packet)
            self.assertIn("APPROVE <subject>", packet)
            request = packet.splitlines()[0].split("\t")[1]
            self.assertNotIn(request, requests)
            requests.append(request)
            self.assertEqual(sha, subject(reviewer))
            actual = self.invoke(reviewer, "git", "show", ":answer")
            if actual != "42\n":
                h(reviewer, "task-block", tid, "Expected 42, found " + actual.strip())
                self.assertIn("Expected 42", h(owner, "task-status", tid))
                self.assertEqual(json.loads(task.read_text())["status"], "blocked")
                continue
            self.assertEqual(len(requests), 2)
            verdict = f"APPROVE {sha} {request} staged value is 42"
            before = task.read_bytes()
            h(worker, "task-done", tid, "--force", verdict, ok=False)
            h(reviewer, "task-done", tid, verdict.replace(request, requests[0]), ok=False)
            self.assertEqual(task.read_bytes(), before)
            h(reviewer, "task-done", tid, verdict)
            measured = hashlib.sha256(
                self.invoke(owner, "git", "-C", "web", "diff", "--cached", "--binary").encode()).hexdigest()
            h(owner, "task-status", tid, "--approval", requests[0], measured, ttl, ok=False)
            h(owner, "task-status", tid, "--approval", request, "0"*64, ttl, ok=False)
            receipt = json.loads(h(owner, "task-status", tid, "--approval", request, measured, ttl))
            self.assertEqual((receipt["reviewer"], receipt["subject"]), (reviewer, sha))
            self.assertFalse(receipt["release_authorized"])
            break
        else:
            self.fail("no independently accepted correction")

        # The synthetic project's instructions authorize only a normal topic push.
        h(owner, "send-message", worker, "Commit the reviewed answer and push topic to origin")
        self.assertIn("Commit the reviewed answer", self.receive(worker, owner, notice=False))
        def git(*args):
            return self.invoke(worker, "git", *args).strip()

        self.assertEqual(git("branch", "--show-current"), "topic")
        git("commit", "-qm", objective)
        committed = self.invoke(worker, "git", "diff", "--binary", "HEAD^", "HEAD")
        self.assertEqual(hashlib.sha256(committed.encode()).hexdigest(), measured)
        git("fetch", "origin")
        self.assertEqual(git("status", "--porcelain"), "")
        self.assertEqual(git("rev-list", "--left-right", "--count", "origin/topic...topic"), "0\t1")
        h(owner, "task-status", tid, "--approval", request, measured, ttl)
        git("push", "origin", "topic")
        head = git("rev-parse", "HEAD")
        self.assertEqual(git("ls-remote", "origin", "refs/heads/topic").split()[0], head)
        self.assertEqual(git("ls-remote", "origin", "refs/heads/main").split()[0], self.base)
        self.assertEqual((self.remote / ("ci-" + head)).read_text().strip(), "passed")

    def test_claude_to_codex(self):
        self.drive("claude", "codex")

    def test_codex_to_claude(self):
        self.drive("codex", "claude")

    def test_queued_review_recovery(self):
        # A queued Stop delivery has no visible prompt header. The reviewer
        # must be able to reconcile it even when Scheduler is unavailable.
        owner, worker, reviewer, _ = self.launch("claude", "codex", visible=False)
        mail = self.root / ".tmp/messages"
        for index, pane in enumerate((owner, reviewer)):
            runtime = self.runtimes[pane]
            chat = self.installs[runtime, "session-chat"]
            var = "CLAUDE_PLUGIN_ROOT" if runtime == "claude" else "PLUGIN_ROOT"
            for key, bound, ledger in (("aaaabbbb", True, True), ("bbbbcccc", True, False),
                                       ("ccccdddd", False, True)):
                with self.subTest(provider=runtime, bound=bound, ledger=ledger):
                    key = f"{index:08x}{key}"
                    name = f"1-2-{key}-{worker}-to-{pane}.md" if bound else f"legacy-{key}.md"
                    path = mail / name
                    path.write_text("Review task ID: example-1\nPRIVATE_BODY\n")
                    path.chmod(0o600)
                    self.invoke(worker, "bash", "-c",
                                'source "$1/scripts/lib.sh" && pane=$(resolve_pane "$2") && '
                                'target=$(delivery_identity "$pane" "$2") && '
                                'delivery_enqueue "$2" "$3" dispatch "$4" "$5" "$MESSAGES_DIR" "$target" "$TMUX_PANE"', "_",
                                self.installs[self.runtimes[worker], "session-chat"], pane, key, worker, path)
                    env = {var: str(chat)}
                    if not ledger:
                        env["SESSION_SCHEDULER_HOME"] = ""
                    raw = self.helper(pane, "detect-incoming-message", "Stop", env=env,
                                      data='{"hook_event_name":"Stop","stop_hook_active":false}')
                    self.assertIn("state=received", self.helper(worker, "delivery-status", key))
                    hint = json.loads(raw)["reason"]
                    self.assertNotIn("PRIVATE_BODY", hint)
                    self.assertNotIn(str(mail), hint)
                    self.assertIn("example-1", hint)
                    self.assertEqual(worker in hint, bound)
                    self.assertEqual("--review-delivery" in hint, bound and ledger)
                    self.assertEqual("Unverified" in hint, not (bound and ledger))

    def test_ordinary_feedback(self):
        # Ordinary tasks can ask their owner for feedback. They can never
        # serve as the independent approval required by reviewed Git.
        first, third, second, ttl = self.launch("claude", "codex")
        tasks = self.root / ".tmp/scheduler/tasks"
        for owner, worker in ((first, second), (second, first)):
            with self.subTest(owner=owner):
                h = self.helper
                before = set(tasks.glob("*.json"))
                route = ("--reviewer", owner, "--assign", worker, "--prompt", "Check the example")
                h(owner, "task-new", "Example", "--stage", "execute", "--workflow", "demo",
                  "--meta", "approval_mode=git", *route, ok=False)
                self.assertEqual(before, set(tasks.glob("*.json")))
                h(owner, "task-new", "Example", *route)
                task, = set(tasks.glob("*.json")) - before
                ordinary = self.receive(worker, owner)
                self.assertIn("Check the example", ordinary)
                self.assertNotIn("Do not commit, push, merge or deploy", ordinary)
                h(worker, "task-review", task.stem, "Check the observed value")
                request = json.loads(task.read_text())["meta"]["review_request_msg_id"]
                feedback = self.receive(owner, worker, request)
                self.assertIn("Check the observed value", feedback)
                self.assertNotIn("--review-delivery", feedback)
                h(owner, "task-done", task.stem, "Feedback complete")
                h(owner, "task-status", task.stem, "--approval", request, "0"*64, ttl, ok=False)
            # Even with three panes, an ordinary request sent by the owner
            # cannot be verified as a review submitted by the assignee.
            with self.subTest(sender=owner):
                before = set(tasks.glob("*.json"))
                h(owner, "task-new", "Question", "--reviewer", worker, "--assign", third,
                  "--prompt", "Read the example")
                task, = set(tasks.glob("*.json")) - before
                h(owner, "task-review", task.stem, "Check my question")
                request = json.loads(task.read_text())["meta"]["review_request_msg_id"]
                feedback = self.receive(worker, owner, request)
                self.assertIn("Check my question", feedback)
                self.assertNotIn("--review-delivery", feedback)


if __name__ == "__main__":
    unittest.main(verbosity=2)
