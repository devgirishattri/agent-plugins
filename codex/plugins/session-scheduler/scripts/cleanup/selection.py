"""Build the same cleanup selection for preview, lock acquisition and apply.

The shell owns the scheduler locks. No path stored in task JSON is followed.
"""
from collections import deque
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from resource_state import retained_tasks

TASK = re.compile(r"[a-zA-Z0-9_.-]+")
VERDICT = re.compile(r"(.+)-verdict-([a-f0-9]{16})(?:-notice)?")
SUFFIXES = ("-ack-done", "-ack-blocked", "-ack-review", "-review")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def identity(path):
    info = path.lstat()
    directory = stat.S_ISDIR(info.st_mode)
    require(info.st_uid == os.getuid() and (directory or
            (stat.S_ISREG(info.st_mode) and info.st_nlink == 1)), "unsafe cleanup path")
    return directory, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def fingerprint(path):
    before = identity(path)
    sha = hashlib.sha256()
    if not before[0]:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as source:
            for chunk in iter(lambda: source.read(131072), b""):
                sha.update(chunk)
    require(identity(path) == before, "candidate changed during inspection")
    return before, sha.hexdigest()


def walk(path, entries):
    entries[path] = fingerprint(path)
    if entries[path][0][0]:
        for child in sorted(path.iterdir()):
            walk(child, entries)


def visible(directory, suffix=""):
    # Match the original shell globs at the store boundary. Inside a
    # selected handoff, walk() includes even dotfiles in the confirmation.
    for path in sorted(directory.iterdir()):
        if not path.name.startswith(".") and path.name.endswith(suffix):
            yield path


def eligible(root, threshold, status, now, notes):
    tasks = {}
    targets = {}
    reserved = retained_tasks(root)
    for path in visible(root / "tasks", ".json"):
        key = path.stem
        require(TASK.fullmatch(key) and key not in {".", ".."} and not identity(path)[0], "invalid task path")
        task = json.loads(path.read_bytes())
        require(isinstance(task, dict) and task.get("id", key) == key, "invalid task identity")
        tasks[key] = task
        if status and task.get("status") != status:
            continue
        try:
            stamp = datetime.fromisoformat(task["updated_at"].replace("Z", "+00:00"))
            if not stamp.tzinfo or stamp.timestamp() <= 0:
                raise ValueError
            age = now - int(stamp.timestamp())
        except (KeyError, AttributeError, ValueError, OverflowError):
            notes.append(f"WARN: skipping {key}: invalid updated_at")
            continue
        if age < threshold:
            continue
        if "contract" in task:
            notes.append(f"kept {key} (verification contract)")
        elif key in reserved:
            notes.append(f"kept {key} (resource reservation or prerequisite)")
        else:
            targets[key] = age

    # Propagate retention until every dependency of a survivor is safe.
    pending = deque(sorted(tasks.keys() - targets.keys()))
    while pending:
        survivor = pending.popleft()
        dependencies = tasks[survivor].get("depends_on", [])
        require(isinstance(dependencies, list) and all(isinstance(k, str) for k in dependencies),
                "invalid task dependencies")
        for key in dependencies:
            if key in targets:
                del targets[key]
                notes.append(f"kept {key} (referenced by {survivor})")
                pending.append(key)
    return tasks, targets


def prompt_owners(stem):
    # A lifecycle name may also be a different task's base prompt.
    yield stem
    for suffix in SUFFIXES:
        if stem.endswith(suffix):
            yield stem[:-len(suffix)]
    verdict = VERDICT.fullmatch(stem)
    if verdict:
        yield verdict[1]


