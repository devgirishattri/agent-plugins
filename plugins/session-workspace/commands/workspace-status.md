---
description: Show current session-workspace lifecycle state
argument-hint: "[TARGET|all] [--config PATH] [--json] [--pane NAME...] | --environment ID [--services|--development] [--json]"
allowed-tools: Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/workspace.sh" status *)
---

## Result

!`bash "${CLAUDE_PLUGIN_ROOT}/scripts/workspace.sh" status $ARGUMENTS`

## Instructions

The command above has already run. Report its result and do not run it again.

`status` is **read-only**. It finds a pane only by its `@session_workspace_pane`
marker, which must equal the planned pane name.

| Verdict | Meaning |
|---|---|
| `healthy` | Marker found, full project/pane ownership check passes, process alive. |
| `dead` | Marked and owned, but the process died. |
| `unmanaged-occupant` | A pane carries the planned name's marker but fails the full project/pane ownership check. Example: another project's or an orphaned session's leftover marker. |
| `missing` | No pane carries the planned marker. An ordinary unmarked pane in the planned positional slot also reports `missing`. |
| `unknown` | A tmux listing failed. The exit code stays 0. Do not report the pane as not running. |

Each pane also reports `running=yes|no` (healthy and launched). A pane with `idle_stop_minutes` adds an `idle stop:` line (watcher state, what it observes such as `connections` or `connections+output`, current client count, time until it stops) and, once it has been stopped, a `last stop:` line with the time and reason. An executor/reviewer marked `"launch": "on_demand"` adds a `launch: on demand` line; while it is down that line names the `workspace start SESSION --pane NAME` command that starts it. A down on-demand worker is expected, not a fault.

For a session with a browser pane, status prints one health line for the CDP endpoint, for example `browser: browser http://127.0.0.1:9326 — up (Chrome/131.0)  cdp_clients=1`. Before a browser smoke, check that line says `up`; when it says `down` and prints a start command, run that command. If it says `down` without one, the pane is running or its state is unknown. Check again, then report it. `SESSION --pane NAME` restricts the report to those panes (service panes or on-demand workers).

Gap and adoption analysis belongs to `start` and `reconcile`.

`TARGET` restricts the report to one `sessions[].id`. An unknown target fails. `--json` emits one status row per planned pane.

Group selection (`--environment ID`) cannot be combined with a positional session
or `--all`. See `${CLAUDE_PLUGIN_ROOT}/skills/session-workspace/references/environments.md`.
