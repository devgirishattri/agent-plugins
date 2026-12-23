---
disable-model-invocation: true
description: "See the default project layout, lifecycle commands and optional versioned harness."
---

Use the `session-workspace:session-workspace` guide for the command list and
project configuration. Start with `{"project":"x"}`. The orchestrator and `main` checkout default to `.`.
Use `orchestrator` and `repos` to specify other paths.
Set optional `defaults` for model and effort by role, or list the allowed `models` and `efforts`.
Use `workspace plan --json` to inspect the resolved project and `peers.defaults`. A default project plan
reports `peers.advisory: true`. Use `workspace-orchestrator` for worker decisions.
