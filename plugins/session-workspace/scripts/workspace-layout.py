"""Expand the default project settings for the existing peer engine."""
import json
import os
from pathlib import Path
import re
import stat
import sys

ROLES = ("orchestrator", "executor", "reviewer")
COORDINATION_STORES = ("messages", "scheduler", "contexts")
ID = re.compile(r"[a-z0-9][a-z0-9-]*")
PROVIDERS = ("claude", "codex")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/+@\[\]-]*")
LISTS_EXAMPLE = ('{"models": {"claude": ["opus"], "codex": ["gpt-6.3-astra"]}, '
                 '"efforts": {"orchestrator": ["xhigh"], "executor": ["medium"], "reviewer": ["xhigh"]}}')
COMMON = {"repo", "session_id", "pane_name", "port", "idle_stop_minutes"}


def add_resources(layout, cfg):
    """Translate managed resources into ordinary service sessions, separate from agents."""
    envs = {e["id"]: e for e in cfg["environments"]}
    project = layout["project"]
    groups = {}

    def pane(spec, repo, default_name):
        if repo is not None and (not isinstance(repo, str) or repo not in envs):
            raise ValueError("resource repo must name a configured repository")
        sid = spec.get("session_id", repo + "-services" if repo else "browser")
        if (not isinstance(sid, str) or not ID.fullmatch(sid)
                or sid == "all" or re.fullmatch(r"development(?:-[0-9]+)?", sid)):
            raise ValueError("invalid or reserved service session_id")
        if sid == "lead" and "lead" in layout:
            raise ValueError('session_id "lead" is reserved for the lead session in a file with a lead block. '
                             "Use another session_id for this service or browser")
        if sid not in groups:
            group = {"id": sid, "name": project + "-" + sid, "panes": []}
            groups[sid] = (repo, group)
            cfg["sessions"].append(group)
            if repo:
                envs[repo]["services"].append(sid)
        owner, group = groups[sid]
        if owner != repo:
            raise ValueError("a service session cannot belong to different repositories")
        name = spec.get("pane_name", project + "-" + default_name)
        if not isinstance(name, str) or not ID.fullmatch(name):
            raise ValueError("invalid service pane_name")
        if name == project + "-lead" and "lead" in layout:
            raise ValueError(f"pane_name {json.dumps(name)} is reserved for the lead in a file with a lead block. "
                             "Use another pane_name for this service or browser")
        p = {"name": name, "role": "service", "cwd": envs[repo]["cwd"] if repo else "."}
        if "idle_stop_minutes" in spec:
            p["idle_stop_minutes"] = spec["idle_stop_minutes"]
        group["panes"].append(p)
        return sid, p

    services = layout.get("services", {})
    if not isinstance(services, dict):
        raise ValueError("services must map service IDs to definitions")
    for key, spec in services.items():
        if (not ID.fullmatch(key) or not isinstance(spec, dict)
                or set(spec) - COMMON - {"command", "idle_activity"}):
            raise ValueError("invalid service ID or unknown service fields")
        argv = spec.get("command")
        if (not isinstance(argv, list) or not argv
                or any(not isinstance(arg, str) or "\0" in arg or "\n" in arg or "\r" in arg for arg in argv)
                or not argv[0].strip()):
            raise ValueError(f"services.{key}.command must be a nonempty argv array of single-line strings")
        if "port" in spec and (type(spec["port"]) is not int or not 1 <= spec["port"] <= 65535):
            raise ValueError(f"services.{key}.port must be an integer in 1..65535")
        repo = spec.get("repo", key)
        if repo is None:
            raise ValueError("service repo must name a configured repository")
        _, p = pane(spec, repo, "service-" + key)
        p.update({k: spec[k] for k in ("command", "port", "idle_activity") if k in spec})

    if "browser" in layout and "browsers" in layout:
        raise ValueError("use browser or browsers, never both")
    browsers = [layout["browser"]] if "browser" in layout else layout.get("browsers", [])
    if not isinstance(browsers, list) or ("browsers" in layout and not browsers):
        raise ValueError("browsers must be a nonempty array")
    for spec in browsers:
        if (not isinstance(spec, dict) or set(spec) - COMMON - {"chrome_program", "mcp_package", "mcp_server_name", "mcp_port"}
                or not {"port", "chrome_program", "mcp_package"} <= set(spec)
                or ("repo" in spec and not isinstance(spec["repo"], str))):
            raise ValueError("browser requires port, chrome_program and mcp_package and only supported fields")
        program = spec["chrome_program"]
        if (not isinstance(program, str) or not program.strip() or any(ord(c) < 32 for c in program)
                or type(spec["port"]) is not int):
            raise ValueError("browser requires a single-line program and integer port")
        sid, p = pane(spec, spec.get("repo"), "browser")
        if "pane_name" not in spec and sid != "browser":
            p["name"] += "-" + sid
        b = {k: v for k, v in spec.items() if k not in ("repo", "idle_stop_minutes")}
        b.update(session_id=sid, pane_name=p["name"])
        # One profile per session even when the user starts with a single
        # browser. Adding a second browser must preserve the first profile.
        cfg.setdefault("browsers", []).append(b)
    if groups:
        cfg["roles"]["service"] = {"runtime": "shell", "env_group": "none"}


