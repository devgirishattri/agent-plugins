---
description: Generate a session context summary — what you worked on, decisions made, where you left off
argument-hint: "[snapshot-name] [--handoff] [--expires <UTC-ISO>]"
---

## Instructions

1. Resolve `PLUGIN_ROOT` from this installed command file. Its parent is `<plugin-root>/commands`.
2. Read `<PLUGIN_ROOT>/skills/context-generate/SKILL.md` in full and follow it. Use its handoff flags, name rules, summary sections, handoff data, save helper, exit handling and staged-file cleanup.
3. `SESSION_CONTEXT_HOME` must already be present in this session's environment, inherited when the agent process started (the pane/session launcher sets it — never export or derive it here). If the script reports `SESSION_CONTEXT_HOME` is not set, stop and request that this pane/session be relaunched with the correct environment instead of deriving another context store.
4. Pass the user's arguments below to that skill, including `--handoff` and `--expires <UTC-ISO>` when supplied.

## User Request

$ARGUMENTS
