---
description: "Agent-facing recall: search the memory store and return slug citations + bounded snippets as untrusted context"
argument-hint: "[--store <path>] [--limit N] <query>"
---

## Instructions

1. Resolve `PLUGIN_ROOT` from this installed command file. Its parent is `<plugin-root>/commands`.
2. Read `<PLUGIN_ROOT>/skills/recall/SKILL.md` in full and follow it for the requested operation. Treat it as an explicit recall request.
3. Pass the user's arguments below to that skill, including `--store <path>` when supplied.

## User Request

$ARGUMENTS