def add_reviewed_git(layout, cfg):
    """Bind review instructions to named checkouts, independently of role enforcement."""
    if "reviewed_git" not in layout:
        return
    review = layout["reviewed_git"]
    if (not isinstance(review, dict) or set(review) - {"targets", "gates"}
            or not isinstance(review.get("targets"), dict) or not review["targets"]):
        raise ValueError("reviewed_git requires a nonempty targets map and accepts optional gates")
    gates = {"plan_review_ttl_minutes": 60, "audit_ttl_minutes": 60}
    windows = review.get("gates", {})
    if (not isinstance(windows, dict) or windows.keys() - gates.keys()
            or any(type(t) is not int or not 1 <= t <= 1440 for t in windows.values())):
        raise ValueError("reviewed_git.gates expects plan_review_ttl_minutes and audit_ttl_minutes in 1..1440")
    gates.update(windows)
    repos = {e["id"]: e["cwd"] for e in cfg["environments"]}
    targets = []
    for key, spec in review["targets"].items():
        required = {"remote", "work_branch", "release_branch"}
        if (key not in repos or not isinstance(spec, dict) or not required <= spec.keys()
                or spec.keys() - required - {"strategy", "align_work_after_release"}):
            raise ValueError("each reviewed_git target needs a known repo ID, remote, work_branch and release_branch")
        if list(repos.values()).count(repos[key]) != 1:
            raise ValueError(f"reviewed_git target {key} must identify one unambiguous checkout")
        targets.append({"id": key, "cwd": repos[key], **{k: spec[k] for k in sorted(required)},
                        "deploy": {"strategy": spec.get("strategy", "merge-no-ff-v1"),
                                   "align_work_after_release": spec.get("align_work_after_release", False)}})
    cfg["orchestration"] = {"enabled": True, "profile": "reviewed-git-v1",
                            "targets": targets, "gates": gates}


