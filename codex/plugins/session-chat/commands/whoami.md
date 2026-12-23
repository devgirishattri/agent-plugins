---
description: Show or set this session's tmux pane name for messaging
argument-hint: "[name]"
---

## Instructions

1. Resolve `PLUGIN_ROOT` from the installed plugin source containing this
   command reference. Do not infer it from cwd or hardcode a cache version.

2. Run this to read the current pane name:

   ```bash
   bash "$PLUGIN_ROOT/scripts/get-my-name.sh"
   ```

3. If a current name is shown and `$ARGUMENTS` is empty, report: `This pane is named **<name>**. Other sessions can reach you via $session-chat:send <name> <message>.`
4. If `SESSION_CHAT_PANE_NAME` is set and differs from the new name, do not rename.
   Messaging and task updates refuse a pane whose tmux name differs from that value.
   Tell the user to change the name in the launch configuration and restart the pane.
   Otherwise, if `$ARGUMENTS` is provided, validate that it only contains letters, numbers, hyphens, and underscores, then run:

   ```bash
   bash -lc 'source "$0/scripts/lib.sh" && set_pane_name "$TMUX_PANE" "$1"' "$PLUGIN_ROOT" "<name>"
   ```

5. Report: `Pane renamed to **<name>**.`
6. If the script returns non-zero, relay its error. If a sandbox denied the tmux
   socket, rerun the whole script escalated/approved; do not treat blank output
   as an unnamed pane.
7. If both current name and `$ARGUMENTS` are empty after a successful query,
   report: `No name set. Use $session-chat:whoami <name> to set one.`
