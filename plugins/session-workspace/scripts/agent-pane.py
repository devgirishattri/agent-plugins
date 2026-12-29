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
    queue, a turn running on its screen ("esc to interrupt"), or no answer
    from tmux about that screen.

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

MENU_RE = re.compile(r"\A\s*(?:›|❯)\s*\d+[.)]\s")
TURN_RE = re.compile(r"esc to interrupt", re.IGNORECASE)


def wrapped_marker(phrase):
    """A terminal may wrap between words or even inside a word."""
    return r"\s+".join(r"\s*".join(word) for word in phrase.split()) + r"\b"


INPUT_TURN_RE = re.compile(wrapped_marker("esc to interrupt") + "|" + wrapped_marker("esc to stop"), re.IGNORECASE)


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
    # Older tmux may lack -T. Always require -N and preserve any padding
    # as possible user input, even when this blocks an idle pane.
    capture = tmux("capture-pane", "-p", "-N", "-T", "-e", "-t", pane_id)
    if capture is None:
        capture = tmux("capture-pane", "-p", "-N", "-e", "-t", pane_id)
    return capture or ""


# Only known, visibly dim suggestions at a stable insertion point count as
# empty. A suggestion after typed text, a normal draft containing the same
# words or an unrecognised terminal style remains user input.
SGR = re.compile(r"\x1b\[[0-9;:]*m")
HINT = re.compile(r'› (?:Explain this codebase|Ask anything|Summarize recent commits|'
                  r'Implement \{feature\}|Find and fix a bug in @filename|Write tests for @filename)'
                  r'|❯ Try "[^"\x00-\x1f]+"')


def dim_hint(row):
    # A bold prompt glyph followed by a reset has no bearing on the hint.
    row = re.sub(r"^\x1b\[1m([›❯])\x1b\[0m ", r"\1 ", row)
    dim = reverse = False
    start = cells = 0
    for match in SGR.finditer(row + "\033[0m"):
        for _ in row[start:match.start()]:
            # The first character may be a reverse-video cursor cell.
            if cells >= 2 and not dim and not (cells == 2 and reverse):
                return False
            cells += 1
        start = match.end()
        # Do not interpret a color index as an intensity change.
        for code in match.group()[2:-1].split(";"):
            if code in ("0", ""):
                dim = reverse = False
            elif code == "2":
                dim = True
            elif code == "22":
                dim = False
            elif code == "7":
                reverse = True
            elif code == "27":
                reverse = False
            elif code not in ("39", "49"):
                return False
    return True


def stable_hint(pane_id, text, index):
    # A repaint, moved cursor, copy mode or a pane respawn invalidates the
    # observation. Take a second styled capture between two metadata reads.
    if not pane_id or not dim_hint(text.splitlines()[index]):
        return False
    query = ("display-message", "-p", "-t", pane_id,
             "#{pane_id} #{pane_pid} #{pane_dead} #{pane_in_mode} #{cursor_x} #{cursor_y}")
    before = tmux(*query)
    fields = before.split() if before else []
    return (len(fields) == 6 and fields[0] == pane_id and fields[1].isdigit()
            and fields[2:] == ["0", "0", "2", str(index)]
            and screen(pane_id) == text and tmux(*query) == before)


TITLE = r"^[^a-z0-9\n•]*(?:\d+[.)] *)?"
TRUST_RE = re.compile(TITLE + r"(?:(?:(?:do you|can you|please) )?trust "
                      r"(?:(?:this|these|plugins?|hooks?|folder|workspace|project|changes|settings|files|updated)\b|the .*\?)"
                      r"|plugin trust|trust\?|trust$)", re.IGNORECASE | re.MULTILINE)
SETUP_RE = re.compile(TITLE + r"(?:hooks? (?:settings|configuration|setup|review)|"
                      r"(?:review|enable|configure) hooks?|approval (?:needed|required)|"
                      r"permission request|press enter|enter to confirm)\b", re.IGNORECASE | re.MULTILINE)
CONTEXT = r"\d{1,3}% (?:context )?left"
DIRECTORY = r"(?:~/|/)[^\r\n]*|~"
MODES = ("⏵⏵ accept edits", "⏵⏵ bypass permissions", "⏵⏵ auto mode", "⏸ plan mode")
FOOTER_RE = re.compile(rf"(?:\? for shortcuts(?: +{CONTEXT})?|{CONTEXT}|"
                       r"[a-zA-Z0-9._-]+(?: (?:low|medium|high|xhigh))?(?: fast)? · "
                       rf"(?:{CONTEXT}(?: · (?:{DIRECTORY}))?|{DIRECTORY}))")


def footer_only(prompt, rows):
    """Require a separator before a known footer. Never skip arbitrary continuations."""
    boxed = prompt.startswith("│ >")
    if not rows:
        return not boxed
    if boxed:
        if not re.fullmatch("╰─+╯", rows[0].strip()):
            return False
    elif rows[0].strip(" ─"):
        return False
    footer = [row for row in rows[1:] if row.strip()]
    if not footer:
        return True
    if len(footer) == 1 and FOOTER_RE.fullmatch(footer[0].strip()):
        return True
    # A single custom Claude status line may precede the mode indicator
    # when the horizontal rule unambiguously closed the composer.
    if not prompt.startswith(("❯", ">")) or not re.fullmatch("─{3,}", rows[0].strip()):
        return False
    for mode in MODES:
        expected = mode + " on (shift+tab to cycle)"
        for n in (1, 2):
            if n <= len(footer) <= n + 1:
                parts = [row.strip() for row in footer[-n:]]
                # A line break may replace the space between words.
                if expected in ("".join(parts), " ".join(parts)):
                    return True
    return False


def input_state(text, pane_id=None):
    """Classify the current screen without printing any part of it."""
    lines = SGR.sub("", text).replace("\u00a0", " ").splitlines()
    # Submitted prompts are echoed above the composer. Include the title
    # nearby, ignoring older transcript blocks above the blank separator.
    index = next((i for i in reversed(range(len(lines))) if
                  lines[i].startswith(("›", "❯", "│ >")) or MENU_RE.match(lines[i])
                  or (lines[i].startswith(">") and i and lines[i-1].startswith("─"))), None)
    start = index or 0
    while start and lines[start-1].strip(" ─"):
        start -= 1
    active = "\n".join(lines[max(0, start - 2):])
    if TRUST_RE.search(active):
        return "trust"
    if SETUP_RE.search(active) or (index is not None and MENU_RE.match(lines[index])):
        return "setup"
    # Queued items and rules can separate the turn marker from the input.
    # A visible quoted marker can defer readiness, which is safe.
    if INPUT_TURN_RE.search("\n".join(lines)):
        return "busy"
    if index is None:
        return "unknown"
    line = lines[index]
    if not re.fullmatch(r"[›❯>] ?|│ > *│", line):
        if not (HINT.fullmatch(line) and stable_hint(pane_id, text, index)):
            return "draft"
    return "ready" if footer_only(line, lines[index + 1:]) else "draft"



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
        readiness = input_state(screen(opts.pane_id), opts.pane_id)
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
    if state == "unknown" or shown is None:
        reasons.append("tmux did not answer, so it is unknown whether a turn is running")
    elif TURN_RE.search(shown):
        reasons.append("a turn is running (its screen shows \"esc to interrupt\")")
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
        print(input_state(screen(opts.pane_id), opts.pane_id) if pane_state(opts.pane_id) == "live" else "unknown")
        return 0
    return cmd_ready(opts) if opts.command == "ready" else cmd_busy(opts)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
