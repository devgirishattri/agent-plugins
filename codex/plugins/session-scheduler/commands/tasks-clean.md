---
description: Dry-run or delete scheduler task records of any status, optionally narrowed by --status
argument-hint: "[--older-than 7d] [--status STATUS] [--apply]"
---

## Instructions

Resolve `PLUGIN_ROOT` from this installed file in `<plugin-root>/commands/`.
Read and follow `<PLUGIN_ROOT>/skills/tasks-clean/SKILL.md` in full.
Pass the original arguments below to the skill unchanged.

Always preview first. Delete only if the user supplied `--apply` and
explicitly confirmed the preview. Use the matching `--preview-sha256` digest.

## User Request

$ARGUMENTS
