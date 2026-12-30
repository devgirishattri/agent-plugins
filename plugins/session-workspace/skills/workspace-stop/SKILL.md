---
name: workspace-stop
description: "Stop a named executor or reviewer, selected panes, or managed workspace sessions."
---

# workspace-stop

When the plan reports `peers.advisory: true`, `workspace stop --worker NAME`
stops that worker immediately.
Use the name from `workspace status --json`. The command checks neither the
owner nor a busy worker. As orchestrator, stop a worker only under
[Manage workers](../workspace-orchestrator/SKILL.md#manage-workers).
No `--force` or `--confirmed` is needed for this form.

For a session stop, check live sessions and `behavior.stop_scope` first.
A bare stop, `--all` or `stop_scope: all` can end multiple sessions, including
their workers. Verify authorization for that scope before using `--confirmed`.
As orchestrator, never stop the session holding your own pane.
Never widen a missing worker or pane to a session stop.

In that layout, `development` and `development-1` name the first orchestrator.
`stop development --confirmed` and `stop all --confirmed` also end a running
`<project>-development` session from before 0.30.0, with the workers inside it.
Its queued chat messages are not moved.

`stop lead --confirmed` ends only the lead. Orchestrators and workers keep running.
If a pane of another agent was moved into the lead's session, `stop lead` and
`restart lead` refuse and name it. Report it. Do not close that pane.
The same holds for `stop development-N` and `stop development`. There the lead, a
worker of another orchestrator and any named pane of another project are panes of
another agent. So is a worker without a record, unless the orchestrator of that session
started it. For such a worker the message gives a command that closes it. Show the user
that command. Do not run it yourself.
`stop all --confirmed` includes the lead. Stop the lead before you remove the
`lead` block from the project file, because `lead` is then an unknown target.
As lead, stop only an orchestrator whose `started_by` in `workspace status --json`
is your pane name.

`[stopped]` and `[killed]` mean that tmux confirmed the removal. `[unknown]`
means that the result is not confirmed. The command exits 1 and keeps the
records. Report it. Check `workspace status --json` before any retry. Do not
report the target as stopped.

Resolve `PLUGIN_ROOT` from this selected skill's installed source path: it
is the directory two levels above this `SKILL.md`. Use that absolute path;
never infer it from cwd or hardcode a marketplace cache version.

Run:

```bash
bash "$PLUGIN_ROOT/scripts/workspace.sh" stop $ARGUMENTS
```

Real flags:
- `TARGET|all`: optional `sessions[].id` filter; default is `all`.
- `--config PATH`: use a specific workspace config instead of discovery.
- `--no-save`: skip layout save and tmux-resurrect save.
- `--confirmed`: required for sessions, `--pane` and versioned `--worker` stops.
- `--all`: widen from configured/selected sessions to every live session
  marked for the current project.
- `SESSION --pane NAME --confirmed` (repeatable `--pane`): stop only the named
  service panes, or on-demand executor/reviewer workers, of one session. Sibling panes keep running.
  Stopping the last pane ends the tmux session. Cannot be combined with `--all` or
  `--no-save`. Prints `stopped: N  not running: N  skipped: N  busy: N`.
- `--worker NAME --confirmed`: schema 6 with `peers`. Stop one peer worker.
  `NAME` is the full pane name or the part after `<project.id>-`. The owner or
  the user may run it; another orchestrator gets `[held] ... owner X` (exit 3).
  It follows the same busy check as `--pane`. Workspace removes the worker's
  record after tmux confirms the pane is gone.
- In versioned projects, stopping an orchestrator session, declared or a copy (`SESSION-N`), is the
  user's: it ends all that session's workers and removes their records. An
  orchestrator pane gets `orchestrator.peer_lifecycle`.
- `--force` overrides the busy check for an on-demand worker. In versioned
  peer projects only the user can pass it. An orchestrator cannot use it
  even when asked.

Without `--force`, a versioned worker stop reports `[busy] ... left running: <reasons>`
and exits 1 if the worker has a task still `assigned` to it, a task in
`review` awaiting its verdict, unread session-chat messages or a running turn.
It also reports `[busy]` if it cannot confirm idle input for a live worker.
A draft, a setup or trust prompt, a failed cursor query, tmux copy mode,
a zoomed sibling or a pane narrower than 26 columns can prevent confirmation.
Relay the reasons. Leave drafts and prompt decisions to the user.

A pane that disappears during the check can also produce a generic `[busy]`
message. Check `workspace status --json` before any retry. If the status
remains uncertain, leave the worker alone.

Stop is destructive. It validates config, takes the project lock, and targets
tmux sessions by exact name. It kills only sessions carrying this project's
managed marker; same-name unmanaged sessions are skipped. When saving is
enabled, it preserves retained layouts and invokes tmux-resurrect if present.

For a repository, use `--environment ID --services` to select the
service group. In schemas 5 and 6, `--environment ID` selects an environment.
Limit it with `--services` or `--development`. Omit positional targets and
`--all` for group operations. Group stops require `--confirmed`. Read
`../session-workspace/references/environments.md` for scope and partial-failure
behavior. Existing stop confirmation requirements still apply.