def project_stores(settings, root, workdirs):
    """Keep the three launch pins and role grants together when paths change."""
    if not isinstance(settings, dict) or set(settings) - {"base", "overrides"}:
        raise ValueError("stores accepts only base and overrides")
    overrides = settings.get("overrides", {})
    if not isinstance(overrides, dict) or set(overrides) - set(COORDINATION_STORES):
        raise ValueError("stores.overrides accepts only messages, scheduler and contexts")

    def directory(value, field):
        if not isinstance(value, str) or not value.strip() or any(ord(c) < 32 for c in value):
            raise ValueError(f"{field} must be a nonempty path without control characters")
        path = root / value
        if ".." in path.parts or not path.is_relative_to(root):
            raise ValueError(f"{field} must stay inside the project root without '..' components")
        # Consumers refuse symlinks. Check every existing component, but let
        # users preview the plan before creating the store directories.
        relative = path.relative_to(root)
        current = root
        for part in relative.parts:
            current /= part
            try:
                info = current.lstat()
            except FileNotFoundError:
                break
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError(f"{field} must use directories without symlinks")
        return relative

    def contains(parent, child):
        if child.is_relative_to(parent):
            return True
        # Existing directories can have alternate spellings on disk. Compare
        # the child prefix at the same depth, skipping external checkouts.
        depth = len(parent.parts)
        if ".." in child.parts or len(child.parts) < depth:
            return False
        try:
            return (root / parent).samefile(root.joinpath(*child.parts[:depth]))
        except FileNotFoundError:
            return False

    base = directory(settings.get("base", ".tmp"), "stores.base")
    # Chat hardens its tree recursively. Context rejects unrelated files.
    # No store may contain another store or an agent's working directory.
    reserved = [Path(".agents/memory")]
    paths = {}
    for name in COORDINATION_STORES:
        field = f"stores.overrides.{name}" if name in overrides else f"stores.base/{name}"
        path = directory(overrides.get(name, f"{base}/{name}"), field)
        if path == Path(".") or any(contains(path, Path(cwd)) for cwd in workdirs):
            raise ValueError(f"{field} must be a project subdirectory that does not contain an agent working directory")
        if any(contains(path, other) or contains(other, path) for other in reserved):
            raise ValueError(f"{field} must not overlap another store")
        reserved.append(path)
        if name in overrides:
            paths[name] = str(path)
    return {"base": str(base), "overrides": paths, "pin": list(COORDINATION_STORES),
            "memory": {"mode": "shared", "root": ".agents/memory"}}


def provider_of(models, name):
    """The provider whose list has this model, or None."""
    return next((p for p, names in models.items() if name in names), None)


