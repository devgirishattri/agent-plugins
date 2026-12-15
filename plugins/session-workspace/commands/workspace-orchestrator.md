---
description: "Coordinate a workspace objective through delivery, including optional reviewed Git."
argument-hint: "<objective or scoped request>"
allowed-tools: Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/workspace.sh" plan *), Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/workspace.sh" status *), Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/workspace.sh" start --checkout *)
---

Read `${CLAUDE_PLUGIN_ROOT}/skills/workspace-orchestrator/SKILL.md` and follow it.
For `workspace` examples use `bash "${CLAUDE_PLUGIN_ROOT}/scripts/workspace.sh"` with the same arguments.
When `workspace plan --json` reports `peers.advisory: true`, use the skill's
compact guidance and standing project authorization.
For configured reviewed Git projects, follow the skill's target, identity,
evidence and authorization checks.

Apply these instructions to `$ARGUMENTS`.
