#!/usr/bin/env python3
"""Run the documented release strategies against disposable Git histories."""
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
GUIDE = "session-workspace/skills/workspace-orchestrator/references/lifecycle.md"
PROVIDERS = {"claude": ROOT / "plugins" / GUIDE, "codex": ROOT / "codex/plugins" / GUIDE}
HEADING = "### Release ahead of work"


PUSH_CHECK = "Before pushing release, run `"
# The harness below applies these sentences, so the guide must keep them.
DECISION = (
    "3. work-to-release is empty. Only `merge-no-ff-v1` may instead pass [the release-ahead check](#release-ahead-of-work);",
    "When work-to-release is empty, gate 3 passes and needs no further check.",
    "Gate 3 then passes only when all three results hold:",
    "The first command succeeds and prints nothing.",
    "The second command succeeds and prints exactly one ID.",
    "The third command succeeds and prints the same ID twice.",
    "A command that fails is missing evidence, not a pass.",
    "If the two IDs differ, stop and report without pushing release.",
    "so fetch the full history first.",
    "or a release branch that fails gate 3 of [the deployment preflight](#deployment-preflight)",
)


def push_check(path):
    text = " ".join(path.read_text().split())
    if PUSH_CHECK not in text:
        raise AssertionError(f"{path} does not check release before pushing it")
    return text.split(PUSH_CHECK)[1].split("`")[0]


def replacement_check(path):
    text = " ".join(path.read_text().split())
    match = re.search(r"7\. `([^`]+)` succeeds and prints nothing\.", text)
    if not match or "proves all seven gates:" not in text:
        raise AssertionError(f"{path} does not stop on replacement refs")
    return match.group(1)


def documented_commands(path):
    text = path.read_text()
    if HEADING not in text:
        raise AssertionError(f"{path} does not say when release may be ahead of work")
    block = re.search(r"```bash\n(.*?)```", text.split(HEADING)[1], re.S)
    commands = block.group(1).strip().splitlines()
    if len(commands) != 3:
        raise AssertionError(f"{path} must document three commands: {commands}")
    return commands


class GitFixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="release gate ")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.repo = self.home / "repo"
        self.repo.mkdir()
        self.env = {"HOME": temp.name, "PATH": os.environ["PATH"], "LC_ALL": "C",
                    "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_ALLOW_PROTOCOL": "file"}
        for role in ("AUTHOR", "COMMITTER"):
            self.env[f"GIT_{role}_NAME"] = "Example"
            self.env[f"GIT_{role}_EMAIL"] = "example@example.invalid"
        self.git("init", "-q", "-b", "production")
        self.commit("app", "base")
        self.git("branch", "topic")
        self.work("one")

    def git(self, *args):
        return subprocess.run(("git", *args), cwd=self.repo, env=self.env, check=True,
                              text=True, capture_output=True).stdout.strip()

    def commit(self, name, text):
        with (self.repo / name).open("a") as handle:
            handle.write(text + "\n")
        self.git("add", name)
        self.git("commit", "-qm", text)

    def work(self, text):
        self.git("checkout", "-q", "topic")
        self.commit("app", text)

    def deploy(self, *options, source="topic"):
        self.git("checkout", "-q", "production")
        self.git("merge", "-q", "--no-ff", *options, "-m", "deploy", source)


