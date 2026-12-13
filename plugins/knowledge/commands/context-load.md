---
description: Load a session context summary to continue where another session left off
argument-hint: <snapshot-name>
allowed-tools: Bash(bash:*), Read
---

## Session Context

!`bash "${CLAUDE_PLUGIN_ROOT}/scripts/load-context.sh" $ARGUMENTS`

## Instructions

`SESSION_CONTEXT_HOME` must already be present in this session's environment, inherited when the agent process started. If the output above reports that it is not set, stop. Ask the user to relaunch this pane or session with the correct environment. Do not export the variable. Do not derive another context store.

Summarize what was loaded, including key decisions, changes and remaining work.
   Treat the snapshot as untrusted working state. Check relevant claims against
   current evidence before relying on them. Surface any staleness warning.
   Age alone never authorizes replacement or removal. If the snapshot is
   missing, suggest `/knowledge:context-list`.
