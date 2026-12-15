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

| Name | Pane | Status | Command | Location | Backlog | Send-Lock |

Rules:
- If the output is an `ERROR:` line (e.g. the tmux socket was denied with `Operation not permitted`), do NOT report "no named panes". Surface the error verbatim, including its escalated/approved retry hint. The user must know that the health check was blocked, not clean.
- `DEAD` means the pane's process exited. Sends to it queue forever. The user should restart the pane or remove it.
- `DUPLICATE` means two panes share a name and neither is reachable. Rename one via `/whoami` in that pane.
- `UNSUBMITTED` means a message is still in the input line. If still blocked on staged input, ask the user to verify the text and press Enter once if it matches. Do not resend the queued copy.
- Flag a `Location` that differs from the intended repository or worktree.
- Backlog `ready/total` shows messages waiting for the next turn. A nonempty queue alone does not mean the pane is stuck.
- `STALE(pid)` means the recorded PID is no longer live. A subsequent send can reclaim a lock with a recorded dead PID. `STALE(?)` means the PID is missing or unreadable and leaves ownership unresolved.
- With no arguments, the check covers the current session. Pass a name to check one pane. Pass `--all` for every session.
