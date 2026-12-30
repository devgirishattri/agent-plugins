#!/usr/bin/env python3
"""Readiness and busy checks for on-demand worker panes (Python 3.9).

`workspace start SESSION --pane NAME` runs `ready` for each selected agent
pane, so the command returns only once the agent can take a message.
`workspace stop SESSION --pane NAME --confirmed` runs `busy` first, so a
worker is never closed in the middle of its work. Both only read: tmux's
visible screen, the scheduler's task files and the session-chat inbox queues.

ready --pane-id ID [--timeout SECONDS] [--interval SECONDS]
    Exit 0 once the pane's last prompt line has been an agent input line on
    every check for a settle window: Codex draws `›` at column 0, Claude Code
    `❯` (older versions `│ >` inside a box, or `>` under a rule). A numbered
    choice, setup or trust prompt, active turn, draft, or unknown screen
    restarts the window. The window is
    SESSION_WORKSPACE_AGENT_READY_SETTLE_MS milliseconds (default 1500; 0
    accepts the first input line). The check that completes the window must
    finish within --timeout, so a timeout shorter than the window never
    reports ready; with 0 the first input line is ready whenever it is seen.
    Exit 1 on timeout, 2 when the pane is gone or its process exited, 64
    when the settle variable is not a number of milliseconds, 0 or more.

status --pane-id ID
    Print a payload-free snapshot of agent input readiness. A visible prompt
    alone gives no authority to type and provides no evidence of receipt.

busy --pane-id ID --pane NAME [--tasks-dir DIR] [--queue FILE]...
    Print one line per reason the worker is busy and exit 1, or exit 0:
    a scheduler task assigned to it that is still `assigned`, a task it
    reviews that is in `review`, unread rows in its session-chat inbox
    queue, a running turn, or a screen that cannot confirm idle input.

leftover --pane NAME --owner OWNER [--tasks-dir DIR] [--queue FILE]...
    Print one line per piece of unfinished work under NAME that another
    owner left, as `<reason><TAB><that owner>`, and exit 1, or exit 0: a task
    assigned to NAME (still `assigned`) or reviewed by NAME (still `review`)
    whose assigner is not OWNER, or unread inbox rows from a sender that is not
    OWNER. `workspace start --checkout` reads this before it hands a pane name
    to a new owner. It reads the same files as `busy`, with the same checks.
"""
import argparse
import json
import math
import os
import re
import stat
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True  # Installed files must stay as released.
import composer

TURN_RE = re.compile(r"esc to interrupt", re.IGNORECASE)


def tmux_argv(*args):
    """tmux ARGS, pinned (-N -S) to the server the calling engine verb bound
    (SESSION_WORKSPACE_TMUX_SOCKET, lib.sh). Request UTF-8 in both cases."""
    sock = os.environ.get('SESSION_WORKSPACE_TMUX_SOCKET')
    # A headless client in the C locale otherwise sees underscores for
    # both the state delimiter and the provider's input prompt.
    return ['tmux', '-N', '-S', sock, '-u', *args] if sock else ['tmux', '-u', *args]


def tmux(*args):
    # Match lib.sh. The client gets the bound socket via -S only.
    client_env = os.environ.copy()
    client_env.pop("SESSION_WORKSPACE_TMUX_SOCKET", None)
    try:
        run = subprocess.run(tmux_argv(*args), env=client_env, capture_output=True, text=True, timeout=10)
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        return None
    return run.stdout if run.returncode == 0 else None


def pane_state(pane_id):
    """'live', 'dead', 'gone' or, when tmux did not answer, 'unknown'."""
    out = tmux("display-message", "-p", "-t", pane_id, "#{pane_id}\t#{pane_dead}")
    if out is None:
        return "unknown"
    if not out.strip():
        return "gone"
    parts = out.strip().split("\t")
    if parts[0] != pane_id:
        return "gone"
    return "dead" if len(parts) > 1 and parts[1] == "1" else "live"


def screen(pane_id):
    # Older tmux may lack -T. Always require -N to preserve typed spaces.
    capture = tmux("capture-pane", "-p", "-N", "-T", "-e", "-t", pane_id)
    if capture is None:
        capture = tmux("capture-pane", "-p", "-N", "-e", "-t", pane_id)
    return capture or ""


