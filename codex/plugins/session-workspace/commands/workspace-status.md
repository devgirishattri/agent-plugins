---
description: Show current session-workspace lifecycle state
argument-hint: "[TARGET|all] [--config PATH] [--json] [--pane NAME...]"
---

## Instructions

1. Resolve `PLUGIN_ROOT` from this installed command file. Its parent is `<plugin-root>/commands`.
2. Read `<PLUGIN_ROOT>/skills/workspace-status/SKILL.md` in full and follow it for the requested operation.
3. Pass the user's arguments below to that skill. If there are none, run its command with `ARGUMENTS` set to an empty string.
4. `running=yes|no` means healthy and launched. A pane with `idle_stop_minutes`
   adds an `idle stop:` line (watcher state, what it observes such as
   `connections` or `connections+output`, client count, time until it stops)
   and, after a stop, a `last stop:` line with the time and reason.
5. `unknown` health means that a tmux listing failed. Do not report such a pane
   as not running.

## User Request

$ARGUMENTS
