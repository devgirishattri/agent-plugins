---
description: Dry-run plan for session-workspace session/pane lifecycle (mutates nothing)
argument-hint: "[TARGET|all] [--config PATH] [--json] [--running] | --environment ID [--services|--development] [--json]"
allowed-tools: Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/workspace.sh" plan *)
---

## Result

!`bash "${CLAUDE_PLUGIN_ROOT}/scripts/workspace.sh" plan $ARGUMENTS`

## Instructions

The command above has already run. Report its result and do not run it again.

`plan` validates `.agent-workspace/workspace.json` and shows what `workspace-start` or
`workspace-reconcile` would do. It writes no state. It shows env var names, never
values or secrets.

- `TARGET` restricts the plan to one `sessions[].id`. An unknown target fails with the list of known ids.
- `--json` emits the resolved plan that other workspace commands consume.
- `--running` adds a read-only `running` field to each pane (true when the managed pane is alive and launched, `null` when tmux is not installed or did not answer). Only this flag reads tmux. Local paths and worker labels from `labels.json` can affect the plan on each machine.

The plan marks an optional pane whose declared `cwd` does not resolve on disk (an un-cloned child repo) as `[SKIPPED: cwd unavailable — will not be launched]`. This is expected, not a config error.

It marks an executor/reviewer with `"launch": "on_demand"` as `(on demand: a full start leaves it down; start it with --pane)`, and its `--json` pane carries `"launch": "on_demand"` (every other pane `"always"`).

Group selection (`--environment ID`) cannot be combined with a positional session
or `--all`. See `${CLAUDE_PLUGIN_ROOT}/skills/session-workspace/references/environments.md`.
