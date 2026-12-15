#!/usr/bin/env python3
"""Explore interrupted memory writes, then replay every transition.

One store, one writer, one interrupted apply, index or retire. The process can
stop after any numbered step, and again at any named point inside recovery.
Between those stops the user can unlock, recover, purge or dismiss. Every
transition that the model finds runs against both providers' real writer
through its public commands. Two concurrent writers, files that somebody edits
after the stop, failed removals and a damaged journal are outside this model.
The memory kernel suite covers those. Run from the marketplace source checkout.
"""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
PROVIDERS = ("plugins", "codex/plugins")
STEPS = range(2, 11)
FORWARD = ("forward:pre-candidate", "forward:pre-cleanup")
ROLLBACK = ("rollback:pre-target", "rollback:pre-index", "rollback:pre-verify", "rollback:pre-cleanup")


@dataclass(frozen=True)
class Operation:
    name: str
    command: str
    target: bool = True         # The write changes a memory file.
    index_changes: bool = True  # The new index differs from the old one.
    candidate: bool = False     # The write consumes an inbox item.


OPERATIONS = (
    Operation("create", "apply", candidate=True),
    Operation("update", "apply"),
    Operation("update-same-index", "apply", index_changes=False),
    Operation("retire", "retire"),
    Operation("index", "index", target=False),
)


@dataclass(frozen=True)
class State:
    target: bool = False     # True: the new memory file is in place.
    index: bool = False      # True: the new index is in place.
    candidate: bool = True   # True: the inbox item still exists.
    journal: bool = False
    staged: bool = False     # A dead staged directory is left behind.
    locked: bool = False


@dataclass(frozen=True)
class Event:
    action: str
    detail: str = ""


def initial(op):
    return State(target=not op.target, index=not op.index_changes, candidate=op.candidate)


def interrupted(op, step):
    start = initial(op)
    return State(
        target=start.target or step >= 6,
        index=start.index or step >= 7,
        candidate=start.candidate and step < 9,
        journal=5 <= step < 10,
        staged=3 <= step < 10,
        locked=True)


def recover(state, omit):
    """Yield each way one recovery can stop, and the way it finishes."""
    if not state.journal:
        yield Event("recover", "no-op"), replace(state, staged=False)
        return
    if state.target and (state.index or omit == "index-check"):
        done = replace(state, candidate=False)
        for point, at in zip(FORWARD, (state, done)):
            yield Event("recover-crash", point), replace(at, locked=True)
        yield Event("recover", "completed"), replace(done, journal=False, staged=False)
        return
    op_start = replace(state, target=False)
    restored = replace(op_start, index=False)
    for point, at in zip(ROLLBACK, (state, op_start, restored, restored)):
        yield Event("recover-crash", point), replace(at, locked=True)
    yield Event("recover", "undone"), replace(restored, journal=False, staged=False)


def normalize(op, state):
    """A leg that the operation does not change always has its new content."""
    start = initial(op)
    return replace(state, target=state.target or start.target, index=state.index or start.index)


def successors(op, state, omit):
    if state == initial(op):
        for step in STEPS:
            yield Event("write-crash", str(step)), interrupted(op, step)
        return
    if state.locked:
        yield Event("recover-locked"), state
        yield Event("unlock"), replace(state, locked=False)
        return
    if not (state.journal or state.staged):
        return
    for event, following in recover(state, omit):
        yield event, normalize(op, following)
    if state.journal and state.candidate:
        yield Event("dismiss-refused"), state
        if omit == "purge-guard":
            yield Event("purge"), replace(state, candidate=False)
        else:
            yield Event("purge-refused"), state


def violation(op, state):
    if state.journal or state.staged or state.locked:
        return ""  # Not finished yet.
    start, after = initial(op), interrupted(op, 10)
    if (state.target, state.index) == (after.target, after.index) and not state.candidate:
        return ""
    if (state.target, state.index) == (start.target, start.index):
        return "" if state.candidate == start.candidate else "the memory and its inbox item are both gone"
    return "the memory file and the index do not match"


def explore(op, omit=None):
    """Breadth first, so the first counterexample is a shortest one."""
    start = initial(op)
    paths, edges, pending = {start: ()}, [], deque([start])
    while pending:
        state = pending.popleft()
        for event, following in successors(op, state, omit):
            edges.append((state, event, following))
            path = (*paths[state], (event, following))
            problem = violation(op, following)
            if problem:
                return paths, edges, (problem, [e for e, _ in path])
            if following not in paths:
                paths[following] = path
                pending.append(following)
    return paths, edges, None


