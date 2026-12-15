---
description: "Diagnose project knowledge stores or check the local file and commit evidence in one saved handoff. Read only."
argument-hint: "[--store <path>] | --verify <name> --repository-id <id> [--repo <path>] [--json]"
---

## Instructions

1. Resolve `PLUGIN_ROOT` from this installed command file. Its parent is `<plugin-root>/commands`.
2. Read `<PLUGIN_ROOT>/skills/doctor/SKILL.md` in full and follow it. Use its handoff verification mode, store health check, exit codes and report rules.
3. Pass the user's arguments below to that skill, including `--store <path>` or `--verify <name> --repository-id <id>` when supplied.

## User Request

$ARGUMENTS
