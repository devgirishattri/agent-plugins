---
description: Dry-run plan for session-workspace session/pane lifecycle (mutates nothing)
argument-hint: "[TARGET|all] [--config PATH] [--json] [--running] | --environment ID [--services|--development] [--json]"
allowed-tools: Bash(bash:*)
---

## Result

!`bash "${CLAUDE_PLUGIN_ROOT}/scripts/workspace.sh" plan $ARGUMENTS`

## Instructions

Lead with the result. Add text only for errors or the follow-ups below. Report the result above.

`plan` resolves the project config. It loads, token-interpolates, and validates `.agent-workspace/workspace.json`. It then shows exactly what `workspace-start`/`workspace-reconcile` would do. The plan lists sessions, panes, roles, runtimes, resolved cwds, agent flags, grants, and env var names (never values or secrets). Without `--running` it touches no tmux, and it never writes state.

- `TARGET` restricts the plan to one `sessions[].id`. An unknown target fails fast with the list of known ids.
- `--json` emits the machine-readable plan that the other verbs consume.
- `--running` adds a read-only `running` field to each pane (true when the managed pane is alive and launched, `null` when tmux is absent). Only this flag reads tmux. Local paths and worker labels from `labels.json` can affect the plan on each machine.

The plan marks an optional pane whose declared `cwd` does not resolve on disk (an un-cloned child repo) as `[SKIPPED: cwd unavailable — will not be launched]`. This is expected, not a config error. It mirrors what the lifecycle verbs will actually do with the pane.

It marks an executor/reviewer with `"launch": "on_demand"` as `(on demand: a full start leaves it down; start it with --pane)`, and its `--json` pane carries `"launch": "on_demand"` (every other pane `"always"`).

Use `--environment ID --services` for a repository's service group.
Schemas 5 and 6 also support `--environment ID` with optional `--services` or `--development`.
Group selection cannot be combined with a positional session or `--all`; it never
attaches automatically. See the session-workspace environment reference.