def traces(op):
    """Cover each transition, and continue until the write is settled."""
    paths, edges, problem = explore(op)
    assert not problem, problem
    found = {}  # Two transitions can share one trace. Run it once.
    for state, event, following in edges:
        trace = [*paths[state], (event, following)]
        while trace[-1][1].journal or trace[-1][1].staged or trace[-1][1].locked:
            current = trace[-1][1]
            wanted = "unlock" if current.locked else "recover"
            trace.append(next((e, s) for e, s in successors(op, current, None) if e.action == wanted))
        found[tuple(trace)] = None
    covered = {step for trace in found for step in trace}
    assert all((event, following) in covered for _, event, following in edges)
    return list(found)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "absent"


class Fixture:
    """A store that is ready for one operation, copied for each trace."""

    ENV = {k: v for k, v in os.environ.items()
           if not k.startswith(("KNOWLEDGE_", "SESSION_", "TMUX"))} | {
        "KNOWLEDGE_PANE_NAME": "test-executor", "KNOWLEDGE_TEST_LOCK_RETRY_MAX": "2",
        "KNOWLEDGE_TEST_LOCK_RETRY_DELAY": "0.01"}

    def __init__(self, provider, op, root):
        self.op, self.root = op, root
        self.scripts = ROOT / provider / "knowledge/scripts"
        self.inputs = root / "inputs"
        self.inputs.mkdir(parents=True)
        repo = root / "template"
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        (repo / ".gitignore").write_text(".agents/memory/\n")
        store = repo / ".agents/memory"
        self.run(store, "bootstrap", expect=0)
        name = "project_new_item" if op.name == "create" else "project_old_item"
        self.target = f"{name}.md"
        if op.target and op.name != "create":
            self.install(store / self.target, self.memory("first text"))
            self.install(store / "MEMORY.md", f"- [Item]({self.target}) -- old row\n")
        rows = {"create": f"- [Item]({self.target}) -- new row\n", "update": f"- [Item]({self.target}) -- new row\n",
                "update-same-index": (store / "MEMORY.md").read_text(), "retire": "", "index": "- [Note](note.md) -- row\n"}
        (self.inputs / "index.md").write_text(rows[op.name])
        (self.inputs / "target.md").write_text(self.memory("second text"))
        self.key = ""
        if op.candidate:
            staged = self.inputs / "candidate.md"
            staged.write_text("---\nsource: synthetic\nsensitivity: normal\nproposed:\n  schema_version: \"1\"\n"
                              "  name: Item\n  description: synthetic item\n  metadata:\n    type: project\n---\n"
                              "**Why:** synthetic.\n\n**How to apply:** n/a.\n")
            out = subprocess.run(["bash", str(self.scripts / "memory-remember.sh"), "--store", str(store),
                                  "--staged", str(staged)], env=self.ENV, text=True, capture_output=True, check=True)
            self.key = next(x.split(": ")[1] for x in out.stdout.splitlines() if x.startswith("capture_id: "))
        self.before = digest(store / self.target), digest(store / "MEMORY.md")
        after = "absent" if op.name == "retire" else digest(self.inputs / "target.md")
        self.after = after, digest(self.inputs / "index.md")
        self.candidate_sha = digest(store / ".inbox" / f"{self.key}.md")

    @staticmethod
    def memory(text):
        return ("---\nschema_version: 1\nname: Item\ndescription: synthetic item\nmetadata:\n  type: project\n"
                f"created: 2026-01-01\nupdated: 2026-01-01\n---\n**Why:** {text}.\n\n**How to apply:** n/a.\n")

    @staticmethod
    def install(path, text):
        path.write_text(text)
        path.chmod(0o600)

    def run(self, store, command, *args, expect, env=()):
        done = subprocess.run(["bash", str(self.scripts / "memory-write.sh"), command, "--store", str(store),
                               *map(str, args)], env=self.ENV | dict(env), text=True, capture_output=True)
        if done.returncode != expect:
            raise AssertionError(f"{command} returned {done.returncode}, expected {expect}: {done.stdout}{done.stderr}")
        return done.stdout + done.stderr

    def write(self, store, step):
        args = ["--staged-index", self.inputs / "index.md", "--expect-index", self.before[1]]
        if self.op.command == "apply":
            args += ["--target", self.target, "--staged-target", self.inputs / "target.md",
                     "--expect-target", self.before[0]]
        if self.op.command == "retire":
            args += ["--slug", self.target[:-3], "--expect-target", self.before[0], "--confirm", store]
        if self.key:
            args += ["--candidate", self.key, "--expect-candidate", self.candidate_sha]
        self.run(store, self.op.command, *args, expect=137, env={"KNOWLEDGE_TEST_DIE_AT_STEP": step})

    def perform(self, store, event):
        action, detail = event.action, event.detail
        if action == "write-crash":
            self.write(store, detail)
        elif action == "unlock":
            self.run(store, "unlock", "--confirm", store, expect=0)
        elif action == "recover-locked":
            assert "store locked:" in self.run(store, "recover", expect=5)
        elif action == "recover-crash":
            self.run(store, "recover", expect=137, env={"KNOWLEDGE_TEST_DIE_AT_RECOVERY_POINT": detail})
        elif action == "recover":
            out = self.run(store, "recover", expect=0)
            assert f"status: {detail}" in out, out
            if detail != "no-op":
                name = self.target if self.op.target else "MEMORY.md"
                assert f"operation: {self.op.command}\ntarget: {name}\n" in out, out
                state = {"completed": "consumed", "undone": "pending"}[detail]
                assert (f"candidate: {self.key} {state}" in out) == bool(self.key), out
            assert "status: no-op" in self.run(store, "recover", expect=0)
        elif action == "purge-refused":
            plan = store.parent / "plan.txt"
            plan.write_text(self.run(store, "purge", "--ids", self.key, expect=0))
            assert self.key in plan.read_text()
            out = self.run(store, "purge", "--ids", self.key, "--manifest", plan, "--confirm", store, expect=4)
            assert "pending memory journal" in out and " recover --store " in out, out
        elif action == "dismiss-refused":
            out = self.run(store, "dismiss", "--candidate", self.key, "--expect-candidate", self.candidate_sha, expect=4)
            assert "pending memory journal" in out, out
        else:
            raise AssertionError(f"unsupported event: {event}")

    def observe(self, store):
        target, index = digest(store / self.target), digest(store / "MEMORY.md")
        candidate = digest(store / ".inbox" / f"{self.key}.md")
        assert target in (self.before[0], self.after[0]) and index in (self.before[1], self.after[1])
        assert candidate in (self.candidate_sha, "absent"), "the inbox item changed"
        return State(
            target=not self.op.target or target == self.after[0],
            index=index == self.after[1],
            candidate=candidate != "absent",
            journal=(store / ".journal").exists(),
            staged=any(store.glob(".staged.*")),
            locked=(store / ".lock").exists())

    def replay(self, number, trace):
        repo = self.root / f"trace-{number}"
        shutil.copytree(self.root / "template", repo)
        store = repo / ".agents/memory"
        seen = []
        for event, expected in trace:
            seen.append(f"{event.action}({event.detail})" if event.detail else event.action)
            self.perform(store, event)
            observed = self.observe(store)
            assert observed == expected, f"{' -> '.join(seen)}: expected {expected}, observed {observed}"
        leftovers = [p.name for p in store.iterdir() if p.name.startswith((".lock", ".journal", ".staged"))]
        assert not leftovers, f"{' -> '.join(seen)}: left {leftovers}"
        return len(trace)


