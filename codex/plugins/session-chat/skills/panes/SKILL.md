---
name: panes
description: "List named tmux panes or find a live messaging target in one or all tmux sessions."
---

# Panes

For recent or archived Codex conversations, use `$session-manager:session-list`.
For tmux recipients, return the pane table or the shortest actionable error.

Resolve `PLUGIN_ROOT` from this selected skill's installed source path: it is
the directory two levels above this `SKILL.md`. Use that absolute path; never
infer it from cwd or hardcode a marketplace cache version.

Run:

```bash
bash "$PLUGIN_ROOT/scripts/list-panes.sh"
```

By default, list named panes in the current tmux session only. If the user passes `all` or explicitly asks for all tmux sessions, pass `all` to the script.

Present tab-separated output as:

```text
| Name | Pane | Command | Location |
```

If the script returns non-zero, relay its error and do not interpret blank
output as an empty pane list. If it reports that a sandbox denied the tmux
socket, rerun the whole script escalated/approved. If the command says tmux is
required or not active, explain that this action must run inside tmux. Only a
successful empty result means no named panes were found; then suggest
`$session-chat:whoami <name>`. If panes are listed, mention that
`$session-chat:send <name> <message>` can message a pane. Mention
`$session-chat:panes all` only when the user needs panes from every tmux
session.
