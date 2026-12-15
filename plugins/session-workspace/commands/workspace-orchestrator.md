---
description: "Manage executor and reviewer panes on demand, or coordinate the configured reviewed Git lifecycle in schemas 4–6."
argument-hint: "<intent, e.g. 'status', 'plan review for <target>: <task>', 'authorize push for <target>'>"
allowed-tools: Bash(bash:*)
---

Read `${CLAUDE_PLUGIN_ROOT}/skills/workspace-orchestrator/SKILL.md` and follow it.
When `workspace plan --json` reports `peers.advisory: true`, use the skill's
guidance to choose workers and manage their lifecycle.
For configured reviewed Git projects, follow the skill's target, identity,
evidence and authorization checks.

Apply these instructions to `$ARGUMENTS`.
