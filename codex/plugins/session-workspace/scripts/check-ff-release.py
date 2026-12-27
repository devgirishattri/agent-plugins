"""Check one executor checkpoint for ff-only-v1. Never grant authority or mutate refs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def git(*args):
    return subprocess.check_output(["git", "--no-optional-locks", *args], text=True, stderr=subprocess.PIPE,
                                   env=dict(os.environ, GIT_NO_LAZY_FETCH="1")).rstrip("\n")


def target_for(config, name):
    plan = Path(__file__).with_name("workspace-plan.sh")
    data = json.loads(subprocess.check_output(["bash", plan, "--config", config, "--json"]))
    profile = data.get("orchestration", {})
    require(profile.get("active") and profile["profile"] == "reviewed-git-v1", "inactive reviewed Git")
    target, = (t for t in profile["targets"] if t["id"] == name)
    require(target["deploy"] == {"strategy": "ff-only-v1", "align_work_after_release": False},
            "expected ff-only-v1 without work alignment")
    require(target["cwd"] == str(Path.cwd()) == git("rev-parse", "--show-toplevel"),
            "run in the target checkout root")
    require(not any(e.get("branch") for e in data.get("environments", [])
                    if e["id"] == target.get("environment")), "lane executor cannot update release")
    return target, [str(Path(config).resolve()), data["project"]["id"], target, profile["gates"]]


def clean_checkout(expected, work, release):
    require(git("symbolic-ref", "HEAD") == expected, "wrong checked-out branch")
    require(git("rev-parse", "--is-shallow-repository") == "false", "shallow checkout")
    require(not git("replace", "--list") and not git("for-each-ref", "refs/replace/"),
            "replacement refs present")
    # A non-shallow partial clone can still lack blobs needed for checkout.
    # --quiet suppresses ordinary objects while --missing=print lists omissions.
    require(not git("rev-list", "--objects", "--quiet", "--missing=print", work, release),
            "missing objects in work or release history")
    for name in ("info/grafts", "MERGE_HEAD", "REVERT_HEAD", "CHERRY_PICK_HEAD", "rebase-apply",
                 "rebase-merge", "sequencer", "BISECT_START"):
        require(not Path(git("rev-parse", "--git-path", name)).exists(), f"unexpected {name}")
    require(not git("status", "--porcelain=v1", "--untracked-files=all", "--ignore-submodules=none"),
            "checkout must be clean")
    require(all(row.startswith("H ") for row in git("ls-files", "-v").splitlines()),
            "incomplete or hidden index entries")


def replaced_paths(base, tip):
    """List untracked paths, ignored ones too, that a checkout update from base to tip would replace."""
    def parents(path):
        return {path[:index] for index, char in enumerate(path) if char == "/"}

    # A case-insensitive checkout stores names that differ only by case in one file.
    fold = str.casefold if git("config", "--bool", "--default=false", "--get", "core.ignorecase") == "true" else str
    added = {fold(path) for path in git("diff-tree", "-r", "-z", "--name-only", "--no-renames", "--diff-filter=A",
                                        base, tip).split("\0") if path}
    # Git needs each added path as a file and each of its parents as a folder.
    occupied = added.union(*map(parents, added))
    return [path for path in git("ls-files", "--others", "-z").split("\0")
            if path and (fold(path.rstrip("/")) in occupied or parents(fold(path)) & added)]


def check_remote(remote, work, release):
    urls = git("remote", "get-url", "--all", remote).splitlines()
    require(len(urls) == 1 and urls == git("remote", "get-url", "--push", "--all", remote).splitlines(),
            "require one matching fetch and push destination")
    require(git("config", "--bool", "--default=false", "--get", f"remote.{remote}.mirror") == "false",
            "mirror pushes are forbidden")
    # After a push Git updates local refs according to the fetch mapping.
    # Accept ordinary branch tracking, including a list of individual branches.
    sources = set()
    for spec in git("config", "--get-all", f"remote.{remote}.fetch").splitlines():
        source, _, dest = spec.removeprefix("+").partition(":")
        branch = source.removeprefix("refs/heads/")
        require(source == "refs/heads/" + branch and dest == f"refs/remotes/{remote}/{branch}",
                "unexpected fetch mapping")
        sources.add(branch)
    require("*" in sources or release in sources, "fetch mapping must track release")
    for branch in (work, release):
        for ref in ("refs/heads/" + branch, f"refs/remotes/{remote}/{branch}"):
            code = subprocess.run(["git", "symbolic-ref", "--quiet", "--no-recurse", ref],
                                  stdout=subprocess.DEVNULL).returncode
            require(code == 1, f"unsafe symbolic ref or unreadable ref {ref}")
        require(git("rev-parse", "--verify", "--symbolic-full-name", branch) == "refs/heads/" + branch,
                f"ambiguous branch {branch}")
    return urls[0]


def check(target, coordinates, phase, approved, binding):
    remote, work, release = (target[k] for k in ("remote", "work_branch", "release_branch"))
    head = "refs/heads/"
    tracking = "refs/remotes/" + remote + "/"
    url = check_remote(remote, work, release)
    # Bind the effective destination without printing a potentially private URL.
    payload = json.dumps([coordinates, url], sort_keys=True).encode()
    observed = hashlib.sha256(payload).hexdigest()
    if phase != "prepare":
        require(binding == observed, "target binding changed or missing")
    current = release if phase in ("before-merge", "before-push") else work
    clean_checkout(head + current, head + work, head + release)
    if phase == "prepare":
        return dict(phase=phase, binding=observed)

    def pair(prefix):
        return [git("show-ref", "--verify", "--hash", prefix + branch) for branch in (release, work)]

    local = pair(head)
    if phase == "preflight":
        require(approved is None, "preflight takes no approval")
        base, tip = local
    else:
        require(approved and approved[0] == target["id"], "missing or wrong target approval")
        base, tip = approved[1:]
        require(all(re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", oid) and len(oid) == len(local[1])
                    for oid in (base, tip)), "approval requires full IDs")
    require(local == [tip if phase in ("before-push", "verify") else base, tip],
            "local refs differ from approval")
    expected = [tip if phase == "verify" else base, tip]
    require(pair(tracking) == expected, "tracking refs differ from expected IDs")
    require(base != tip, "nothing to ship")
    require(git("merge-base", "--all", base, tip) == base, "release must be a strict ancestor of work")
    outgoing = git("rev-list", "--reverse", base + ".." + tip).splitlines()
    require(outgoing and outgoing[-1] == tip, "missing outgoing commits")
    if phase == "before-merge":
        # Status hides ignored files, and the fast-forward would replace them without a warning.
        blocked = replaced_paths(base, tip)
        require(not blocked, "fast-forward would replace ignored local content: " + json.dumps(blocked[:5]))

    # Ask the remote last. A tracking ref alone cannot prove the current tip.
    refs = [head + release, head + work]
    live = git("ls-remote", "--refs", "--exit-code", remote, *refs).splitlines()
    require(sorted(live) == sorted(oid + "\t" + ref for oid, ref in zip(expected, refs)),
            "live remote refs differ from expected IDs")
    return dict(phase=phase, binding=observed, subject=[target["id"], base, tip], outgoing=outgoing,
                local=local, tracking=expected, live=live)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("target")
    parser.add_argument("phase", choices=("prepare", "preflight", "recheck", "before-merge", "before-push", "verify"))
    parser.add_argument("--binding")
    parser.add_argument("--approved", nargs=3, metavar=("TARGET", "BASE", "TIP"))
    args = parser.parse_args()
    require(not any(key in os.environ for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR",
                "GIT_INDEX_FILE", "GIT_NAMESPACE", "GIT_REPLACE_REF_BASE", "GIT_GRAFT_FILE",
                "GIT_SHALLOW_FILE", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES")),
            "unexpected Git checkout override")
    target, coordinates = target_for(args.config, args.target)
    print(json.dumps(check(target, coordinates, args.phase, args.approved, args.binding)))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Release check stopped: {exc}")
