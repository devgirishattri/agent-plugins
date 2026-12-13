#!/usr/bin/env python3
"""Native installation contract in a disposable CODEX_HOME; no login or model calls."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


# Trial changes discovery only. Every package and public skill stays installed.
TRIAL_EXPLICIT = {"session-workspace:design-sketch"}
ALWAYS_EXPLICIT = {"knowledge:consolidate", "knowledge:docs-create", "knowledge:init",
                   "knowledge:knowledge",
                   "session-scheduler:task-contract", "session-workspace:session-workspace",
                   "session-workspace:workspace-install", "session-workspace:workspace-browser-config"}
REQUIRED_AUTOMATIC = {
    "knowledge:recall", "knowledge:remember", "knowledge:find", "knowledge:context-load",
    "session-manager:session-list", "session-manager:session-delete",
    "session-walkthrough:session-walkthrough",
    "session-workspace:workspace-orchestrator", "session-workspace:workspace-start",
    "session-workspace:workspace-stop", "session-workspace:verification-recipe",
}


def check_skills(plugin):
    files = list(plugin.glob("skills/*/SKILL.md"))
    generated = list(plugin.glob(".codex-plugin/migrated-command-skills/*/SKILL.md"))
    assert not generated, f"duplicate generated command skills: {generated}"
    for skill in files + list(plugin.glob("skills/*/references/**/*.md")):
        text = skill.read_text()
        for helper in re.findall(r"(?:<PLUGIN_ROOT>|\$\{?PLUGIN_ROOT\}?)/scripts/([\w.-]+(?:/[\w.-]+)*)", text):
            assert (plugin / "scripts" / helper).is_file(), (skill, helper)
        for ref in re.findall(r"\]\(([^)]+\.md)\)", text):
            if not ref.startswith(("https://", "http://")) and "<" not in ref:
                assert (skill.parent / ref).is_file(), (skill, ref)
    return {p.parent.name for p in files}


def check_initial_catalog(cli, plugin_root, expected_explicit, omit=None):
    options = [] if omit is None else ["-c", f"features.omit_skill_descriptions={str(omit).lower()}"]
    items = cli(*options, "debug", "prompt-input", "What is the sum of four and eight?")
    text = "\n".join(
        part["text"]
        for item in items
        for part in item.get("content", [])
        if isinstance(part, dict) and isinstance(part.get("text"), str)
    )
    listed = dict(re.findall(r"^- ([\w-]+:[\w-]+): (.*)$", text, flags=re.MULTILINE))
    automatic, explicit = set(), set()
    for skill in sorted(plugin_root.glob("*/skills/*/SKILL.md")):
        qualified = f"{skill.parents[2].name}:{skill.parent.name}"
        policy = skill.parent / "agents/openai.yaml"
        explicit_only = policy.is_file() and re.search(
            r"^[ \t]*allow_implicit_invocation:[ \t]*false[ \t]*(?:#.*)?$", policy.read_text(), flags=re.MULTILINE
        ) is not None
        assert (qualified in listed) == (not explicit_only), f"unexpected initial visibility for {qualified}"
        _, _, body = re.split(r"^---[ \t]*$", skill.read_text(), maxsplit=2, flags=re.MULTILINE)
        body = body.strip()
        assert body and body not in text, f"skill body loaded on an unrelated prompt: {qualified}"
        if not explicit_only and omit is not None:
            row = listed[qualified].strip()
            assert "(file: " in row, f"missing skill path for {qualified}"
            described = bool(row.partition("(file: ")[0].strip())
            assert described != omit, f"unexpected description mode for {qualified}: {omit}"
        (explicit if explicit_only else automatic).add(qualified)
    assert REQUIRED_AUTOMATIC <= automatic, f"missing automatic skills: {REQUIRED_AUTOMATIC - automatic}"
    assert explicit == expected_explicit, f"unexpected explicit-only set: {explicit ^ expected_explicit}"
    print(f"PASS initial prompt (omit={omit}): {len(automatic)} automatic skills, {len(explicit)} explicit-only, bodies loaded on demand")


parser = argparse.ArgumentParser()
parser.add_argument("--catalog-modes", action="store_true", help="exercise both description modes on current Codex")
parser.add_argument("--lean", action="store_true", help="keep every plugin and make design-sketch explicit-only in a disposable profile")
options = parser.parse_args()
expected_explicit = ALWAYS_EXPLICIT | TRIAL_EXPLICIT if options.lean else ALWAYS_EXPLICIT

with tempfile.TemporaryDirectory(prefix="codex-install-contract-") as temp:
    base = Path(temp)
    market = base / "market"
    home = base / "home"
    home.mkdir()
    account = base / "account"
    account.mkdir()
    shutil.copytree(ROOT / ".agents/plugins", market / ".agents/plugins")
    shutil.copytree(ROOT / "codex", market / "codex",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    if options.lean:
        # Pilot only. Never edit the checkout or a user-installed skill.
        for qualified in sorted(TRIAL_EXPLICIT):
            package, name = qualified.split(":")
            path = market / "codex/plugins" / package / "skills" / name / "agents/openai.yaml"
            policy = path.read_text()
            assert "allow_implicit_invocation: true" in policy
            path.write_text(policy.replace("allow_implicit_invocation: true", "allow_implicit_invocation: false"))
    env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": str(account), "CODEX_HOME": str(home),
           "TMPDIR": str(base), "TERM": "dumb"}
    def cli(*args):
        result = subprocess.run(["codex", *args], cwd=account, env=env, text=True,
                                capture_output=True, timeout=60)
        if result.returncode:
            raise RuntimeError(result.stderr)
        return json.loads(result.stdout)
    cli("plugin", "marketplace", "add", str(market), "--json")
    for source in sorted((ROOT / "codex/plugins").iterdir()):
        if not source.is_dir():
            continue
        installed = cli("plugin", "add", source.name + "@girishattri-plugins", "--json")
        location = Path(installed["installedPath"])
        actual = check_skills(location)
        if source.name == "knowledge":
            retired = {"context-diff", "context-search", "context-share", "context-verify", "promote", "catch-up", "explain"}
            assert actual.isdisjoint(retired), actual & retired
            for file in ("scripts/diff-context.sh", "scripts/context-verify.py", "scripts/doctor.sh",
                         "skills/consolidate/references/transfer.md", "skills/knowledge/references/briefing.md"):
                assert (location / file).is_file(), file
            for file in ("share-context.sh", "search-contexts.sh", "verify-context.sh"):
                assert not (location / "scripts" / file).exists(), file
        if source.name == "session-workspace":
            assert len(actual) == 18 and actual.isdisjoint({"behavioral-eval", "benchmark-check"}), actual
            for guide in ("benchmark-check", "behavioral-eval"):
                assert (location / f"skills/verification-recipe/references/{guide}.md").is_file()
            assert (location / "templates/workspace-layout.json").is_file()
            assert (location / "scripts/workspace-layout.py").is_file()
        if source.name == "session-chat":
            assert actual == {"send", "dispatch", "reply", "check-replies", "panes", "whoami",
                              "pane-health", "messages-list", "message-search", "messages-clean"}, actual
            assert not (location / "scripts/broadcast-message.sh").exists()
        if source.name == "session-manager":
            assert actual == {"session-list", "session-delete"}, actual
            assert (location / "scripts/search-sessions.sh").is_file(), "missing deletion lookup"
        if source.name == "session-scheduler":
            assert actual == {"task-new", "task-assign", "task-status", "task-review", "task-done",
                              "task-block", "tasks-clean", "task-contract"}, actual
            for script in ("task-board.sh", "scheduler-doctor.sh"):
                assert (location / "scripts" / script).is_file(), script
            assert (location / "scripts/cleanup/selection.py").is_file(), "missing cleanup selection helper"
            assert (location / "scripts/review/evidence.py").is_file(), "missing scheduler evidence view"
        expected = {p.parent.name for p in source.glob("skills/*/SKILL.md")}
        assert expected == actual, (source.name, expected - actual, actual - expected)
        print(f"PASS {source.name}: {len(actual)} public skills, no generated duplicates, helpers resolve")
    for omit in ([None, True, False] if options.catalog_modes else [None]):
        check_initial_catalog(cli, market / "codex/plugins", expected_explicit, omit)