def choice_lists(layout):
    """Check the compact launch settings. Return the ones that are set, with
    every list written out. The first entry of a list is its default."""
    if {"models", "efforts"} & set(layout) and "runtimes" in layout:
        raise ValueError("models and efforts replace runtimes. To give a role another provider, set defaults.<role>.model. "
                         "Example: " + LISTS_EXAMPLE)

    def entries(value, field, valid, expected):
        values = [value] if isinstance(value, str) else value
        if not isinstance(values, list) or not values:
            raise ValueError(f"{field} must be a string or a nonempty list")
        for entry in values:
            if not isinstance(entry, str) or not valid(entry):
                raise ValueError(f"{field} has an invalid entry {json.dumps(entry)}. Expected {expected}")
            if values.count(entry) > 1:
                raise ValueError(f"{field} lists {json.dumps(entry)} more than once")
        return values

    def mapping(field, keys):
        value = layout[field]
        if not isinstance(value, dict):
            raise ValueError(f"{field} must be an object")
        unknown = sorted(set(value) - set(keys))
        if unknown:
            raise ValueError(f"{field} has an unknown key {json.dumps(unknown[0])}. Use " + ", ".join(keys))
        return value

    def model(value):
        return MODEL.fullmatch(value) and value not in ("null", "inherit")

    out = {}
    if "models" in layout:
        models = mapping("models", PROVIDERS)
        if not models:
            raise ValueError("models must list at least one model for claude or codex")
        out["models"] = {p: entries(v, f"models.{p}", model, "a model name, not inherit") for p, v in models.items()}
        for name in out["models"].get("claude", []):
            if name in out["models"].get("codex", []):
                raise ValueError(f"models lists {json.dumps(name)} for both claude and codex")
    if "efforts" in layout:
        out["efforts"] = {r: entries(v, f"efforts.{r}", EFFORTS.__contains__, "one of " + ", ".join(EFFORTS))
                          for r, v in mapping("efforts", ROLES).items()}
    if {"models", "efforts"} & set(layout) and layout.get("defaults"):
        # Kept for the engine: an explicit default wins over the rule for its role.
        out["defaults"] = layout["defaults"]
        for role, chosen in out["defaults"].items():
            if "models" in out and "model" in chosen and provider_of(out["models"], chosen["model"]) is None:
                raise ValueError(f"defaults.{role}.model {json.dumps(chosen['model'])} is not in models")
            if "effort" in chosen and chosen["effort"] not in out.get("efforts", {}).get(role, [chosen["effort"]]):
                raise ValueError(f"defaults.{role}.effort {json.dumps(chosen['effort'])} is not in efforts.{role}")
    if "workers" in layout:
        out["workers"] = workers = mapping("workers", ("show",))
        if type(workers.get("show", False)) is not bool:
            raise ValueError("workers.show must be true or false")
    if "knowledge" in layout:
        out["knowledge"] = knowledge = mapping("knowledge", ("auto_recall", "recall_on_agent_messages"))
        if "auto_recall" in knowledge and knowledge["auto_recall"] not in ("off", "session", "prompt", "both"):
            raise ValueError("knowledge.auto_recall must be off, session, prompt or both")
        if type(knowledge.get("recall_on_agent_messages", True)) is not bool:
            raise ValueError("knowledge.recall_on_agent_messages must be true or false")
    if "notifications" in layout:
        events = ("routine", "acknowledgement", "milestone", "decision", "blocker", "handover", "completion")
        out["notifications"] = mapping("notifications", events)
        for event, enabled in out["notifications"].items():
            if type(enabled) is not bool:
                raise ValueError(f"notifications.{event} must be true or false")
    if "lead" in layout:
        out["lead"] = lead = dict(mapping("lead", ("runtime", "model", "effort", "max_orchestrators", "max_agents")))
        models = out.get("models")
        if "runtime" in lead:
            if lead["runtime"] not in PROVIDERS:
                raise ValueError("lead.runtime must be claude or codex")
            if models and lead["runtime"] not in models:
                raise ValueError(f"lead.runtime {lead['runtime']} is not in models")
        if "model" in lead:
            if not isinstance(lead["model"], str) or not model(lead["model"]):
                raise ValueError("lead.model must be a model name, not inherit")
            if models:
                provider = provider_of(models, lead["model"])
                if provider is None:
                    raise ValueError(f"lead.model {json.dumps(lead['model'])} is not in models")
                if lead.setdefault("runtime", provider) != provider:
                    raise ValueError(f"lead.runtime is {lead['runtime']}, but models lists lead.model "
                                     f"{json.dumps(lead['model'])} for {provider}")
        if "effort" in lead and lead["effort"] not in EFFORTS:
            raise ValueError("lead.effort must be one of " + ", ".join(EFFORTS))
        for cap in ("max_orchestrators", "max_agents"):
            if cap in lead and (type(lead[cap]) is not int or lead[cap] < 1):
                raise ValueError(f"lead.{cap} must be a whole number of 1 or more")
    return out


def lead_role(lead, orchestrator, models):
    """The lead's runtime and agent settings. What its block leaves out comes from the
    orchestrator, or from the other provider's first model when it uses that one."""
    settings = dict(orchestrator.get("agent", {}))
    runtime = lead.get("runtime", orchestrator["runtime"])
    if runtime != orchestrator["runtime"]:
        settings.pop("model", None)
        if models:
            settings["model"] = models[runtime][0]
        if settings.get("effort") not in EFFORTS:
            settings.pop("effort", None)
    settings.update({k: lead[k] for k in ("model", "effort") if k in lead})
    return {**orchestrator, "runtime": runtime, "agent": settings}


