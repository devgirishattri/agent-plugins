"""Expand a compact project layout for the existing peer engine."""
import json
import os
from pathlib import Path
import re
import sys

ROLES = ("orchestrator", "executor", "reviewer")


def expand(layout, base):
    if set(layout) - {"project", "orchestrator", "repos", "runtimes", "defaults"}:
        raise ValueError("use either a compact layout (project, orchestrator, repos, runtimes, defaults) or a versioned workspace")
    project = layout.get("project")
    repos = layout.get("repos")
    runtimes = layout.get("runtimes", {})
    if not isinstance(repos, dict) or not repos:
        raise ValueError("repos must map at least one repository ID to its directory")
    for name in (project, *repos):
        if not isinstance(name, str) or not re.fullmatch("[a-z0-9][a-z0-9-]*", name):
            raise ValueError("project and repo IDs must match [a-z0-9][a-z0-9-]*")
    if (not isinstance(runtimes, dict) or set(runtimes) - set(ROLES)
            or any(r not in ("codex", "claude") for r in runtimes.values())):
        raise ValueError("runtimes must map orchestrator, executor or reviewer to codex or claude")

    defaults = layout.get("defaults", {})
    if not isinstance(defaults, dict) or set(defaults) - set(ROLES):
        raise ValueError("defaults must map orchestrator, executor or reviewer to model and effort settings")
    for role, settings in defaults.items():
        if (not isinstance(settings, dict) or set(settings) - {"model", "effort"}
                or any(not isinstance(value, str) for value in settings.values())):
            raise ValueError(f"defaults.{role} accepts only model and effort strings")

    def directory(value):
        if not isinstance(value, str) or not value.strip() or any(ord(c) < 32 for c in value):
            raise ValueError("each working directory must be a nonempty path without control characters")
        path = (base / value).resolve(strict=True)
        if not path.is_dir():
            raise ValueError(f"not a directory {value}")
        return os.path.relpath(path, base)

    stores = ["messages", "scheduler", "contexts"]
    # Grants supply provider directory arguments. The pinned group also
    # supplies the shared store variables to the CLI and its child shells.
    roles = {r: {"runtime": runtimes.get(r, "codex"), "env_group": "dev",
                 "grants": stores + ["memory"]} for r in ROLES}
    for role, settings in defaults.items():
        roles[role]["agent"] = settings
    return {
        "schema_version": 6,
        "project": {"id": project, "display_name": project, "root": "."},
        "runtimes": {r: {"program": r, "args": []} for r in sorted({v["runtime"] for v in roles.values()})},
        "roles": roles,
        "env": {"groups": {"dev": {"values": {}, "pin_to_session": True}}},
        "stores": {"base": ".tmp", "pin": stores, "memory": {"mode": "shared", "root": ".agents/memory"}},
        "sessions": [{"id": "development", "name": project + "-development", "panes": [
            {"name": project + "-orchestrator", "role": "orchestrator",
             "cwd": directory(layout.get("orchestrator", "."))}
        ]}],
        "environments": [{"id": name, "cwd": directory(path), "services": [], "executors": "many"}
                         for name, path in repos.items()],
        "peers": {"session": "development", "advisory": True},
        "behavior": {"default_start_target": "development", "stop_scope": "selected", "attach": "if_terminal"},
        "harness": {"enabled": False, "roles": {r: r for r in ROLES}},
    }


if __name__ == "__main__":
    try:
        print(json.dumps(expand(json.load(sys.stdin), Path(sys.argv[1]).resolve(strict=True))))
    except (ValueError, OSError, RuntimeError) as error:
        sys.exit(f"ERROR: invalid workspace layout: {error}")
