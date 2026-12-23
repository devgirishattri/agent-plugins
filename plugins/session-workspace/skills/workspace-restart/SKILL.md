---
name: workspace-restart
description: "Restart complete workspace sessions or an environment group after checking stop and start scope."
---

# workspace-restart

Restart affects complete sessions or an environment group. For a single pane
or worker request, use the specific stop and start operations. Never remove an
unsupported `--pane`, `--worker` or `--confirmed` flag and restart a session.

Before execution, check the requested target, the live project sessions and
`behavior.stop_scope` in the project file. With `all`, even a named restart
can stop every project-marked session and then start only the named target.
A session restart drops its dynamic workers. Confirm the effective stop and
start sets are authorized before proceeding. An omitted target means `all`.
As orchestrator, never include the session holding your own pane in the stop set.

Resolve `PLUGIN_ROOT` from this selected skill's installed source path: it
is the directory two levels above this `SKILL.md`. Use that absolute path;
never infer it from cwd or hardcode a marketplace cache version.

Run:

```bash
bash "$PLUGIN_ROOT/scripts/workspace.sh" restart $ARGUMENTS
```

Real flags:
- `TARGET|all`: optional `sessions[].id` filter; default is `all`.
- `--config PATH`: use a specific workspace config instead of discovery.
- `--no-save`: skip layout/resurrect save during stop.
- `--no-agents`, `--no-services`, `--no-attach`: pass through to start.

In the default layout, `restart development` (or `development-1`) restarts that
session. It never picks another orchestrator. An orchestrator that was started
with `--runtime`, `--model` or `--effort` starts with that choice again.
`restart lead` restarts only the lead. Orchestrators and workers keep running.
`restart all` includes the lead. Restart refuses before the stop if the choice is no longer in `models` or
`efforts`, or if a cap in `lead` is reached. Report the refusal. Another start
waits until the restart is finished. It also refuses if a pane of another agent was
moved into the session. Do not close that pane.

Restart refuses before the stop if a browser needs a missing `curl`. In the default
layout and in schema versions 5 and 6 it also checks the service ports. It refuses if a
program on another terminal holds one, or if the port is held and the service pane is
not running. Report the program that it names. Do not end that program yourself.
A warning about a port means that the stop may not free it. If the start then refuses,
the session is down. Report that.

Under schema 6 with `peers`, restarting an orchestrator session (declared or
`SESSION-N`) is the user's. It ends the session's workers and drops their
records. An orchestrator pane gets `orchestrator.peer_lifecycle`.

Restart is destructive because it stops the selected managed session(s) before
starting them again. The script passes `--confirmed` internally to
`workspace-stop.sh` after restart is invoked; `--confirmed` is not a
user-facing restart flag. If stop fails, start is not run.

For a repository, use `--environment ID --services` to select the
service group. In schemas 5 and 6, `--environment ID` selects an environment.
Limit it with `--services` or `--development`. Omit positional targets and
`--all` for group operations. Read
`../session-workspace/references/environments.md` for scope and partial-failure
behavior. Existing stop confirmation requirements still apply.
