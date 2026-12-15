---
description: Reconcile drifted tmux state against config; recommended preview-first path for adopting unmanaged panes
argument-hint: "[TARGET|all] [--config PATH] [--apply] [--adopt --confirmed]"
---

## Instructions

1. Resolve `PLUGIN_ROOT` from this installed command file. Its parent is `<plugin-root>/commands`.
2. Read `<PLUGIN_ROOT>/skills/workspace-reconcile/SKILL.md` in full and follow it for the requested operation.
3. Pass the user's arguments below to that skill. If there are none, run its command with `ARGUMENTS` set to an empty string.
4. A dry run prints that `--apply` is required to act. Applying also validates
   the config. `workspace-start --adopt --confirmed` is the direct lifecycle
   alternative; use reconcile when you want a separate mutation-free preview
   before apply.

## User Request

$ARGUMENTS
