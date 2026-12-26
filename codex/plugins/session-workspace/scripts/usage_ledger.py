"""Read a bounded snapshot of the existing Scheduler and Chat records. No store writes."""

from collections import Counter, defaultdict
from datetime import datetime
from io import BytesIO
import json
import os
from pathlib import Path
import re
import stat

from usage_records import open_source, unique_fields


TASK = re.compile(r"[A-Za-z0-9_-]{1,240}")
MESSAGE = re.compile(r"[a-f0-9]{8,16}")
DELIVERIES = ("live", "queued", "unsubmitted")
SOURCES = {"scheduler": "SESSION_SCHEDULER_HOME", "messages": "SESSION_CHAT_TARGET_MESSAGES_DIR"}
READ_ERRORS = (OSError, ValueError, TypeError, OverflowError, RecursionError)


def stores(plan):
    """Use only local pinned grants. A launched caller must also have inherited the grant."""
    root = Path(plan["project"]["root"])
    pane = os.getenv("SESSION_WORKSPACE_PANE_NAME")
    role = os.getenv("SESSION_WORKSPACE_ROLE")
    project = os.getenv("SESSION_WORKSPACE_PROJECT_ROOT")
    config = os.getenv("SESSION_WORKSPACE_CONFIG")
    managed = any((pane, role, project))
    if managed and (not pane or not role or project != str(root) or config != plan["config_path"]):
        raise ValueError("Incomplete or mismatched workspace identity")
    paths = {}
    for session in plan["sessions"]:
        for agent in session["panes"]:
            if managed and (agent["name"], agent["role"]) != (pane, role):
                continue
            if agent["runtime"]["name"] == "shell":
                continue
            for grant in agent["grants"]:
                name = grant["store"]
                key = SOURCES.get(name)
                if not key or key not in session["pinned_session_env"] or key not in agent["env_names"]:
                    continue
                path = Path(grant["path"])
                inherited = os.getenv(key)
                if (managed or inherited is not None) and (not inherited or Path(inherited) != path):
                    continue
                if path.is_relative_to(root) and path != root and ".." not in path.parts:
                    paths[name] = path
    return paths


def snapshot(path, limit):
    with open_source(path) as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or info.st_size > limit):
            raise ValueError
        raw = stream.read(limit + 1)
        after = os.fstat(stream.fileno())
        if len(raw) != info.st_size or info.st_mtime_ns != after.st_mtime_ns:
            raise ValueError
        return raw


def timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        date = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return date.timestamp() if date.tzinfo else None
    except (ValueError, OverflowError, OSError):
        return None


def task_history(task, task_id, store):
    if not isinstance(task, dict) or task.get("id") != task_id:
        raise ValueError
    meta = task.get("meta", {})
    for source in (task, meta):
        if isinstance(source, dict) and "scheduler_home" in source:
            path = source["scheduler_home"]
            if not isinstance(path, str) or Path(path) != store:
                raise ValueError
    history = task.get("history")
    if not isinstance(history, list) or not history:
        raise ValueError
    contract = task.get("contract")
    if "contract" in task and (not isinstance(contract, dict) or contract.get("version") != 1):
        raise ValueError
    assign, review, done = ("dispatching", "review-dispatching", "admitted") if contract else (
        "assigned", "review", "done")
    active, wait = [], []
    requests = verdicts = 0
    started = finished = blocked = previous = None
    reviewing = False
    valid_time = True
    for entry in history:
        if not isinstance(entry, dict) or not isinstance(entry.get("event"), str):
            raise ValueError
        event, actor, at = entry["event"], entry.get("actor"), timestamp(entry.get("ts"))
        if at is None or (previous and previous[2] is not None and at < previous[2]):
            valid_time = False
        if event == assign:
            if started is None:
                started = at
            if blocked is not None:
                wait.append((blocked, at))
            reviewing, blocked, finished = False, None, None
        elif event == review:
            requests += 1
            reviewing = True
        elif event in ("blocked", done):
            if reviewing:
                # Inline verdicts and file-backed verdicts share one transition.
                verdicts += 1
            reviewing = False
            if event == done:
                finished = at
            else:
                blocked = at
        elif contract and event == "reconciled":
            reviewing = False
        elif (contract and event == "contract-operation-finished" and actor and previous
              and previous[:2] == ("verifying", actor)):
            active.append((previous[2], at))
        previous = (event, actor, at)
    elapsed = []
    if valid_time and started is not None and finished is not None and task.get("status") == "done":
        elapsed.append((started, finished))
    if not valid_time:
        active, wait = [], []
    # Map review dispatch IDs without opening prompts, review packets or verdict artifacts.
    links = set()
    if isinstance(meta, dict):
        events = meta.get("verdict_events", {})
        ids = [meta.get("review_request_msg_id")]
        if isinstance(events, dict):
            ids += [v.get("request_msg_id") for v in events.values() if isinstance(v, dict)]
        links = {v for v in ids if isinstance(v, str) and MESSAGE.fullmatch(v)}
    return ({"review_requests": requests, "review_verdicts": verdicts,
             "elapsed": elapsed, "active": active, "wait": wait}, links, valid_time)


