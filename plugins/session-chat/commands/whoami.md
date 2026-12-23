---
description: Show or set this session's tmux pane name for messaging
argument-hint: "[name]"
allowed-tools: Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/get-my-name.sh" *)
---

## Current Name

!`bash "${CLAUDE_PLUGIN_ROOT}/scripts/get-my-name.sh"`

## Instructions

Lead with the result. Add text only for errors or the follow-ups below. Run the action directly and report only the result.

1. If the Current Name output above is an `ERROR:` line (e.g. the tmux socket was denied with `Operation not permitted`), do NOT report "No name set". The query was blocked, not empty. Surface the error verbatim, including its escalated/approved retry hint. Then stop.

2. If a current name is shown above (non-empty) and $ARGUMENTS is empty:
   - Report: "This pane is named '**<name>**'. Other sessions can reach you via `/send <name> <message>`."

3. If $ARGUMENTS is provided, set a new name:
   - Validate: only alphanumeric, hyphens, underscores allowed
   - If `SESSION_CHAT_PANE_NAME` is set and differs from the new name, do not rename. Messaging and task updates refuse a pane whose tmux name differs from that value. Tell the user to change the name in the launch configuration and restart the pane.
   - Run: `bash -c 'source ${CLAUDE_PLUGIN_ROOT}/scripts/lib.sh && set_pane_name "$TMUX_PANE" "<name>"'`
   - Report: "Pane renamed to '**<name>**'."
   - If that command instead prints an `ERROR:` about the tmux socket being denied, surface the error verbatim with its retry hint. Do not claim the rename succeeded.

4. If both current name and $ARGUMENTS are empty:
   - Report: "No name set. Use `/whoami <name>` to set one."