def input_state(pane_id):
    """Read the cursor's row, including in an unselected window."""
    query = ("display-message", "-p", "-t", pane_id,
             "#{pane_id} #{pane_pid} #{pane_dead} #{pane_in_mode} #{cursor_x} #{cursor_y} "
             "#{pane_width} #{pane_height} #{window_zoomed_flag} #{pane_active} #{pane_synchronized}")
    before = tmux(*query)
    fields = before.split() if before else []
    if (len(fields) != 11 or fields[0] != pane_id or not all(v.isdecimal() for v in fields[1:])
            or fields[2:4] != ["0", "0"] or fields[10] != "0"
            or fields[8:10] not in (["0", "0"], ["0", "1"], ["1", "1"])):
        return "unknown"
    x, y, width, height = map(int, fields[4:8])
    text = screen(pane_id)
    state, _, _, kind = composer.classify(text, width, height, x, y)
    if state == "EMPTY":
        # A draft at Home can replace a hint without moving the cursor.
        # Preserve the single-poll contract for plain legacy input lines.
        if (kind == "rules" or "\033" in text) and screen(pane_id) != text:
            return "draft"
        if tmux(*query) != before or width < 26:
            return "unknown"
        return "ready"
    if state in ("UNSUBMITTED", "PARTIAL", "PLACEHOLDER"):
        return "draft"
    return state.lower()


SETTLE_ENV = "SESSION_WORKSPACE_AGENT_READY_SETTLE_MS"


def settle_seconds():
    """The settle window in seconds, or None when the variable is not a finite number >= 0."""
    raw = os.environ.get(SETTLE_ENV) or "1500"  # unset or empty -> default
    try:
        value = float(raw)
    except ValueError:
        return None
    if not math.isfinite(value) or value < 0:
        return None
    return value / 1000.0


def cmd_ready(opts):
    settle = settle_seconds()
    if settle is None:
        print("%s must be a number of milliseconds, 0 or more" % SETTLE_ENV, file=sys.stderr)
        return 64
    deadline = time.monotonic() + opts.timeout
    stable_since = None
    while True:
        state = pane_state(opts.pane_id)
        if state != "live":
            print("pane %s %s before its agent was ready" % (opts.pane_id, "exited" if state == "dead" else "closed"))
            return 2
        readiness = input_state(opts.pane_id)
        now = time.monotonic()
        if readiness == "ready":
            if stable_since is None:
                stable_since = now
            # The check that completes the window must itself finish within the
            # timeout. 0 keeps the rule from before the window existed: the
            # first input line is ready whenever it is seen.
            if settle == 0 or (now - stable_since >= settle and now <= deadline):
                return 0
        else:
            stable_since = None
        if now >= deadline:
            if readiness in ("trust", "setup"):
                print(f"the agent is showing a choice, not its input line ({readiness} prompt). Leave it to the user.")
            elif readiness == "draft":
                print("the agent has input or a draft on screen. Leave it untouched.")
            elif readiness == "busy":
                print("the agent is busy with a turn")
            elif readiness == "ready":
                print("the agent's input line had not stayed on screen for %gms when the %gs wait ended" % (settle * 1000, opts.timeout))
            else:
                print("no agent input line on screen after %gs" % opts.timeout)
            return 1
        wait = min(opts.interval, deadline - now)
        if stable_since is not None:
            wait = min(wait, stable_since + settle - now)
        time.sleep(max(wait, 0.0))


def safe_regular(path):
    try:
        info = path.lstat()
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode)


