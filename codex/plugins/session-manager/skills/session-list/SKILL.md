---
name: session-list
description: "List recent or archived Codex conversations, including session IDs, for the current project, another project or all projects. Use for general session discovery."
---

# Session list

Default to this project and active conversations. Use the named project or `all` only when requested.
For tmux targets use `$session-chat:panes`. For saved handoffs use `$knowledge:context-list`.

In strict-v1 only the orchestrator can run the listing helper.
Resolve `PLUGIN_ROOT` two directories above this installed skill. Use a single literal command.

```bash
bash "$PLUGIN_ROOT/scripts/list-sessions.sh" [<project-path>|all] [--archived-only|--archived] [--json]
```

Quote a project path as one argument. Omit unused options.
"Show archived sessions" means `--archived-only`. Use `--archived` for active and archived together.
Use `--json` for machine-readable rows. Never drop a requested filter after an error.
Listing sessions never authorizes deletion.

Return the matching rows with full IDs and a count. For a time window, filter by local last
modification time. Mark the date range. Keep `(untitled)` and unknown sizes. Never infer a title
from message text or count an unknown size as zero.

```text
| Thread | Session ID | Project | Size | Last Modified |
```

Relay backend diagnostics. Preserve the inherited `SESSION_MANAGER_BACKEND`.
Auto mode tries the running service, a temporary server, then filesystem metadata.
JSON rows include the source and nullable physical bytes.
