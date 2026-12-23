#!/usr/bin/env python3
"""Run the documented release-ahead check against real Git histories."""
import os
from pathlib import Path
import re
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
    "3. work-to-release is empty, or passes [the release-ahead check](#release-ahead-of-work);",
    "When work-to-release is empty, gate 3 passes and needs no further check.",
    "Gate 3 then passes only when all three results hold:",
    "The first command succeeds and prints nothing.",
    "The second command succeeds and prints exactly one ID.",
    "The third command succeeds and prints the same ID twice.",
    "A command that fails is missing evidence, not a pass.",
    "If the two IDs differ, stop and report without pushing release.",
    "so fetch the full history first.",
    "or a release branch that fails gate 3 of [the deployment preflight](#deploy-with-merge-no-ff-v1)",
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


class ReleaseGate(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="release gate ")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.repo = self.home / "repo"
        self.repo.mkdir()
        self.env = {"HOME": temp.name, "PATH": os.environ["PATH"], "LC_ALL": "C",
                    "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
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
        full = self.repo
        self.repo = self.home / "shallow"
        subprocess.run(("git", "clone", "-q", "--depth", "2", "--no-single-branch", full.as_uri(),
                        str(self.repo)), env=self.env, check=True, capture_output=True)
        self.git("branch", "-f", "production", "origin/production")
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
        self.assertEqual(*(path.read_text().split("## Deploy with")[1].split("\n## ")[0]
                           for path in PROVIDERS.values()))


if __name__ == "__main__":
    unittest.main()
