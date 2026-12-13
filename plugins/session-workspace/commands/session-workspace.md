---
disable-model-invocation: true
description: "See the compact workspace layout, lifecycle commands and optional versioned harness."
allowed-tools: Bash(bash:*)
---

Use the `session-workspace:session-workspace` guide for the command list and
project configuration. In a compact layout, `project` names the workspace,
`orchestrator` chooses its directory and `repos` maps checkout IDs to paths.
Set optional `defaults` for model and effort by role.
Use `workspace plan --json` to inspect the resolved project and `peers.defaults`. A compact plan
reports `peers.advisory: true`. Use `workspace-orchestrator` for worker decisions.
