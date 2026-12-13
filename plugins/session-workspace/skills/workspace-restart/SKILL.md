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

Under schema 6 with `peers`, restarting an orchestrator session (declared or
`SESSION-N`) is the user's. It ends the session's workers and drops their
records. An orchestrator pane gets `orchestrator.peer_lifecycle`.

Restart is destructive because it stops the selected managed session(s) before
starting them again. The script passes `--confirmed` internally to
`workspace-stop.sh` after restart is invoked; `--confirmed` is not a
user-facing restart flag. If stop fails, start is not run.

For schema-v5 `--environment ID` selection, invoke the installed dispatcher as
`bash <PLUGIN_ROOT>/scripts/workspace.sh restart --environment ID [flags]`
instead of the direct session script. Optional `--services` or `--development`
limits the group; no positional session or `--all` may accompany it. Read
`../session-workspace/references/environments.md` for scope and partial-failure
behavior. Existing stop confirmation requirements still apply.