class ModelCheck(unittest.TestCase):
    def test_every_write_settles_before_or_after(self):
        for op in OPERATIONS:
            with self.subTest(op=op.name):
                paths, edges, problem = explore(op)
                self.assertIsNone(problem)
                settled = {(s.target, s.index, s.candidate) for s in paths if not (s.journal or s.staged or s.locked)}
                start, after = initial(op), interrupted(op, 10)
                self.assertEqual(settled, {(start.target, start.index, start.candidate), (after.target, after.index, False)})
                points = {e.detail for _, e, _ in edges if e.action == "recover-crash"}
                self.assertEqual(points, {*FORWARD, *ROLLBACK})
                print(f"{op.name}: {len(paths)} states, {len(edges)} transitions, {len(traces(op))} traces")

    def test_removed_guards_are_detected(self):
        for omit, expected in (("purge-guard", "both gone"), ("index-check", "do not match")):
            with self.subTest(omit=omit):
                _, _, problem = explore(OPERATIONS[0], omit)
                self.assertIsNotNone(problem, f"removing {omit} should break the property")
                self.assertIn(expected, problem[0])
                print(f"Without {omit}: " + " -> ".join(f"{e.action}({e.detail})" if e.detail else e.action
                                                       for e in problem[1]))


class Replay(unittest.TestCase):
    def test_both_writers_follow_the_model(self):
        with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(8) as pool:
            jobs = []
            for provider in PROVIDERS:
                for op in OPERATIONS:
                    fixture = Fixture(provider, op, Path(tmp).resolve() / provider.replace("/", "-") / op.name)
                    for number, trace in enumerate(traces(op)):
                        jobs.append((provider, op.name, pool.submit(fixture.replay, number, trace)))
            events = 0
            for provider, name, job in jobs:
                with self.subTest(provider=provider, op=name):
                    events += job.result()
            self.assertGreater(events, len(jobs))
            print(f"Replayed {len(jobs)} traces and {events} events on {len(PROVIDERS)} writers")


if __name__ == "__main__":
    unittest.main()