class ReleaseGate(GitFixture):
    def ahead(self):
        return int(self.git("rev-list", "--count", "refs/heads/topic..refs/heads/production"))

    def run_documented(self, command):
        command = command.replace("<work_branch>", "topic").replace("<release_branch>", "production")
        self.assertNotIn("<", command)
        return subprocess.run(("bash", "-c", command), cwd=self.repo, env=self.env,
                              text=True, capture_output=True)

    def accepted(self, path):
        """Apply gates 7 and 3 as the guide states them."""
        replaced = self.run_documented(replacement_check(path))
        return replaced.returncode == 0 and not replaced.stdout and self.gate_3(path)

    def gate_3(self, path):
        if self.ahead() == 0:
            return True
        first, second, third = documented_commands(path)
        own, base = self.run_documented(first), self.run_documented(second)
        bases = base.stdout.split()
        if own.returncode or own.stdout or base.returncode or len(bases) != 1:
            return False
        return self.same_trees(third.replace("<merge_base>", bases[0]))

    def same_trees(self, command):
        result = self.run_documented(command)
        ids = result.stdout.split()
        return result.returncode == 0 and len(ids) == 2 and ids[0] == ids[1]

    def pushable(self, path):
        return self.same_trees(push_check(path))

    def check_push(self, expected):
        for provider, path in PROVIDERS.items():
            with self.subTest(provider=provider, push=True):
                self.assertEqual(self.pushable(path), expected)

    def check(self, expected, ahead):
        self.assertEqual(self.ahead(), ahead)
        for provider, path in PROVIDERS.items():
            with self.subTest(provider=provider):
                self.assertEqual(self.accepted(path), expected)

    def test_repeated_default_deployments_pass(self):
        self.check(True, ahead=0)
        for count, text in enumerate(("two", "three"), start=1):
            self.deploy()
            self.check_push(True)
            self.work(text)
            # The old rule refused here: release holds the deployment merge.
            self.check(True, ahead=count)

    def test_aligned_deployment_passes(self):
        self.deploy()
        self.git("checkout", "-q", "topic")
        self.git("merge", "-q", "--ff-only", "production")
        self.work("two")
        self.check(True, ahead=0)

    def test_direct_release_commit_is_refused(self):
        self.deploy()
        self.commit("hotfix", "hotfix")
        self.work("two")
        self.check(False, ahead=2)

    def test_release_commit_under_a_later_merge_is_refused(self):
        self.deploy()
        self.commit("hotfix", "hotfix")
        self.work("two")
        self.deploy()
        self.work("three")
        self.check(False, ahead=3)

    def test_reverted_release_is_refused(self):
        self.deploy()
        self.git("revert", "--no-edit", "-m", "1", "HEAD")
        self.work("two")
        self.check(False, ahead=2)

    def test_content_added_inside_a_merge_is_refused(self):
        self.deploy("--no-commit")
        (self.repo / "extra").write_text("extra\n")
        self.git("add", "extra")
        self.git("commit", "-qm", "deploy")
        self.check_push(False)
        self.work("two")
        self.check(False, ahead=1)
        # A later clean merge keeps the extra file, so it stays refused.
        self.deploy()
        self.work("three")
        self.check(False, ahead=2)

    def test_work_dropped_inside_a_merge_is_refused(self):
        self.deploy("-s", "ours")
        self.check_push(False)
        self.work("two")
        self.check(False, ahead=1)

    def test_conflict_with_a_merge_is_refused(self):
        self.deploy("--no-commit")
        (self.repo / "app").write_text("base\nchanged in the merge\n")
        self.git("add", "app")
        self.git("commit", "-qm", "deploy")
        self.work("two")
        self.check(False, ahead=1)

    def test_change_that_a_merge_driver_would_drop_is_refused(self):
        # A preview of the merge looks right here: the driver silently replaces
        # the release change with the version from work.
        self.git("config", "merge.preferwork.driver", "cp %B %A")
        self.git("checkout", "-q", "topic")
        self.commit(".gitattributes", "app merge=preferwork")
        self.deploy("--no-commit")
        (self.repo / "app").write_text("hotfix\n")
        self.git("add", "app")
        self.git("commit", "-qm", "deploy")
        self.work("two")
        self.check(False, ahead=1)
        self.deploy()
        self.check_push(True)

    def test_two_shared_commits_are_refused(self):
        # Clean, but release did not take the side branch through work.
        self.git("branch", "side", "production")
        self.deploy()
        self.side_merge()
        self.work("two")
        self.check(False, ahead=2)

    def test_check_writes_nothing(self):
        self.deploy()
        self.work("two")
        before = self.git("count-objects", "-v")
        self.check(True, ahead=1)
        self.assertEqual(self.git("count-objects", "-v"), before)

    def side_merge(self, *options):
        """Merge one side branch into work and, separately, into release."""
        self.git("checkout", "-q", "side")
        self.commit("feature", "feature")
        self.git("checkout", "-q", "topic")
        self.git("merge", "-q", "--no-ff", "-m", "side", "side")
        self.deploy(*options, source="side")

    def retire_on_work(self):
        self.git("checkout", "-q", "production")
        self.commit("retired", "retired")
        self.git("branch", "side")
        self.git("checkout", "-q", "topic")
        self.git("merge", "-q", "-m", "sync", "production")
        self.git("rm", "-q", "retired")
        self.git("commit", "-qm", "retire")

    def test_deletion_dropped_before_a_side_merge_is_refused(self):
        # Release has only merges, and the last one matches its source branch.
        # It would still ship a file that work deleted.
        self.retire_on_work()
        self.deploy("-s", "ours")
        self.side_merge()
        self.assertIn("A\tretired", self.git("diff", "--name-status", "topic", "production"))
        self.check(False, ahead=2)

    def test_deletion_undone_by_a_side_merge_is_refused(self):
        self.retire_on_work()
        self.deploy()
        self.check_push(True)
        self.side_merge("--no-commit")
        self.git("checkout", "side", "--", "retired")
        self.git("commit", "-qm", "deploy")
        self.assertIn("A\tretired", self.git("diff", "--name-status", "topic", "production"))
        self.check(False, ahead=2)

    def test_merge_from_another_branch_is_refused(self):
        self.deploy()
        self.git("checkout", "-q", "-b", "other", "topic")
        self.commit("other", "other")
        self.deploy(source="other")
        self.work("two")
        self.check(False, ahead=3)

    def test_extra_merge_without_changes_passes(self):
        # Release has only merges, and the next deployment ships work exactly.
        self.git("checkout", "-q", "-b", "other", "production")
        self.git("merge", "-q", "--no-ff", "-m", "side", "topic")
        self.deploy(source="other")
        self.work("two")
        self.check(True, ahead=2)

    def test_shallow_history_is_refused_until_fetched(self):
        self.deploy()
        self.work("two")
        self.deploy()
        self.work("three")
        full = self.home / "full.git"
        self.git("init", "-q", "--bare", "-b", "topic", str(full))
        self.git("push", "-q", str(full), "production", "topic")
        self.repo = self.home / "shallow"
        subprocess.run(("git", "clone", "-q", "--depth", "2", "--no-single-branch", full.as_uri(),
                        str(self.repo)), env=self.env, check=True, capture_output=True)
        self.git("branch", "production", "origin/production")
        for expected in (False, True):
            for provider, path in PROVIDERS.items():
                with self.subTest(provider=provider, full_history=expected):
                    self.assertEqual(self.accepted(path), expected)
            if not expected:
                self.git("fetch", "-q", "--unshallow")

    def test_release_commit_copied_to_work_is_refused(self):
        # The files match. Only the first command sees the commit made directly
        # on release.
        self.deploy()
        self.commit("hotfix", "hotfix")
        self.git("checkout", "-q", "topic")
        self.git("cherry-pick", "production")
        self.deploy()
        self.work("two")
        self.check(False, ahead=3)

    def test_same_named_tag_does_not_hide_a_release_commit(self):
        # The tag names a state that passes. The branch has moved on.
        self.deploy()
        self.git("tag", "production")
        self.git("commit", "-q", "--allow-empty", "-m", "direct")
        self.work("two")
        self.check(False, ahead=2)

    def test_same_named_work_tag_does_not_hide_a_release_commit(self):
        self.deploy()
        self.commit("hotfix", "hotfix")
        self.git("tag", "topic")
        self.git("checkout", "-q", "refs/heads/topic")
        self.check(False, ahead=2)

    def replace(self, branch, tree):
        """Show another commit with the same parents and the given files."""
        parents = self.git("rev-list", "--parents", "-n", "1", branch).split()[1:]
        other = self.git("commit-tree", tree, *(a for p in parents for a in ("-p", p)), "-m", "shown")
        self.git("replace", branch, other)

    def check_controls(self, gate_3, push=None):
        for path in PROVIDERS.values():
            self.assertEqual(self.gate_3(path), gate_3)
            if push is not None:
                self.assertEqual(self.pushable(path), push)

    def test_replaced_release_merge_is_refused(self):
        self.deploy("--no-commit")
        (self.repo / "extra").write_text("extra\n")
        self.git("add", "extra")
        self.git("commit", "-qm", "deploy")
        self.replace("production", "topic^{tree}")
        self.work("two")
        # Controls: gate 3 alone passes on the shown files, not on the real ones.
        self.check_controls(True)
        self.env["GIT_NO_REPLACE_OBJECTS"] = "1"
        self.check_controls(False)
        del self.env["GIT_NO_REPLACE_OBJECTS"]
        self.check(False, ahead=1)

    def test_replaced_work_commit_is_refused_when_release_is_not_ahead(self):
        self.git("checkout", "-q", "-b", "local", "production")
        self.commit("local-only", "local-only")
        self.replace("topic", "local^{tree}")
        self.check(False, ahead=0)
        # Controls: without gate 7 this deploys files that work does not have.
        self.check_controls(True)
        self.deploy()
        self.check_controls(True, push=True)
        self.env["GIT_NO_REPLACE_OBJECTS"] = "1"
        self.assertIn("local-only", self.git("diff", "--name-only", "topic", "production"))
        self.check_controls(False, push=False)

    def test_both_lifecycle_rules_agree(self):
        for provider, path in PROVIDERS.items():
            with self.subTest(provider=provider):
                text = " ".join(path.read_text().split())
                self.assertNotIn("or release ahead of work", text)
                self.assertNotIn("release is not ahead of work", text)
                for sentence in DECISION:
                    self.assertIn(sentence, text)
        self.assertEqual(*(path.read_text().split("## Deployment preflight")[1].split("## On-demand workers")[0]
                           for path in PROVIDERS.values()))


