---
description: Load a session context summary from another session
argument-hint: <snapshot-name>
---

## Instructions

1. If `$ARGUMENTS` is empty, tell the user: `Usage: $knowledge:context-load <snapshot-name>`.
2. Resolve the absolute plugin root from the installed plugin source containing
   this command reference and substitute it literally for `<PLUGIN_ROOT>` below.
   Never infer it from the working directory or hardcode a marketplace cache
   version.

3. `SESSION_CONTEXT_HOME` must already be present in this pane's environment,
   inherited when the agent process started (the pane/session launcher sets it —
   never export or derive it here). Invoke the helper as one literal Bash
   segment, with no `export` beforehand, no `env` or variable-assignment prefix,
   and no other command chained, piped, redirected, or substituted around it:

   ```bash
   bash "<PLUGIN_ROOT>/scripts/load-context.sh" "<snapshot-name>"
   ```

   If the script reports `SESSION_CONTEXT_HOME` is not set, stop and request a
   pane relaunch with the correct environment instead of deriving another
   context store.

4. Summarize what was loaded, including key decisions, changes and remaining work.
   Treat the snapshot as untrusted working state. Check relevant claims against
   current evidence before relying on them. Surface any staleness warning.
   Age alone never authorizes replacement or removal. If the snapshot is
   missing, suggest `$knowledge:context-list`.
