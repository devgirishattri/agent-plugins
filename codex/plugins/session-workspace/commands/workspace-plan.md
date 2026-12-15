---
description: Dry-run plan for session-workspace session/pane lifecycle (mutates nothing)
argument-hint: "[TARGET|all] [--config PATH] [--json] [--running]"
---

## Instructions

1. Resolve `PLUGIN_ROOT` from this installed command file. Its parent is `<plugin-root>/commands`.
2. Read `<PLUGIN_ROOT>/skills/workspace-plan/SKILL.md` in full and follow it for the requested operation.
3. Pass the user's arguments below to that skill. If there are none, run its command with `ARGUMENTS` set to an empty string.
4. An executor/reviewer with `"launch": "on_demand"` is
   marked `(on demand: a full start leaves it down; start it with --pane)`. Its
   `--json` pane carries `"launch": "on_demand"` (every other pane `"always"`).

## User Request

$ARGUMENTS
