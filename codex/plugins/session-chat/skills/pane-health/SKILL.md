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

Present the tab-separated output as a table: Name, Pane, Status, Command, Location, Backlog, Send-Lock, Wake-ID.
If the script returns non-zero, relay its error rather than reporting an empty
or healthy fleet. If it reports that a sandbox denied the tmux socket, rerun
the whole script escalated/approved.
Flag a `Location` that differs from the intended repository or worktree.
`DEAD` means the pane exited. Reconcile pending work before assigning a replacement.
`DUPLICATE` means two panes share a name — rename one with `$session-chat:whoami <name>` in that pane.
`UNSUBMITTED`, `PARTIAL`, `DRAFT` and `PLACEHOLDER` indicate occupied or ambiguous input. Leave it untouched. Never press Enter or resend. A draft containing only spaces can look empty when the cursor is at Home.
`SETUP` and `TRUST` need user attention. Never accept a dialog. `HIDDEN` means copy mode or a pane behind a zoomed pane. `HIDDEN`, `BUSY`, `MOVING`, `SYNCHRONIZED` and `UNKNOWN` block input. `UNKNOWN` can also mean that `python3` is missing.
For `UNCERTAIN` or a Wake-ID, check [delivery history](../send/references/delivery.md). The original sender can confirm a clear composer. After that sender retires, the exact recipient can also use `--confirm-clear` on that ID after verifying empty input. This sends no keys and leaves receipt unchanged.
Backlog `ready/total` counts time-eligible rows, including held requests. `ok(backlog)` does not establish receipt. Messages for an earlier pane with the same name are not included. A line below the table gives their number.
`STALE(pid)` means the recorded PID is no longer live. A subsequent send can reclaim a lock with a recorded dead PID. `STALE(?)` means the PID is missing or unreadable and leaves ownership unresolved.