def cmd_busy(opts):
    reasons = []
    if opts.tasks_dir:
        tasks = Path(opts.tasks_dir)
        if tasks.is_dir() and not tasks.is_symlink():
            for entry in sorted(tasks.glob("*.json")):
                if not safe_regular(entry):
                    continue
                try:
                    task = json.loads(entry.read_text())
                except (OSError, ValueError):
                    continue
                if not isinstance(task, dict):
                    continue
                status = task.get("status")
                task_id = str(task.get("id") or entry.stem)
                if task.get("assignee") == opts.pane and status == "assigned":
                    reasons.append("task %s is assigned to it and not finished" % task_id)
                elif task.get("reviewer") == opts.pane and status == "review":
                    reasons.append("task %s is waiting for its review" % task_id)
    for queue in opts.queue or []:
        path = Path(queue)
        if not safe_regular(path):
            continue
        try:
            rows = [line for line in path.read_text().splitlines() if line.strip()]
        except OSError:
            continue
        if rows:
            reasons.append("%d unread message(s) in %s" % (len(rows), path))
    state = pane_state(opts.pane_id)
    shown = tmux("capture-pane", "-p", "-t", opts.pane_id) if state == "live" else ""
    if state in ("unknown", "gone") or shown is None:
        reasons.append("tmux did not answer, so it is unknown whether a turn is running")
    elif TURN_RE.search(shown):
        reasons.append("a turn is running (its screen shows \"esc to interrupt\")")
    elif state == "live":
        # Copy mode, a zoomed sibling or a failed cursor query can hide a
        # running turn. Require positive evidence before closing a live pane.
        readiness = input_state(opts.pane_id)
        if readiness == "busy":
            reasons.append("a turn is running (the agent is busy)")
        elif readiness != "ready":
            reasons.append("cannot confirm idle input (%s), so it is unknown whether a turn is running" % readiness)
    for reason in reasons:
        print(reason)
    return 1 if reasons else 0


def cmd_leftover(opts):
    lines = []
    if opts.tasks_dir:
        tasks = Path(opts.tasks_dir)
        if tasks.is_dir() and not tasks.is_symlink():
            for entry in sorted(tasks.glob("*.json")):
                if not safe_regular(entry):
                    continue
                try:
                    task = json.loads(entry.read_text())
                except (OSError, ValueError):
                    continue
                if not isinstance(task, dict):
                    continue
                assigner = task.get("assigner")
                assigner = assigner if isinstance(assigner, str) and assigner else "unknown"
                if assigner == opts.owner:
                    continue
                status = task.get("status")
                task_id = str(task.get("id") or entry.stem)
                if task.get("assignee") == opts.pane and status == "assigned":
                    lines.append("task %s was assigned to it by %s and is not finished\t%s" % (task_id, assigner, assigner))
                elif task.get("reviewer") == opts.pane and status == "review":
                    lines.append("task %s from %s is waiting for its review\t%s" % (task_id, assigner, assigner))
    for queue in opts.queue or []:
        path = Path(queue)
        if not safe_regular(path):
            continue
        try:
            rows = [line for line in path.read_text().splitlines() if line.strip()]
        except OSError:
            continue
        senders = {}
        for row in rows:
            cols = row.split("\t")
            sender = cols[2] if len(cols) > 2 and cols[2] else "unknown"
            if sender != opts.owner:
                senders[sender] = senders.get(sender, 0) + 1
        for sender in sorted(senders):
            lines.append("%d unread message(s) from %s in %s\t%s" % (senders[sender], sender, path, sender))
    for line in lines:
        print(line)
    return 1 if lines else 0


def main(argv):
    parser = argparse.ArgumentParser(prog="agent-pane.py")
    sub = parser.add_subparsers(dest="command", required=True)
    ready = sub.add_parser("ready")
    ready.add_argument("--pane-id", required=True)
    ready.add_argument("--timeout", type=float, default=float(os.environ.get("SESSION_WORKSPACE_AGENT_READY_TIMEOUT", "120")))
    ready.add_argument("--interval", type=float, default=0.5)
    status = sub.add_parser("status")
    status.add_argument("--pane-id", required=True)
    busy = sub.add_parser("busy")
    busy.add_argument("--pane-id", required=True)
    busy.add_argument("--pane", required=True)
    busy.add_argument("--tasks-dir")
    busy.add_argument("--queue", action="append")
    leftover = sub.add_parser("leftover")
    leftover.add_argument("--pane", required=True)
    leftover.add_argument("--owner", required=True)
    leftover.add_argument("--tasks-dir")
    leftover.add_argument("--queue", action="append")
    opts = parser.parse_args(argv)
    if opts.command == "leftover":
        return cmd_leftover(opts)
    if not re.fullmatch(r"%[0-9]+", opts.pane_id):
        print("--pane-id must be a tmux pane id such as %12", file=sys.stderr)
        return 64
    if opts.command == "status":
        print(input_state(opts.pane_id) if pane_state(opts.pane_id) == "live" else "unknown")
        return 0
    return cmd_ready(opts) if opts.command == "ready" else cmd_busy(opts)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
