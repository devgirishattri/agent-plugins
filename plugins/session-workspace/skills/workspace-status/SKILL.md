---
name: workspace-status
description: "Show current session-workspace lifecycle state. Use when the user asks whether the workspace is running or what its current pane/session state is."
---

# workspace-status

When this skill is invoked, run the script below and report its result,
leading with the outcome.

Resolve `PLUGIN_ROOT` from this selected skill's installed source path: it
is the directory two levels above this `SKILL.md`. Use that absolute path;
never infer it from cwd or hardcode a marketplace cache version.

Run:

```bash
bash "$PLUGIN_ROOT/scripts/workspace.sh" status $ARGUMENTS
```

Real flags:
- `TARGET|all`: optional session id filter; default is `all`.
- `--config PATH`: use a specific workspace config instead of discovery.
- `--json`: emit status rows as JSON.
- `SESSION --pane NAME`: restrict the report to the named service panes or
  on-demand workers.

Status is read-only. It validates config and reads tmux state, but does not
create sessions, write state files, repair panes, or kill anything. For each
planned pane it reports session existence/managed status, pane id, role,
runtime, configured model and effort, cwd, foreground process, and health (`missing`,
`dead`, `healthy`, `unmanaged-occupant`, or `unknown`). An unknown target fails with
an error that lists the known session ids.

`health: "unknown"` means that a tmux listing failed. The exit code stays 0.
Do not report such a row as not running.

In the default layout, the first orchestrator has pane
`<project>-orchestrator-1` in tmux session `<project>-development-1`.
`development-1` means `development`. With a `lead` block, session `lead` has pane
`<project>-lead`. `started_by` in an orchestrator's row names the pane that
started it. A line on stderr reports a running
`<project>-development` session from before 0.30.0. Its workers are not listed.
Relay the line. The upgrade steps are in the
[session-workspace guide](../session-workspace/SKILL.md#project-setup).

For a running agent, check `readiness` separately from `health`.
A `ready` snapshot shows an empty input line. Session Chat checks the composer again before typing.
Report `setup` and `trust` prompts to the user. Never answer them.
Wait on `busy`, preserve `draft`, and treat `unknown` as unverified.
A running agent can still be waiting for setup. Status cannot confirm message receipt.

Worker settings are recorded at launch. `inherit` means the provider
chooses. For the orchestrator, status shows project settings. In-session
model changes are outside this report.

In a project layout or schema 6 with `peers`, a worker's row in `--json` carries
`worker: {name, role, checkout, owner, visible, running}`. Read these fields.
Never parse pane names. `visible` comes from tmux while the pane runs. To find
your own workers, select rows whose `worker.owner` is your pane name.

Each pane also reports `running=yes|no`, and a pane with `idle_stop_minutes`
shows its watcher and its last stop with the reason. A session with a browser
pane gets one CDP endpoint health line, such as `browser: browser
http://127.0.0.1:9326 — up (Chrome/131.0)  cdp_clients=1`. Check it says `up`
before a browser smoke; when it says `down` and prints a
start command, run that command. If it says `down` without one, the pane is
running or its state is unknown. Check again, then report it.

An executor/reviewer marked `"launch": "on_demand"` adds a `launch: on demand`
line. While it is down, that line names the `workspace start SESSION --pane
NAME` command that starts it. A down on-demand worker is expected, not a
fault.

For a repository, use `--environment ID --services` to select the
service group. In schemas 5 and 6, `--environment ID` selects an environment.
Limit it with `--services` or `--development`. Omit positional targets and
`--all` for group operations. Read
`../session-workspace/references/environments.md` for scope and partial-failure
behavior.
