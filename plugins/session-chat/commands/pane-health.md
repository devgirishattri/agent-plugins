---
description: "Diagnose stuck or unreachable tmux panes on request or when delivery is uncertain. Check liveness, unsubmitted input, backlog and send locks."
argument-hint: "[name] [--all]"
allowed-tools: Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/pane-health.sh" *)
---

## Pane Health

!`bash "${CLAUDE_PLUGIN_ROOT}/scripts/pane-health.sh" $ARGUMENTS`

## Instructions

Skip routine health checks for sends, replies and dispatches. A queued receipt alone needs no follow-up. When troubleshooting delivery, check only the affected pane.

Lead with the result. Add text only for errors or the follow-ups below. Render the result directly.

Present the tab-separated data above as a markdown table:

| Name | Pane | Status | Command | Location | Backlog | Send-Lock | Wake-ID |

Rules:
- If the output is an `ERROR:` line (e.g. the tmux socket was denied with `Operation not permitted`), do NOT report "no named panes". Surface the error verbatim, including its escalated/approved retry hint. The user must know that the health check was blocked, not clean.
- `DEAD` means the pane exited. Reconcile pending work before assigning a replacement.
- `DUPLICATE` means two panes share a name and neither is reachable. Rename one via `/whoami` in that pane.
- `UNSUBMITTED`, `PARTIAL`, `DRAFT` and `PLACEHOLDER` indicate occupied or ambiguous input. Leave it untouched. Never press Enter or resend. A draft containing only spaces can look empty when the cursor is at Home.
- `SETUP` and `TRUST` need user attention. Never accept a dialog. `HIDDEN` means copy mode or a pane behind a zoomed pane. `HIDDEN`, `BUSY`, `MOVING`, `SYNCHRONIZED` and `UNKNOWN` block input. `UNKNOWN` can also mean that `python3` is missing.
- For `UNCERTAIN` or a Wake-ID, check [delivery history](../references/delivery.md). The original sender can confirm a clear composer. After that sender retires, the exact recipient can also use `--confirm-clear` on that ID after verifying empty input. This sends no keys and leaves receipt unchanged.
- Flag a `Location` that differs from the intended repository or worktree.
- Backlog `ready/total` counts time-eligible rows, including held requests. `ok(backlog)` does not establish receipt. Messages for an earlier pane with the same name are not included. A line below the table gives their number.
- `STALE(pid)` means the recorded PID is no longer live. A subsequent send can reclaim a lock with a recorded dead PID. `STALE(?)` means the PID is missing or unreadable and leaves ownership unresolved.
- With no arguments, the check covers the current session. Pass a name to check one pane. Pass `--all` for every session.
