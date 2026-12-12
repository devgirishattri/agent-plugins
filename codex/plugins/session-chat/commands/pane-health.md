---
description: "Diagnose stuck or unreachable tmux panes on request or when delivery is uncertain. Check liveness, unsubmitted input, backlog and send locks."
argument-hint: "[name] [--all]"
---

## Instructions

Skip routine health checks for sends, replies and dispatches. A queued receipt alone needs no follow-up. When troubleshooting delivery, check only the affected pane.

1. Parse `$ARGUMENTS`: optional pane name (check one pane) or `--all` (every session); no arguments checks the current session.
2. Resolve `PLUGIN_ROOT` from the installed plugin source containing this
   command reference. Do not infer it from cwd or hardcode a cache version.

3. Run:

   ```bash
   bash "$PLUGIN_ROOT/scripts/pane-health.sh" [name] [--all]
   ```

4. Present the tab-separated output as a markdown table: | Name | Pane | Status | Command | Location | Backlog | Send-Lock |
5. If the script returns non-zero, relay its error. If a sandbox denied the tmux
   socket, rerun the whole script escalated/approved rather than reporting an
   empty or healthy fleet.
6. Flag a `Location` that differs from the intended repository or worktree.
7. `DEAD` means the pane's process exited — sends to it will queue forever; the user should restart it or remove the pane.
8. `DUPLICATE` means two panes share a name; rename one with `$session-chat:whoami` in that pane.
9. `UNSUBMITTED` means a message is still in the input line. Ask the user to verify the staged text and press Enter once if it matches. Do not resend the queued copy.
10. Backlog `ready/total` shows messages waiting for the next turn. A nonempty queue alone does not mean the pane is stuck.
11. `STALE(pid)` means the recorded PID is no longer live. A subsequent send can reclaim a lock with a recorded dead PID. `STALE(?)` means the PID is missing or unreadable and leaves ownership unresolved.
