---
name: workspace-plan
description: "Dry-run plan for session-workspace session/pane lifecycle. Use when the user wants to preview what workspace start would do without mutating anything."
---

# workspace-plan

A project needs only `{"project":"x"}` in `.agent-workspace/workspace.json`.
The orchestrator and checkout `main` default to `.`. `repos` replaces that
checkout map. In the JSON plan, `peers.advisory: true`
identifies this layout. `peers.defaults` shows each role's runtime, model and
effort. `workers[]` shows each worker's launch choices. `inherit` leaves the
choice to the provider. If the project sets them, `peers.models`, `peers.efforts`,
`peers.workers` and `peers.lead` show the allowed choices, worker visibility and
caps. With a `lead` block, the plan has a session `lead` with pane `<project>-lead`,
and `peers.defaults.lead` shows its resolved runtime, model and effort.
`peers.knowledge` shows `auto_recall` and `recall_on_agent_messages` for new agent launches, including defaults.
`peers.notifications` shows which optional Chat updates new agents can send. Each event defaults to `true`.
Running agents retain their launch settings.
An orchestrator with its own choice has it in `instance.selection`. Use `environments[].id` for checkout IDs. Inspect
`sessions[].panes[].cwd` for resolved directories and `workers` for recorded names. Add `--running` to check live state.

For managed apps and DevTools, check `environments[].services`, `browsers`
and each service pane's command, port and idle settings. The default start
opens only one session: the lead if the project has one, otherwise the first
orchestrator. A global browser has its own session.
The first orchestrator has session ID `development`, also written
`development-1`, and tmux session `<project>-development-1`. A numbered copy's
`instance` includes `started_by`: a pane name, or `user`.

When this skill is invoked, run the script below and report its result,
leading with the outcome.

Resolve `PLUGIN_ROOT` from this selected skill's installed source path: it
is the directory two levels above this `SKILL.md`. Use that absolute path;
never infer it from cwd or hardcode a marketplace cache version.

Run:

```bash
bash "$PLUGIN_ROOT/scripts/workspace.sh" plan $ARGUMENTS
```

Real flags:
- `TARGET|all`: optional `sessions[].id` filter; default is `all`.
- `--config PATH`: use a specific workspace config instead of discovery.
- `--json`: emit the resolved plan as JSON.
- `--running`: add a read-only `running` field to each pane (true when the
  managed pane is alive and launched, `null` when tmux is
  not installed or did not answer).

Under schema 6 with `peers`, `--json` adds top-level `peers` (`session`,
`limits`) and `workers: [{name, role, checkout, owner, visible, running,
session}]`. `role` is `executor` or `reviewer`. `running` is `null` unless
`--running`. A worker's pane row carries `worker: {checkout, role, label, owner,
visible}`, and an orchestrator copy's session row carries `instance`. A TARGET
filters `workers[]` to that session. Read these fields and never parse pane names.

The plan reads the config, resolves pane working directories, and applies worker names from the project's `labels.json` when present. It writes no state.
Only `--running` reads tmux.
Unknown targets fail with the known session ids. The human report shows env
variable names only and never prints env values or secret values.

For a repository, use `--environment ID --services` to select the
service group. In schemas 5 and 6, `--environment ID` selects an environment.
Limit it with `--services` or `--development`. Omit positional targets and
`--all` for group operations. Use `--running` only for session plans. Read
`../session-workspace/references/environments.md` for scope and partial-failure
behavior.
