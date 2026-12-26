#!/usr/bin/env python3
"""Read-only accounting for one planned workspace. All amounts are observed subtotals."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from usage_ledger import TASK, DELIVERIES, messages, scheduler, stores  # noqa: E402
from usage_records import read_session  # noqa: E402


COUNTERS = ("input_tokens", "cached_input_tokens", "cache_write_tokens", "output_tokens",
            "agent_calls", "tool_calls")
ROLES = ("lead", "orchestrator", "executor", "reviewer")
MAX_OBSERVATIONS = 250_000


class ReportError(Exception):
    """Safe, fixed user-facing error."""


def workspace(config):
    command = ["bash", str(HERE / "workspace-plan.sh"), "--json"]
    if config is not None:
        command += ["--config", config]
    result = subprocess.run(command, capture_output=True)
    if result.returncode:
        raise ReportError("Cannot load this workspace. Check workspace plan.")
    plan = json.loads(result.stdout)
    try:
        paths = stores(plan)
    except ValueError:
        raise ReportError("Workspace identity does not match the selected plan.") from None
    return plan["project"], paths


def duration(spans):
    """Measure a union in seconds, with no charge for parallel overlap or missing spans."""
    if not spans:
        return None
    finish, total = None, 0
    for start, end in sorted(spans):
        total += max(0, end - (max(start, finish) if finish is not None else start))
        finish = max(end, finish) if finish is not None else end
    return round(total, 3)


def times(elapsed, active, wait):
    wall, busy = duration(elapsed), duration(active)
    covered = duration(active + wait)
    waiting = round(covered - (busy or 0), 3) if wait else None
    unknown = None
    if wall is not None:
        # Work outside the measured wall intervals cannot explain a gap within them.
        unknown = round(duration(elapsed + active + wait) - (covered or 0), 3)
    return {"elapsed_seconds": wall, "active_seconds": busy, "wait_seconds": waiting,
            "unknown_seconds": unknown}


def session_rows(entries, root, tasks, selected):
    """Deduplicate before grouping. One file must cover one dedicated session and scope."""
    sessions, aliases, seen = {}, {}, {}
    groups = defaultdict(list)
    remaining = MAX_OBSERVATIONS
    if len(entries) > 64:
        raise ReportError("Select at most 64 provider files per report.")
    for provider, role, task, path in entries:
        if provider not in ("codex", "claude") or role not in (*ROLES, "-"):
            raise ReportError("Use codex or claude and a workspace role or - for unknown.")
        role = None if role == "-" else role
        task = None if task == "-" else task
        if task is not None and task not in tasks:
            raise ReportError("Session task is unavailable in this workspace. Use - for unknown.")
        if selected and task != selected:
            raise ReportError("Select only sessions dedicated to the requested task.")
        scope = (task, provider, role)
        try:
            session = read_session(provider, Path(path), root)
        except ValueError:
            raise ReportError("Unsafe, unreadable or unbound provider transcript.") from None
        # Bound the observations we retain, including aliases, repeated IDs
        # and the individual context blocks inside a single record.
        remaining -= len(session["records"]) + len(session["aliases"])
        remaining -= sum(len(row.get("contexts", ())) for row in session["records"])
        if remaining < 0:
            raise ReportError("Too many observations. Select fewer sessions.")
        key = (provider, session["session_id"])
        if key in sessions:
            if sessions[key] != (scope, session):
                raise ReportError("Conflicting session snapshots or labels. Choose one snapshot per session.")
            continue
        sessions[key] = (scope, session)
        groups[scope].append(session)
        for message, request in session["aliases"].items():
            if aliases.setdefault((provider, message), request) != request:
                raise ReportError("Conflicting provider message IDs.")
    # A paired Claude request ID in a later file can also identify an earlier
    # record that carried only its message ID. Resolve before summing any file.
    for scope, session in sessions.values():
        provider = scope[1]
        for record in session["records"]:
            message = record["id"]
            canonical = aliases.get((provider, message), message)
            if canonical != message:
                record = dict(record, id=canonical)
            identity = (provider, canonical)
            if identity in seen and seen[identity] != (scope, record):
                raise ReportError("Conflicting provider records or task labels.")
            seen[identity] = (scope, record)
    records = defaultdict(list)
    for scope, record in seen.values():
        records[scope].append(record)
    rows = []
    for scope, sources in sorted(groups.items(), key=lambda item: tuple(k or "" for k in item[0])):
        task, provider, role = scope
        rows.append({"task": task, "provider": provider, "role": role,
                     **measures(sources, records[scope])})
    total = measures([s for _, s in sessions.values()], [r for _, r in seen.values()])
    return rows, total


def measures(sources, records):
    coverage = Counter()
    metered = 0
    for source in sources:
        fields = {key for r in source["records"] for key in r}
        coverage.update(fields)
        metered += any("input_tokens" in r and "output_tokens" in r for r in source["records"])
    result = {"sessions": len(sources), "metered_sessions": metered,
              "partial_sessions": sum(s["partial"] for s in sources),
              "sessions_with_counter": {key: coverage[key] for key in COUNTERS}}
    for key in COUNTERS:
        values = [record[key] for record in records if key in record]
        result[key] = sum(values) if values else None
    blocks = Counter((digest, size) for record in records for digest, size in record.get("contexts", ()))
    result["context_blocks"] = sum(blocks.values()) if blocks else None
    result["repeated_context_bytes"] = (
        sum((count - 1) * size for (_, size), count in blocks.items()) if blocks else None)
    result.update(times(*([r[k] for r in records if k in r] for k in ("elapsed", "active", "wait"))))
    return result


def report(args):
    if args.task is not None and not TASK.fullmatch(args.task):
        raise ReportError("Invalid task ID.")
    project, paths = workspace(args.config)
    tasks, links, task_state = scheduler(paths.get("scheduler"))
    counts, chat_state = messages(paths.get("messages"), links)
    meters, total = session_rows(args.session, Path(project["root"]), tasks, args.task)
    identifiers = set(tasks) | set(counts) | {row["task"] for row in meters}
    if args.task:
        if args.task not in identifiers:
            raise ReportError("No records found for this task.")
        identifiers = {args.task}
    activity = []
    for tid in sorted(identifiers, key=lambda t: t or ""):
        info = tasks.get(tid, {})
        sent = counts.get(tid, Counter())
        available = chat_state == "retained" or bool(sent)
        activity.append({"task": tid, "review_requests": info.get("review_requests"),
                         "review_verdicts": info.get("review_verdicts"),
                         "messages": sum(sent.values()) if available else None,
                         **{k: sent[k] if available else None for k in DELIVERIES},
                         **times(*(info.get(k, []) for k in ("elapsed", "active", "wait")))})
    counts_total = {}
    for field in ("review_requests", "review_verdicts", "messages", *DELIVERIES):
        values = [row[field] for row in activity if row[field] is not None]
        counts_total[field] = sum(values) if values else None
    return {"project": project["id"], "task_filter": args.task,
            "coverage": {"scheduler": task_state, "chat": chat_state,
                         "session_labels": "explicit" if meters else "none"},
            "tasks": activity, "counts": counts_total, "sessions": meters, "observed": total}


def render(data):
    coverage, total = data["coverage"], data["observed"]
    print(f"Project {data['project']}   Scheduler {coverage['scheduler']}   Chat {coverage['chat']}   "
          f"Metered sessions {total['metered_sessions']}/{total['sessions']}   "
          f"Partial sessions {total['partial_sessions']}")
    print("Observed records only. ? means unknown. Chat retains a rolling log. Times in seconds.")

    def table(header, fields, rows):
        def cell(row, key):
            if row.get(key) is None:
                return "?"
            some = key in COUNTERS and row["sessions_with_counter"][key] < row["sessions"]
            return str(row[key]) + ("*" if some else "")

        lines = [header.split()]
        for row in rows:
            lines.append([cell(row, key) for key in fields.split()])
        widths = [max(map(len, items)) for items in zip(*lines)]
        for line in lines:
            print("  ".join(v.ljust(n) for v, n in zip(line, widths)).rstrip())

    spans = "elapsed_seconds active_seconds wait_seconds unknown_seconds"
    tasks = data["tasks"]
    if len(tasks) > 12:
        print(f"Showing 12 of {len(tasks)} rows by task ID. Use --json for all rows or --task ID for one.")
        tasks = sorted(tasks, key=lambda r: (r["task"] is None, r["task"] or ""), reverse=True)[:12]
    if len(data["tasks"]) > 1:
        tasks = [*tasks, dict(data["counts"], task="ALL")]
    table("TASK  REQUESTS  VERDICTS  MESSAGES  LIVE  QUEUED  UNSUBMITTED  ELAPSED  ACTIVE  WAIT  UNKNOWN",
          "task review_requests review_verdicts messages live queued unsubmitted " + spans, tasks)
    if not data["sessions"]:
        print("Provider usage unknown. Supply a dedicated transcript with --session PROVIDER ROLE TASK FILE.")
        return
    print("Session labels are supplied. Input includes cache reads and writes. Turn time is separate from task time.")
    print("* marks a subtotal from only some selected sessions.")
    table("TASK  PROVIDER  ROLE  INPUT  CACHED  WRITTEN  OUTPUT  AGENTS  TOOLS  REPEAT_BYTES  ELAPSED  ACTIVE  WAIT  UNKNOWN",
          "task provider role " + " ".join(COUNTERS) + " repeated_context_bytes " + spans,
          [*data["sessions"], dict(total, task="ALL", provider="ALL", role="ALL")])


def main():
    parser = argparse.ArgumentParser(prog="workspace usage", description=__doc__, allow_abbrev=False)
    parser.add_argument("--config", metavar="PATH")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--task", metavar="ID", help="limit to one recorded task")
    parser.add_argument("--session", nargs=4, action="append", default=[],
                        metavar=("PROVIDER", "ROLE", "TASK", "FILE"),
                        help="dedicated codex or claude JSONL session, repeatable. Use - for unknown role or task")
    args = parser.parse_args()
    try:
        data = report(args)
        if args.json:
            print(json.dumps(data, allow_nan=False))
        else:
            render(data)
    except ReportError as error:
        sys.exit(f"ERROR: {error}")
    except (OSError, ValueError, TypeError, KeyError, RecursionError, OverflowError, subprocess.SubprocessError):
        sys.exit("ERROR: Cannot read workspace usage safely.")


if __name__ == "__main__":
    main()