class FastForward(GitFixture):
    """Execute the shipped procedure against a bare remote and observe every update."""

    def setUp(self):
        super().setUp()
        self.remote = self.home / "remote.git"
        self.git("init", "--bare", "-q", str(self.remote))
        self.git("remote", "add", "upstream", self.remote.as_uri())
        self.base = self.git("rev-parse", "production")
        self.first = self.git("rev-parse", "topic")
        self.work("two")
        self.tip = self.git("rev-parse", "topic")
        self.git("push", "-q", "upstream", "topic", "production")
        self.updates = self.remote / "updates"
        hook = self.remote / "hooks/post-receive"
        hook.write_text("#!/bin/sh\ncat >>updates\n")
        hook.chmod(0o700)
        self.config = self.home / "workspace.json"
        self.target = dict(remote="upstream", work_branch="topic", release_branch="production",
                           strategy="ff-only-v1")
        self.configure()
        self.approved = ["web", self.base, self.tip]
        self.binding = None
        self.binding = self.step(PROVIDERS["claude"], "prepare")["binding"]

    def configure(self):
        self.config.write_text(json.dumps(dict(project="sample", repos={"web": "repo"},
                                               reviewed_git=dict(targets={"web": self.target}))))

    def procedure(self, path):
        guide = path.read_text().split("## Deploy with `ff-only-v1`", 1)[1].split("\n## ", 1)[0]
        blocks = re.findall(r"```bash\n(.*?)```", guide, re.S)
        steps = [shlex.split(line) for block in blocks for line in block.strip().splitlines()]
        names = [s[1] if s[0] == "git" else s[7] for s in steps]
        self.assertEqual(names, ["prepare", "fetch", "preflight", "recheck", "checkout", "before-merge",
                                 "merge", "before-push", "push", "checkout", "verify"])
        names[-2] = "return"
        commands = dict(zip(names, steps))
        self.assertEqual(commands["merge"], ["git", "merge", "--ff-only", "<work_branch>"])
        self.assertEqual(commands["push"], ["git", "push", "--no-follow-tags", "--recurse-submodules=no",
                                             "<remote>", "<approved_tip>^{commit}:refs/heads/<release_branch>"])
        for name, branch in (("checkout", "<release_branch>"), ("return", "<work_branch>")):
            self.assertEqual(commands[name], ["git", "checkout", "--no-guess", "--no-overwrite-ignore", branch])
        return commands

    def step(self, path, phase, approved=None, reject=None):
        target, base, tip = self.approved if approved is None else approved
        values = dict(plugin_root=str(path.parents[3]), config=str(self.config), target="web", binding=self.binding,
                      remote="upstream", work_branch="topic", release_branch="production",
                      approved_target=target, approved_base=base, approved_tip=tip)
        argv = [re.sub(r"<(\w+)>", lambda m: values[m[1]], arg) for arg in self.procedure(path)[phase]]
        result = subprocess.run(argv, cwd=self.repo, env=self.env, text=True, capture_output=True, timeout=30)
        if reject:
            self.assertNotEqual(result.returncode, 0, (argv, result.stdout))
            self.assertIn(reject, result.stderr)
            self.assertFalse(self.updates.exists())
        else:
            self.assertEqual(result.returncode, 0, (argv, result.stderr))
            if argv[0] != "git":
                return json.loads(result.stdout)

    def check_step(self, phase, **kwargs):
        for path in PROVIDERS.values():
            self.step(path, phase, **kwargs)

    def ignore(self, *patterns):
        exclude = self.repo / ".git/info/exclude"
        exclude.parent.mkdir(exist_ok=True)
        exclude.write_text("".join(pattern + "\n" for pattern in patterns))

    def publish_work(self):
        # Publish new fixture commits on work, then observe only the attempted release.
        self.tip = self.git("rev-parse", "topic")
        self.approved = ["web", self.base, self.tip]
        self.git("push", "-q", "upstream", "topic")
        self.updates.unlink()

    def test_checkout_keeps_ignored_content(self):
        # Release tracks app. Work deleted it and ignores the path, so status hides a local copy.
        self.git("rm", "-q", "app")
        self.commit(".gitignore", "/app")
        self.publish_work()
        local = self.repo / "app"
        local.write_text("local text\n")
        for path in PROVIDERS.values():
            for phase in ("prepare", "fetch", "preflight", "recheck"):
                self.step(path, phase)
            self.step(path, "checkout", reject="would be overwritten by checkout")
            self.assertEqual(local.read_text(), "local text\n")
            self.assertEqual(self.git("symbolic-ref", "HEAD"), "refs/heads/topic")

    def test_fast_forward_keeps_ignored_content(self):
        # Work adds paths that this checkout ignores. Tracked files stay visible to status.
        for name in ("notes", "folder/file", "single"):
            (self.repo / name).parent.mkdir(exist_ok=True)
            self.commit(name, "tracked")
        self.publish_work()
        self.ignore("/notes", "/folder", "/single", "/cache")
        unrelated = self.repo / "cache"
        unrelated.write_text("unrelated\n")
        for phase in ("preflight", "recheck", "checkout", "before-merge"):
            self.check_step(phase)
        # After the switch, ignored content appears where the fast-forward would write:
        # the same path, a file in place of a folder, a folder in place of a file,
        # and a name that differs only by case on a case-insensitive checkout.
        for name, setting in (("notes", "false"), ("folder", "false"), ("single/inner", "false"), ("NOTES", "true")):
            self.git("config", "core.ignorecase", setting)
            local = self.repo / name
            local.parent.mkdir(exist_ok=True)
            local.write_text("local text\n")
            self.assertEqual(self.git("status", "--porcelain", "--untracked-files=all"), "")
            self.check_step("before-merge", reject="ignored local content")
            self.assertEqual(local.read_text(), "local text\n")
            local.unlink()
            if local.parent != self.repo:
                local.parent.rmdir()
        self.git("config", "core.ignorecase", "false")
        for phase in ("before-merge", "merge", "before-push", "push", "return", "verify"):
            self.check_step(phase)
        self.assertEqual(self.updates.read_text().splitlines(), [f"{self.base} {self.tip} refs/heads/production"])
        self.assertEqual(unrelated.read_text(), "unrelated\n")
        self.assertEqual((self.repo / "notes").read_text(), "tracked\n")

    def test_exact_promotion(self):
        # Unrelated ignored content neither blocks the release nor changes.
        self.ignore("/cache")
        (self.repo / "cache").write_text("unrelated\n")
        # Make an implicit push or a push following tags visible to the hook.
        self.git("tag", "-a", "unpublished", "-m", "tag")
        self.git("config", "push.followTags", "true")
        self.git("branch", "extra")
        # A bare hex push source can select a branch with the same name.
        self.git("branch", self.tip, self.first)
        self.git("config", "remote.upstream.push", "refs/heads/extra:refs/heads/extra")
        before = self.git("rev-list", "--all", "--count")
        for provider, path in PROVIDERS.items():
            with self.subTest(provider=provider):
                if self.updates.exists():
                    # Recreate the same starting state in this disposable fixture.
                    self.git("--git-dir", str(self.remote), "update-ref", "refs/heads/production", self.base)
                    self.git("update-ref", "refs/heads/production", self.base)
                    self.git("update-ref", "refs/remotes/upstream/production", self.base)
                    self.updates.unlink()
                for phase in self.procedure(path):
                    if phase == "push":
                        self.assertFalse(self.updates.exists())
                    out = self.step(path, phase)
                    if out is not None:
                        self.assertEqual(out["binding"], self.binding)
                        self.assertNotIn(str(self.remote), json.dumps(out))
                    if phase == "preflight":
                        self.assertEqual(out["subject"], self.approved)
                        self.assertEqual(out["outgoing"], [self.first, self.tip])
                self.assertEqual(self.git("symbolic-ref", "HEAD"), "refs/heads/topic")
                for prefix in ("refs/heads/", "refs/remotes/upstream/"):
                    for branch in ("topic", "production"):
                        self.assertEqual(self.git("rev-parse", prefix + branch), self.tip)
                self.assertEqual(self.git("rev-list", "--all", "--count"), before)
                self.assertEqual(self.updates.read_text().splitlines(), [
                    f"{self.base} {self.tip} refs/heads/production"])
                self.assertEqual(set(self.git("ls-remote", "--refs", "upstream").splitlines()),
                                 {self.tip + "\trefs/heads/" + b for b in ("topic", "production")})
                self.assertEqual((self.repo / "cache").read_text(), "unrelated\n")

    def move(self, branch, oid):
        ref = "refs/heads/" + branch
        self.git("update-ref", ref, oid)
        self.git("update-ref", "refs/remotes/upstream/" + branch, oid)
        self.git("--git-dir", str(self.remote), "update-ref", ref, oid)

    def test_strict_ancestry(self):
        self.check_step("preflight")
        self.move("production", self.tip)
        self.check_step("preflight", reject="nothing to ship")
        # A previous no-ff release merge is allowed for the default strategy.
        self.move("production", self.base)
        self.deploy()
        self.git("checkout", "-q", "topic")
        for branch in ("production", "topic"):
            if branch == "topic":
                self.work("three")
            # Publish the fixture objects, then observe only the attempted release.
            self.git("push", "-q", "upstream", branch)
            self.updates.unlink()
            self.check_step("preflight", reject="strict ancestor")

    def test_stale_approval(self):
        self.check_step("recheck")
        for approval in (["api", self.base, self.tip], ["web", self.first, self.tip],
                         ["web", self.base, self.first], ["web", self.base, self.tip[:10]]):
            self.check_step("recheck", approved=approval, reject="approval")
        self.move("production", self.first)
        self.check_step("preflight")
        self.check_step("recheck", reject="approval")
        self.assertEqual(self.git("symbolic-ref", "HEAD"), "refs/heads/topic")

    def test_incomplete_dirty_or_replaced(self):
        self.check_step("preflight")
        (self.repo / "extra").touch()
        self.check_step("preflight", reject="clean")
        (self.repo / "extra").unlink()
        self.git("replace", self.tip, self.first)
        self.check_step("recheck", reject="replacement")
        self.git("replace", "-d", self.tip)
        self.clone("--depth", "2")
        self.check_step("preflight", reject="shallow")
        self.git("fetch", "-q", "--unshallow", "upstream")
        self.check_step("preflight")

    def clone(self, *options):
        self.repo.rename(self.home / "full")
        subprocess.run(["git", "clone", "-q", *options, "--no-single-branch",
                        "-b", "topic", "-o", "upstream", self.remote.as_uri(), str(self.repo)],
                       env=self.env, check=True, capture_output=True)
        self.git("branch", "production", "upstream/production")

    def test_partial_clone_requires_complete_objects(self):
        self.git("--git-dir", str(self.remote), "config", "uploadpack.allowfilter", "true")
        self.clone("--filter=blob:none")
        missing = ("rev-list", "--objects", "--missing=print", "--all")
        before = self.git(*missing)
        self.assertEqual(sum(row.startswith("?") for row in before.splitlines()), 2)
        self.check_step("preflight", reject="missing objects")
        self.assertEqual(self.git(*missing), before)
        self.git("cat-file", "-p", "production:app")
        self.git("cat-file", "-p", "topic^:app")
        self.check_step("preflight")

    def test_drift_at_each_boundary(self):
        self.check_step("recheck")
        for ref, original in (("topic", self.tip), ("production", self.base)):
            tracking = "refs/remotes/upstream/" + ref
            self.git("update-ref", tracking, self.first)
            self.check_step("recheck", reject="tracking")
            self.git("update-ref", tracking, original)
        self.git("checkout", "-q", "production")
        self.check_step("before-merge")
        self.git("merge", "--ff-only", "topic")
        self.check_step("before-push")
        for branch, original in (("topic", self.tip), ("production", self.base)):
            ref = "refs/heads/" + branch
            self.git("--git-dir", str(self.remote), "update-ref", ref, self.first)
            self.check_step("before-push", reject="live")
            self.git("--git-dir", str(self.remote), "update-ref", ref, original)
        self.git("commit", "-qm", "same tree", "--allow-empty")
        self.assertEqual(self.git("rev-parse", "HEAD^{tree}"), self.git("rev-parse", "topic^{tree}"))
        self.check_step("before-push", reject="approval")

    def test_rebound_target(self):
        self.check_step("recheck")
        other = self.home / "other.git"
        self.git("clone", "-q", "--bare", str(self.remote), str(other))
        self.git("remote", "set-url", "upstream", str(other))
        self.check_step("recheck", reject="binding")
        self.git("remote", "set-url", "upstream", self.remote.as_uri())
        self.move("second", self.base)
        self.target["release_branch"] = "second"
        self.configure()
        self.check_step("recheck", reject="binding")

    def test_fetch_mapping(self):
        self.check_step("preflight")
        self.git("config", "remote.upstream.fetch", "refs/heads/production:refs/heads/extra")
        self.check_step("prepare", reject="fetch mapping")
        self.git("config", "remote.upstream.fetch", "+refs/heads/topic:refs/remotes/upstream/topic")
        self.check_step("prepare", reject="fetch mapping")
        self.git("config", "--add", "remote.upstream.fetch", "refs/heads/production:refs/remotes/upstream/production")
        self.check_step("prepare")

    def test_symbolic_tracking_ref(self):
        self.check_step("preflight")
        self.git("symbolic-ref", "refs/remotes/upstream/topic", "refs/heads/production")
        self.check_step("prepare", reject="symbolic ref")
        self.assertEqual(self.git("rev-parse", "production"), self.base)

    def test_no_implicit_authority_or_extra_destinations(self):
        self.check_step("preflight")
        self.git("config", "remote.upstream.mirror", "true")
        self.check_step("preflight", reject="mirror")
        self.git("config", "--unset", "remote.upstream.mirror")
        self.git("remote", "set-url", "--add", "--push", "upstream", str(self.home / "other"))
        self.check_step("preflight", reject="destination")
        self.git("config", "--unset", "remote.upstream.pushurl")
        self.target.pop("strategy")
        self.configure()
        self.check_step("preflight", reject="ff-only-v1")


if __name__ == "__main__":
    unittest.main()
