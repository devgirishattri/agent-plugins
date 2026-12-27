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

    # A compact plan and a versioned peer project can both say schema 6.
    # The general harness role map also reports advisory on versioned plans.
    (root / "component-b").mkdir()
    fixed = json.loads(fixture.with_name("orchestration-v4.json").read_text())
    peers = json.loads(fixture.with_name("peers-v6.json").read_text())
    peers["orchestration"] = fixed["orchestration"]
    compact = {"project": "sample", "repos": {"web": "component-a"},
               "reviewed_git": {"targets": {"web": {"remote": "origin",
                   "work_branch": "main", "release_branch": "production"}}}}
    for layout in (fixed, peers, compact):
        config.write_text(json.dumps(layout))
        plan = json.loads(run("workspace-plan.sh", "--json"))
        assert plan["orchestration"]["active"]
        assert bool(plan.get("peers", {}).get("advisory")) == (layout is compact)
        assert bool(plan["orchestration"].get("advisory")) == (layout is compact)
        if layout is not compact:
            assert plan["harness"]["advisory"]
        if layout is not fixed:
            assert plan["schema_version"] == 6
        assert json.loads(config.read_text()) == layout

    # Deployment belongs to the individual target. Only compact layouts can
    # omit the strategy. Keep the existing alignment permission merge-only.
    for layout in (compact, fixed, peers):
        target = (layout["reviewed_git"]["targets"]["web"] if layout is compact
                  else layout["orchestration"]["targets"][0]["deploy"])
        original = target.copy()
        for update, valid in (({"strategy": "ff-only-v1", "align_work_after_release": False}, True),
                              ({"strategy": "merge-no-ff-v1", "align_work_after_release": True}, True),
                              ({"strategy": "ff-only-v1", "align_work_after_release": True}, False),
                              ({"strategy": "ff-only-v1", "command": "echo"}, False),
                              ({"strategy": "other"}, False), ({"strategy": None}, False),
                              ({}, layout is compact)):
            target.clear()
            target.update({k: v for k, v in original.items() if k not in ("strategy", "align_work_after_release")})
            target.update(update)
            config.write_text(json.dumps(layout))
            result = run("workspace-plan.sh", "--json", ok=valid)
            if valid:
                expected = dict(strategy="merge-no-ff-v1", align_work_after_release=False)
                expected.update(update)
                plan = json.loads(result)["orchestration"]
                assert plan["targets"][0]["deploy"] == expected
                assert bool(plan.get("advisory")) == (layout is compact)
                assert "deploy=" + expected["strategy"] in run("workspace-plan.sh")
        target.clear()
        target.update(original)

    # Model a compact session with both worker roles, without starting tmux.
    registry = root / ".local/state/session-workspace/demo/instances.json"
    registry.parent.mkdir(parents=True)
    registry.write_text(json.dumps({"version": 1, "workers": [
        {"role": role, "checkout": "main", "owner": "demo-orchestrator-1", "label": "", "visible": False}
        for role in ("executor", "reviewer")
    ]}))
    pins = {"messages": "SESSION_CHAT_TARGET_MESSAGES_DIR", "scheduler": "SESSION_SCHEDULER_HOME",
            "contexts": "SESSION_CONTEXT_HOME"}

    def check_stores(layout, messages, scheduler, contexts):
        config.write_text(json.dumps({"project": "demo", **layout}))
        plan = json.loads(run("workspace-plan.sh", "--json"))
        assert plan["peers"]["advisory"] and not plan["harness"]["active"]
        assert plan["peers"]["scheduler_store"] == str(root / scheduler)
        paths = dict(messages=messages, scheduler=scheduler, contexts=contexts, memory=".agents/memory")
        grants = {key: str(root / path) for key, path in paths.items()}
        panes = plan["sessions"][0]["panes"]
        assert {p["role"] for p in panes} == {"orchestrator", "executor", "reviewer"}
        for pane in panes:
            assert {g["store"]: g["path"] for g in pane["grants"]} == grants
            pairs = iter(run("adapters.sh", "session-env", "--pane", pane["name"]).split("\0")[:-1])
            assert dict(zip(pairs, pairs)) == {name: grants[key] for key, name in pins.items()}

    check_stores({}, ".tmp/messages", ".tmp/scheduler", ".tmp/contexts")
    check_stores({"stores": {"base": ".state", "overrides": {"messages": ".private/chat"}}},
                 ".private/chat", ".state/scheduler", ".state/contexts")
    check_stores({"stores": {"overrides": {"scheduler": "work queue", "contexts": "snapshots"}}},
                 ".tmp/messages", "work queue", "snapshots")
    check_stores({"stores": {"base": str(root / ".local/state-data")}},
                 ".local/state-data/messages", ".local/state-data/scheduler", ".local/state-data/contexts")
    assert not (root / ".state").exists()

    (root / "local/messages").mkdir(parents=True)
    check_stores({"stores": {"base": "local"}}, "local/messages", "local/scheduler", "local/contexts")
    (root / "alias").symlink_to(root / "local/messages", target_is_directory=True)
    (root / "linked").mkdir()
    (root / "linked/messages").symlink_to(root.parent, target_is_directory=True)
    for bad in (None, [], {"pin": []}, {"base": ""}, {"base": "../outside"}, {"base": "linked"},
                {"overrides": []}, {"overrides": {"other": "inbox"}}, {"overrides": {"messages": 42}},
                {"overrides": {"contexts": "two\nlines"}}, {"overrides": {"messages": "linked/messages"}},
                {"overrides": {"contexts": "alias"}}, {"base": "alias"}, {"base": "workspace.json/subdir"},
                {"overrides": {"scheduler": "workspace.json"}}, {"overrides": {"messages": "."}},
                {"overrides": {"contexts": ".tmp"}}, {"overrides": {"scheduler": ".tmp/messages"}},
                {"overrides": {"scheduler": ".agents/memory/subdir"}},
                {"overrides": {"scheduler": str(root.parent / "outside")}}):
        config.write_text(json.dumps({"project": "demo", "stores": bad}))
        run("workspace-plan.sh", "--json", ok=False)
    config.write_text(json.dumps({"project": "demo", "repos": {"main": "component-a"},
                                  "stores": {"overrides": {"messages": "component-a"}}}))
    run("workspace-plan.sh", "--json", ok=False)

    # A differently spelled directory can be the same checkout or store.
    # On a case-sensitive filesystem the two distinct names remain usable.
    for path in ("COMPONENT-A", "local/MESSAGES"):
        alias = root / path
        same = alias.exists() and alias.samefile(root / path.lower())
        config.write_text(json.dumps({"project": "demo", "repos": {"main": "component-a"},
                                      "stores": {"base": "local", "overrides": {"contexts": path}}}))
        run("workspace-plan.sh", "--json", ok=not same)

    # Exercise the shipped layouts, including the versioned fleet's reviewed
    # Git map and the paired browsers. Never start an agent or service.
    for directory in ("control", "apps/web", "services/api", "control-web", "control-vue3"):
        (root / directory).mkdir(parents=True)
    templates = ("layout", "managed", "multi-environment", "peers", "reviewed", "shared-root")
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
            assert not plan["orchestration"].get("advisory")
            left["orchestration"]["targets"][0]["deploy"]["strategy"] = "ff-only-v1"
            config.write_text(json.dumps(left))
            mixed = json.loads(run("workspace-plan.sh", "--json"))["orchestration"]
            assert [t["deploy"]["strategy"] for t in mixed["targets"]] == ["ff-only-v1", "merge-no-ff-v1"]
        if name == "reviewed":
            strategies = {t["id"]: t["deploy"]["strategy"] for t in plan["orchestration"]["targets"]}
            assert strategies == {"web": "ff-only-v1", "api": "merge-no-ff-v1"}
        if name == "shared-root":
            assert len(plan["browsers"]) == 2
print("PASS: both Workspace packages defer permissions to the provider and preserve store boundaries")
PY
