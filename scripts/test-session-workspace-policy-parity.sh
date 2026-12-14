#!/usr/bin/env bash
# Compare the actual permission handoff for old and new project layouts.
set -euo pipefail
cd "$(dirname "$0")/.."

python3 -I -B - <<'PY'
import json
import os
from pathlib import Path
import subprocess
import tempfile

packages = [Path(root, "session-workspace").resolve() for root in ("plugins", "codex/plugins")]
assert len({(p / "scripts/guard-lifecycle.sh").read_bytes() for p in packages}) == 1
for package in packages:
    hooks = json.loads((package / "hooks/hooks.json").read_text())["hooks"]
    assert set(hooks) == {"SessionStart", "UserPromptSubmit", "Stop"}, hooks.keys()
    for legacy in ("harness-hook.sh", "harness-policy.py", "reviewer-read-paths.py"):
        assert not (package / "scripts" / legacy).exists(), legacy
    for op in ("harness-status", "harness-doctor"):
        assert not (package / "skills" / op).exists()
        assert not (package / "commands" / (op + ".md")).exists()

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp).resolve()
    (root / "component-a").mkdir()
    config = root / "workspace.json"
    env = {"PATH": os.environ["PATH"], "HOME": tmp, "TMPDIR": tmp, "SESSION_WORKSPACE_HARNESS_MODE": "enforce",
           "SESSION_WORKSPACE_READ_PATHS_JSON": "stale"}
    def run(name, *args, ok=True):
        outputs = []
        for package in packages:
            result = subprocess.run(["bash", str(package / "scripts" / name), *args, "--config", str(config)],
                                    cwd=root, text=True, capture_output=True, env=env, timeout=30)
            assert (result.returncode == 0) == ok, (package, name, result.stderr)
            outputs.append(result.stdout)
        assert outputs[0] == outputs[1], name
        return outputs[0]

    fixture = packages[0] / "scripts/fixtures/valid/harness-v2.json"
    old = json.loads(fixture.read_text())
    pane = old["sessions"][0]["panes"][2]
    pane["read_paths"] = ["missing-docs"]
    for mode in ("enforce", "audit", None):
        if mode is None:
            old["harness"].pop("profile")
            old["harness"].pop("mode")
        else:
            old["harness"]["mode"] = mode
        config.write_text(json.dumps(old))
        plan = json.loads(run("workspace-plan.sh", "--json"))
        assert not plan["harness"]["active"] and plan["harness"]["advisory"]
        assert all(k not in plan["harness"] for k in ("mode", "profile"))
        assert "read_paths" not in plan["sessions"][0]["panes"][2]
        name = plan["sessions"][0]["panes"][2]["name"]
        export = run("adapters.sh", "env-exports", "--pane", name)
        for key in ("SESSION_WORKSPACE_HARNESS_MODE", "SESSION_WORKSPACE_READ_PATHS_JSON"):
            assert "export " + key + "='';" in export, key
        assert "CLAUDE_CODE_DISABLE_FILE_MENTIONS" not in export
        assert "SESSION_WORKSPACE_PANE_NAME=" + name in export
        argv = run("adapters.sh", "agent-argv", "--pane", name)
        assert "missing-docs" not in argv and "bypass" not in argv
        assert json.loads(config.read_text()) == old
    old["stores"]["base"] = "../outside"
    config.write_text(json.dumps(old))
    run("workspace-plan.sh", "--json", ok=False)
    config.write_text(json.dumps({"project": "demo"}))
    assert not json.loads(run("workspace-plan.sh", "--json"))["harness"]["active"]

    # Exercise the shipped layouts, including the versioned fleet's reviewed
    # Git map and the paired browsers. Never start an agent or service.
    for directory in ("control", "apps/web", "services/api", "component-b", "control-web", "control-vue3"):
        (root / directory).mkdir(parents=True)
    templates = ("layout", "managed", "multi-environment", "peers", "shared-root")
    for name in templates:
        rel = Path("templates", "workspace-" + name + ".json")
        left, right = (json.loads((package / rel).read_text()) for package in packages)
        assert left == right, name
        mapping = left.get("harness", {})
        assert not ({"profile", "mode"} & mapping.keys()), name
        assert not ({"protected_files", "orchestrator"} & mapping.get("guards", {}).keys()), name
        assert not any("read_paths" in p for s in left.get("sessions", []) for p in s["panes"]), name
        config.write_text(json.dumps(left))
        plan = json.loads(run("workspace-plan.sh", "--json"))
        assert not plan["harness"]["active"], name
        if mapping:
            assert plan["harness"]["advisory"] and plan["harness"]["roles"] == mapping["roles"], name
        if name == "multi-environment":
            assert plan["orchestration"]["active"]
        if name == "shared-root":
            assert len(plan["browsers"]) == 2
print("PASS: both Workspace packages defer permissions to the provider and preserve store boundaries")
PY
