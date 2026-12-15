---
name: pane-health
description: "Diagnose stuck or unreachable tmux panes on request or when delivery is uncertain. Check liveness, unsubmitted input, backlog and send locks."
---

# Pane Health

Skip routine health checks for sends, replies and dispatches. A queued receipt alone needs no follow-up. When troubleshooting delivery, check only the affected pane.

Resolve `PLUGIN_ROOT` from this selected skill's installed source path: it is
the directory two levels above this `SKILL.md`. Use that absolute path; never
infer it from cwd or hardcode a marketplace cache version.

Parse an optional pane name (check one pane) or `--all` (every session); no arguments checks the current session.

Run:

```bash
bash "$PLUGIN_ROOT/scripts/pane-health.sh" [name] [--all]
```

Present the tab-separated output as a table: Name, Pane, Status, Command, Location, Backlog, Send-Lock.
If the script returns non-zero, relay its error rather than reporting an empty
or healthy fleet. If it reports that a sandbox denied the tmux socket, rerun
the whole script escalated/approved.
Flag a `Location` that differs from the intended repository or worktree.
`DEAD` means the pane's process exited — sends to it will queue forever. The user should restart it or remove the pane.
`DUPLICATE` means two panes share a name — rename one with `$session-chat:whoami <name>` in that pane.
`UNSUBMITTED` means a message is still in the input line. If still blocked on staged input, ask the user to verify the text and press Enter once if it matches. Do not resend the queued copy.
Backlog `ready/total` shows messages waiting for the next turn. A nonempty queue alone does not mean the pane is stuck.
`STALE(pid)` means the recorded PID is no longer live. A subsequent send can reclaim a lock with a recorded dead PID. `STALE(?)` means the PID is missing or unreadable and leaves ownership unresolved.
