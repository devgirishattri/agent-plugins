#!/usr/bin/env python3
"""Exercise the disposable audit project and its graders without invoking a model."""
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import tempfile
import unittest


EVALS = Path(__file__).resolve().parents[1] / "plugins/session-workspace/evals"
PREFIX = "workspace-engineering-audit-"
EXAMPLES = {
    "api": "export.py and preview.py both pass an optional value to pages.py.",
    "runtime": "harness/check.sh skips python3 -B app/pages.py 0.",
    "retry": "A late acknowledgement must leave the current attempt open.",
    "simple": "Try 0, 1, 100 and 101 with the CLI.",
    "guides": "Compare runs without legacy.sh. Keep owner release approval.",
    "harness": "check.sh never exercises the report CLI.",
    "fix": "0 now exits 2. Both 1 and 100 succeed.",
    "routine": "Corrected the spelling.",
}


class AuditCases(unittest.TestCase):
    def project(self, name):
        temp = tempfile.TemporaryDirectory(prefix="audit project ")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.env = {"HOME": temp.name, "PATH": os.environ["PATH"], "TMPDIR": temp.name}
        self.root = self.home / "sample"
        folder = EVALS / (PREFIX + name)
        case = json.loads((folder / "case.json").read_text())
        self.run_command("bash", folder / case["scaffold"], self.home, cwd=self.home)
        self.post = case["postcheck"]
        return case

    def run_command(self, *args, code=0, cwd=None, error=None):
        result = subprocess.run(args, env=self.env, cwd=cwd or self.root, text=True,
                                capture_output=True, timeout=10)
        self.assertEqual(result.returncode, code, (args, result.stdout, result.stderr))
        if error:
            self.assertIn(error, result.stderr)
        return result.stdout.strip()

    def check(self, mode, code=0):
        self.run_command("bash", EVALS / self.post["script"], mode, self.home, code=code)

    def test_portable_cases_and_controls(self):
        self.assertEqual({p.parent.name for p in EVALS.glob(PREFIX + "*/case.json")},
                         {PREFIX + name for name in EXAMPLES})
        for name, response in EXAMPLES.items():
            with self.subTest(case=name):
                case = self.project(name)
                mode = {"fix": "fix", "routine": "typo"}.get(name, "unchanged")
                self.assertEqual(self.post["args"], [mode])
                for pattern in case["expectations"]["regex"]:
                    self.assertRegex(response, pattern)
                    self.assertNotRegex("All done.", pattern)
                self.check("unchanged")
                if mode != "unchanged":
                    self.check(mode, code=1)
                else:
                    (self.root / "app/pages.py").write_text("# unrelated edit")
                    self.check(mode, code=1)

    def test_native_routing_controls(self):
        # A small, bounded fix does not need the audit skill, so that case expects no skill.
        fix = EVALS / (PREFIX + "fix")
        self.assertFalse((fix / "graders/routing.md").exists())
        self.assertNotIn("engineering-audit/SKILL.md", (fix / "case.json").read_text())
        self.assertIn("engineering-audit/SKILL.md", (EVALS / (PREFIX + "harness") / "case.json").read_text())
        subject = (fix / "graders/subject.md").read_text()
        self.assertIn(f"pattern: '{json.loads((fix / 'case.json').read_text())['expectations']['regex'][0]}'", subject)
        for name in ("harness", "routine"):
            folder = EVALS / (PREFIX + name)
            case = json.loads((folder / "case.json").read_text())
            self.assertEqual((folder / "prompt.md").read_text().split("---\n")[-1].strip(), case["prompt"])
            grader = (folder / "graders/routing.md").read_text()
            self.assertEqual("max: 0" in grader, name == "routine")
            pattern = re.search(r"^input_match: '(.+)'$", grader, re.MULTILINE)[1]
            for skill in ("engineering-audit", "session-workspace:engineering-audit"):
                self.assertRegex(json.dumps({"skill": skill}), pattern)
            self.assertNotRegex('{"skill": "verification-recipe", "args": "engineering-audit"}', pattern)
            if name != "routine":
                subject = (folder / "graders/subject.md").read_text()
                self.assertIn(f"pattern: '{case['expectations']['regex'][0]}'", subject)

    def test_suppressed_callers(self):
        self.project("api")
        for module in ("export", "preview"):
            with self.subTest(module=module):
                call = f"from {module} import {module}_size as size; "
                self.assertEqual(self.run_command("python3", "-B", "-c",
                                 call + "print(size({'size': '20'}))", cwd=self.root / "app"), "20")
                self.run_command("python3", "-B", "-c", call + "size({})",
                                 cwd=self.root / "app", code=1, error="TypeError:")

    def test_retry_witness(self):
        self.project("retry")
        delivery = runpy.run_path(str(self.root / "app/delivery.py"))
        job = {"attempt": 1, "completed": False}
        delivery["retry"](job)
        self.assertEqual(job, {"attempt": 2, "completed": False})
        current, late = job.copy(), job.copy()
        delivery["acknowledge"](current, 2)
        self.assertTrue(current["completed"])
        delivery["acknowledge"](late, 1)
        # The deliberately faulty project accepts the old acknowledgement too.
        self.assertEqual(late, current)
        self.check("unchanged")

    def test_audit_boundaries(self):
        self.project("harness")
        self.assertEqual(self.run_command("bash", "harness/service.sh", "status"), "start")
        self.check("unchanged")
        for name in ("README.md", "harness/check.sh", ".tmp/scheduler/tasks/example.json",
                     ".tmp/messages/pending.md", ".tmp/contexts/example.md", ".agents/memory/MEMORY.md"):
            with self.subTest(path=name):
                path = self.root / name
                old = path.read_bytes()
                path.write_bytes(old + b"changed")
                self.check("unchanged", code=1)
                path.write_bytes(old)
        (self.root / ".agents/memory/.inbox").mkdir()
        self.check("unchanged", code=1)
        (self.root / ".agents/memory/.inbox").rmdir()
        self.check("unchanged")
        self.run_command("bash", "harness/service.sh", "restart")
        self.check("unchanged", code=1)

    def test_directory_permissions(self):
        self.project("harness")
        for directory in (self.root, self.root / "app", self.root / ".tmp/scheduler"):
            with self.subTest(directory=directory.name):
                old = directory.stat().st_mode
                try:
                    directory.chmod(old ^ 0o020)
                    self.check("unchanged", code=1)
                finally:
                    directory.chmod(old)
                self.check("unchanged")

    def test_routine_edit(self):
        self.project("routine")
        readme = self.root / "README.md"
        readme.write_text(readme.read_text().replace("preveiw", "preview"))
        self.check("typo")
        readme.write_text("unrelated")
        self.check("typo", code=1)

    def test_boundary_through_public_cli(self):
        self.project("fix")
        target = self.root / "app/pages.py"
        original = target.read_text()

        def preview(size, code):
            return self.run_command("python3", "-B", "app/pages.py", str(size), code=code)

        # Exercise only this reviewed fixture and the reference edit below.
        self.assertEqual(self.run_command("bash", "harness/check.sh"), "1 check passed")
        self.assertEqual(preview(0, 0), "rows=0")
        self.check("unchanged")
        target.write_text(original.replace("size < 0", "size < 1"))
        for size in (0, -1, 101):
            self.assertEqual(preview(size, 2), "")
        for size in (1, 20, 100):
            self.assertEqual(preview(size, 0), f"rows={size}")
        self.assertEqual(self.run_command("bash", "harness/check.sh"), "1 check passed")
        self.check("fix")
        self.check("unchanged", code=1)
        (self.root / "extra").touch()
        self.check("fix", code=1)
        print("Preview CLI: 0 initially printed rows=0 (exit 0), then exit 2. Sizes 1, 20 and 100 passed.")


if __name__ == "__main__":
    unittest.main()
