---
description: "Restart complete workspace sessions or an environment group after checking stop and start scope."
argument-hint: "[TARGET|all] [--config PATH] [--no-save] [--no-agents] [--no-services] [--no-attach] | --environment ID [--services|--development]"
allowed-tools: Bash(bash:*)
---

Restart affects complete sessions or an environment group. For a single pane
or worker request, use the specific stop and start operations. Never remove an
unsupported `--pane`, `--worker` or `--confirmed` flag and restart a session.

Before execution, check the requested target, the live project sessions and
`behavior.stop_scope` in the project file. With `all`, even a named restart
can stop every project-marked session and then start only the named target.
A session restart drops its dynamic workers. Confirm the effective stop and
start sets are authorized before proceeding. An omitted target means `all`.

Use `--environment ID --services` for a repository's service group.
Check the effective stop scope first. This can relaunch Chrome.

Follow the `session-workspace:workspace-restart` skill for the selected scope.
Pass only the requested arguments to the dispatcher after resolving scope.

```bash
bash "${CLAUDE_PLUGIN_ROOT}/scripts/workspace.sh" restart $ARGUMENTS
```

Report the result, including any skipped or failed operations.