def expand(layout, base):
    fields = ("project", "orchestrator", "repos", "runtimes", "defaults", "stores", "knowledge", "notifications",
              "services", "browser", "browsers", "reviewed_git", "models", "efforts", "workers", "lead",
              "claude_session_names")
    if set(layout) - set(fields):
        raise ValueError("unsupported project field or mixed schemas. Use " + ", ".join(fields))
    claude_session_names = layout.get("claude_session_names", False)
    if type(claude_session_names) is not bool:
        raise ValueError("claude_session_names must be true or false")
    project = layout.get("project")
    repos = layout.get("repos", {"main": "."})
    runtimes = layout.get("runtimes", {})
    if not isinstance(repos, dict) or not repos:
        raise ValueError("repos must map at least one repository ID to its directory")
    for name in (project, *repos):
        if not isinstance(name, str) or not ID.fullmatch(name):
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

    lists = choice_lists(layout)
    if "models" in lists:
        # The first provider in the file is the default, and a reviewer gets the one that
        # the orchestrator does not use. A model in defaults selects its own provider.
        models = lists["models"]
        first = next(iter(models))
        runtimes = {r: provider_of(models, defaults.get(r, {}).get("model")) for r in ROLES}
        runtimes = {r: p or first for r, p in runtimes.items()}
        if "model" not in defaults.get("reviewer", {}):
            runtimes["reviewer"] = next((p for p in models if p != runtimes["orchestrator"]), first)
        defaults = {r: {"model": models[runtimes[r]][0], **defaults.get(r, {})} for r in ROLES}
    for role, levels in lists.get("efforts", {}).items():
        defaults[role] = {"effort": levels[0], **defaults.get(role, {})}

    def directory(value):
        if not isinstance(value, str) or not value.strip() or any(ord(c) < 32 for c in value):
            raise ValueError("each working directory must be a nonempty path without control characters")
        path = (base / value).resolve(strict=True)
        if not path.is_dir():
            raise ValueError(f"not a directory {value}")
        return os.path.relpath(path, base)

    orchestrator = directory(layout.get("orchestrator", "."))
    checkouts = {name: directory(path) for name, path in repos.items()}
    stores = project_stores(layout.get("stores", {}), base, [orchestrator, *checkouts.values()])
    # Grants supply provider directory arguments. The pinned group also
    # supplies the shared store variables to the CLI and its child shells.
    roles = {r: {"runtime": runtimes.get(r, "codex"), "env_group": "dev",
                 "grants": stores["pin"] + ["memory"]} for r in ROLES}
    for role, settings in defaults.items():
        roles[role]["agent"] = settings
    if "lead" in lists:
        roles["lead"] = lead_role(lists["lead"], roles["orchestrator"], lists.get("models"))
    cfg = {
        "schema_version": 6,
        "project": {"id": project, "display_name": project, "root": "."},
        "runtimes": {r: {"program": r, "args": []} for r in sorted({v["runtime"] for v in roles.values()})},
        "roles": roles,
        "env": {"groups": {"dev": {"values": {}, "pin_to_session": True}}},
        "stores": stores,
        "sessions": [{"id": "development", "name": project + "-development-1", "panes": [
            {"name": project + "-orchestrator-1", "role": "orchestrator",
             "cwd": orchestrator}
        ]}],
        "environments": [{"id": name, "cwd": cwd, "services": [], "executors": "many"}
                         for name, cwd in checkouts.items()],
        "peers": {"session": "development", "advisory": True, **lists},
        "behavior": {"default_start_target": "development", "stop_scope": "selected", "attach": "if_terminal",
                     "claude_session_names": claude_session_names},
        "harness": {"enabled": False, "roles": {r: r for r in ROLES}},
    }
    if "lead" in lists:
        cfg["sessions"].append({"id": "lead", "name": project + "-lead", "panes": [
            {"name": project + "-lead", "role": "lead", "cwd": orchestrator}]})
        cfg["behavior"]["default_start_target"] = "lead"
    add_resources(layout, cfg)
    add_reviewed_git(layout, cfg)
    return cfg


if __name__ == "__main__":
    try:
        print(json.dumps(expand(json.load(sys.stdin), Path(sys.argv[1]).resolve(strict=True))))
    except (ValueError, OSError, RuntimeError) as error:
        sys.exit(f"ERROR: invalid workspace layout: {error}")
