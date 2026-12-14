#!/usr/bin/env python3
"""Offline checks for portable case definitions and the validator CLI."""
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest

VALIDATOR = Path(__file__).with_name("plugin-evals.py")
validate = runpy.run_path(str(VALIDATOR))["validate"]


class PortableCases(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.evals = self.root / "plugins/example/evals"
        self.file = self.evals / "save/case.json"
        self.file.parent.mkdir(parents=True)
        self.cli = self.root / "scripts" / VALIDATOR.name
        self.cli.parent.mkdir()
        self.cli.write_bytes(VALIDATOR.read_bytes())
        self.scaffold = self.file.with_name("setup.sh")
        self.check = self.evals / "check.sh"
        for script in (self.scaffold, self.check):
            script.write_text("touch unexpected\n")
        self.post = {"script": "check.sh", "args": ["unchanged"]}
        self.call = {"script": "save.sh", "exit_code": 0, "args_prefix": ["save"]}
        self.case = dict(id="save", kind="contract", prompt="Save", scaffold="setup.sh",
                         manifest=".tmp/proposal.md", postcheck=self.post,
                         followups=[dict(reply="approve_manifest", postcheck=self.post)],
                         expectations={"executions": [self.call], "regex": ["saved"],
                                       "json_contains": {"result.json": {"saved": True}}})
        self.write_case()
        self.assertEqual(validate(self.file), self.case)

    def write_case(self, **changes):
        self.file.write_text(json.dumps({**self.case, **changes}))

    def test_followups_and_fixtures(self):
        self.file.with_name("link.sh").symlink_to(self.scaffold)
        invalid = [dict(id="other"), dict(kind="other"), dict(prompt=""), dict(scaffold="missing.sh"),
                   dict(scaffold="link.sh"), dict(unset_env=["UNRELATED"]), dict(manifest="../outside.md"),
                   dict(followups="x"), dict(followups=[{"reply": "invent_approval"}]),
                   dict(followups=[{"prompt": "x", "reply": "approve_manifest"}]),
                   dict(followups=[{"prompt": "x", "postcheck": {}}]),
                   dict(postcheck=dict(script="../outside.sh", args=[])),
                   dict(postcheck=dict(script="check.sh", args="unchanged"))]
        for change in invalid:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.write_case(**change)
                validate(self.file)

    def test_expectations(self):
        invalid = [dict(regex=["["]), dict(execution=[]), dict(files={"../outside": True}),
                   dict(json_contains={"/outside": {"ok": True}}), dict(forbidden_scripts=["*.sh"])]
        for override in [dict(script="../save.sh"), dict(reported_error=True), dict(exit_code=False),
                         dict(min_count=2, max_count=1), dict(args=[]), dict(args_prefix=[1])]:
            invalid.append({"executions": [{**self.call, **override}]})
        for expectation in invalid:
            with self.subTest(expectation=expectation), self.assertRaises(ValueError):
                self.write_case(expectations=expectation)
                validate(self.file)

    def test_offline_cli(self):
        def run(*args):
            return subprocess.run([sys.executable, "-B", str(self.cli), *args], cwd=self.root,
                                  text=True, capture_output=True, timeout=10)
        for provider in ("claude", "codex"):
            ok = run("--provider", provider, "--plugin", "example", "--case", "save")
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertIn("1 portable", ok.stdout)
        self.assertEqual(run("--case", "unknown").returncode, 2)
        for args in [("--run",), ("--max-cost-usd", "1"), ("--timeout", "3"),
                     ("--max-cases", "1"), ("--output", "report.json")]:
            with self.subTest(args=args):
                result = run(*args)
                self.assertEqual(result.returncode, 2)
                self.assertIn("unrecognized arguments", result.stderr)
        self.assertFalse(list(self.root.rglob("unexpected")))
        self.assertFalse((self.root / "report.json").exists())


if __name__ == "__main__":
    unittest.main()
