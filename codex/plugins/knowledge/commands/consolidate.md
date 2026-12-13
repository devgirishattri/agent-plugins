---
description: "Review memory candidates, session learnings or a named source. Apply only approved changes. User-run only."
argument-hint: "[--store <path>] [learnings or named source]"
---

## Instructions

1. Resolve `PLUGIN_ROOT` from this command resource's installed absolute source path: its parent is `<plugin-root>/commands`, so go up one directory. Never derive it from the project working directory or hardcode a marketplace cache version.
2. Read `<PLUGIN_ROOT>/skills/consolidate/SKILL.md` in full with the file-reading tool.
3. Use the skill's ordinary review and approval process for inbox items or session learnings. Respect an explicit `--store <path>`.
4. For an explicit source transfer or a later request to retire its source, use the skill's `references/transfer.md`. A transfer never authorizes deletion. Stop on a failed health check, role refusal or conflict.

## User Request

$ARGUMENTS