def selection(root, duration, threshold, status):
    now = int(time.time())
    notes = []
    tasks, targets = eligible(root, threshold, status, now, notes)
    locks = set(targets)
    orphans = []
    entries = {}
    prompts = set()
    for key in targets:
        walk(root / "tasks" / (key + ".json"), entries)
        prompts.add(key)
        prompts.update(key + tail for tail in SUFFIXES)
        events = ((tasks[key].get("meta") or {}).get("verdict_events") or {})
        for event in events:
            if re.fullmatch(r"[a-f0-9]{16}", event):
                prompts.update((f"{key}-verdict-{event}", f"{key}-verdict-{event}-notice"))
        # Drafts of crashed assignments. The lock of a task named <key>.prompt.a
        # also matches, but it is a folder.
        for path in (root / "locks").glob(key + ".prompt.??????"):
            if path.is_file():
                walk(path, entries)

    survivors = tasks.keys() - targets.keys()
    for path in visible(root / "prompts", ".md"):
        require(not identity(path)[0], "invalid prompt file")
        owners = set(prompt_owners(path.stem))
        if owners & survivors:
            continue
        if path.stem not in prompts:
            if owners & tasks.keys() or now - int(path.stat().st_mtime) < threshold:
                continue
            if not all(TASK.fullmatch(k) and k not in {".", ".."} for k in owners):
                continue
            orphans.append(path)
        locks.update(owners)
        walk(path, entries)
    for path in visible(root / "handoffs"):
        key = path.name
        if not TASK.fullmatch(key) or key in survivors or not identity(path)[0]:
            continue
        if key not in targets:
            if now - int(path.stat().st_mtime) < threshold:
                continue
            locks.add(key)
            orphans.append(path)
        walk(path, entries)

    locks = sorted(locks)
    scope = [str(root), duration, status, locks, sorted(targets), list(map(str, orphans))]
    records = [(str(path.relative_to(root)), entries[path]) for path in sorted(entries)]
    digest = hashlib.sha256(json.dumps([scope, records], separators=(",", ":")).encode()).hexdigest()
    return digest, locks, entries, notes, tasks, targets, orphans


def remove(entries):
    # Never recursively delete live contents. A new child survives and
    # makes rmdir fail. Keep the ledger records until their artifacts are gone.
    def order(path):
        return (-len(path.parts), path.parent.name == "tasks", str(path))

    for path in sorted(entries, key=order):
        before = entries[path][0]
        if before[0]:
            # Removing children changes the directory's own size and mtime.
            require(identity(path)[:3] == before[:3], "directory changed during cleanup")
            path.rmdir()
        else:
            require(identity(path) == before, "file changed during cleanup")
            path.unlink()


def main(mode, duration, seconds, status, expected=""):
    require(mode in ("preview", "locks", "apply", "legacy"), "invalid cleanup mode")
    root = Path(os.environ["SESSION_SCHEDULER_HOME"])
    require(root.is_absolute() and root != Path("/") and not root.is_symlink(), "unsafe scheduler root")
    root = root.resolve(strict=True)
    for name in ("tasks", "handoffs", "prompts", "locks"):
        require(identity(root / name)[0], "invalid scheduler directory")
    digest, locks, entries, notes, tasks, targets, orphans = selection(root, duration, int(seconds), status)
    if mode == "locks":
        print(digest)
        for key in locks:
            print(key)
        return
    applying = mode != "preview"
    if applying:
        # Legacy direct callers may see a new contract retain their last task.
        require(expected == digest or (mode == "legacy" and not entries),
                "selection changed, preview again before confirming")
        for key in locks:
            holder = root / "locks" / (key + ".lock") / "pid"
            require(identity(holder.parent)[0] and not identity(holder)[0] and
                    holder.read_text().strip() == str(os.getppid()), "cleanup lock not held")
        remove(entries)
    else:
        print("Preview SHA256\t" + digest)
    for message in notes:
        print(message)
    for key, age in targets.items():
        if applying:
            print(f"Deleted\t{key}")
        else:
            print(f"Would delete\t{key}\tstatus={tasks[key].get('status','')}\tage={age}s")
    print("Orphans:")
    for path in orphans:
        print("Deleted orphan" if applying else "Would delete orphan", path, sep="\t")
    verb = "deleted" if applying else "would_delete"
    print(f"Summary\t{verb}={len(targets)}\torphans={len(orphans)}")


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except (ValueError, TypeError, KeyError, OSError, AttributeError, RecursionError) as error:
        reason = str(error) if type(error) is ValueError else "unsafe, unreadable or changing selection"
        sys.exit(f"ERROR: {reason}. Inspect the ledger before retrying a partial cleanup.")
