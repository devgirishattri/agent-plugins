---
description: Independently verify documentation accuracy against the codebase and run the validation scripts (report-only, no edits)
argument-hint: "[doc file or docs directory to review]"
---

## Instructions

1. Resolve `PLUGIN_ROOT` from this command resource's absolute source path: its parent is `<plugin-root>/commands`, so go up one directory. Never derive it from the project working directory or embed a cache version.

2. Read the skill instructions at `$PLUGIN_ROOT/skills/docs-review/SKILL.md` in full and follow them.
3. Delegate the skill's worker process to a fresh read-only subagent with isolated/no inherited conversation context when supported. Give it only the target, absolute `PLUGIN_ROOT`, and worker instructions; explicitly identify it as the independent worker so it does not delegate again, wait for it, and relay its report. If and only if subagent delegation is unavailable in this runtime, perform the worker process directly and disclose that the fallback was not independent.

## User Request

Target: `$ARGUMENTS`