def scheduler(store):
    tasks, links = {}, defaultdict(set)
    if not store:
        return tasks, links, "unavailable"
    state = "available"
    folder = store / "tasks"
    remaining = 64 * 1024 * 1024
    try:
        fd = open_source(folder, directory=True)
        try:
            if os.fstat(fd).st_uid != os.geteuid():
                raise ValueError
            with os.scandir(fd) as files:
                for index, item in enumerate(files):
                    if index >= 10000 or remaining <= 0:
                        state = "partial"
                        break
                    name = item.name
                    if not name.endswith(".json") or name.startswith("."):
                        continue
                    tid = name[:-5]
                    try:
                        if not TASK.fullmatch(tid):
                            raise ValueError
                        raw = snapshot(folder / name, min(remaining, 4 * 1024 * 1024))
                        remaining -= len(raw)
                        task = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_fields)
                        tasks[tid], ids, valid = task_history(task, tid, store)
                        if not valid:
                            state = "partial"
                        for mid in ids:
                            links[mid].add(tid)
                    except READ_ERRORS:
                        state = "partial"
        finally:
            os.close(fd)
    except READ_ERRORS:
        return {}, {}, "unavailable"
    return tasks, links, state


def messages(store, links):
    """Count outbound delivery IDs once. The excerpt column is never an attribution source."""
    counts = defaultdict(Counter)
    if not store:
        return counts, "unavailable"
    try:
        raw = snapshot(store / "sent-log.tsv", 8 * 1024 * 1024)
    except READ_ERRORS:
        return counts, "unavailable"
    state = "retained"
    deliveries = {}
    for index, line in enumerate(BytesIO(raw)):
        if index >= 10000:
            state = "partial"
            break
        line = line.rstrip(b"\n")
        if not line:
            continue
        try:
            fields = line.split(b"\t")
            if len(fields) not in (7, 8) or not fields[0].isdigit() or fields[4] not in (b"send", b"dispatch"):
                raise ValueError
            mid, delivery = fields[1].decode("ascii"), fields[5].decode("ascii")
            if not MESSAGE.fullmatch(mid) or delivery not in DELIVERIES:
                raise ValueError
            candidates = set(links.get(mid, ()))
            if len(fields) == 8 and fields[7]:
                tid = fields[7].decode("ascii")
                if not TASK.fullmatch(tid):
                    raise ValueError
                candidates.add(tid)
            tid = next(iter(candidates)) if len(candidates) == 1 else None
            if len(candidates) > 1:
                state = "partial"
            row = (tid, delivery, fields[2:5])
            if mid in deliveries and row != deliveries[mid]:
                deliveries[mid] = None
                state = "partial"
            else:
                deliveries[mid] = row
        except ValueError:
            state = "partial"
    for row in deliveries.values():
        if row:
            counts[row[0]][row[1]] += 1
    return counts, state
