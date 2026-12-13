---
description: "Review memory candidates, session learnings or a named source. Apply only approved changes. User-run only."
argument-hint: "[--store <path>] [learnings or named source]"
allowed-tools: Read, Write, Bash(bash:*)
disable-model-invocation: true
---

## Instructions

1. Read the skill instructions at `${CLAUDE_PLUGIN_ROOT}/skills/consolidate/SKILL.md` with the Read tool.
2. Use the skill's ordinary review and approval process for inbox items or session learnings. Respect an explicit `--store <path>`.
3. For an explicit source transfer or a later request to retire its source, use the skill's `references/transfer.md`. A transfer never authorizes deletion. Stop on a failed health check, role refusal or conflict.

## User Request

$ARGUMENTS
