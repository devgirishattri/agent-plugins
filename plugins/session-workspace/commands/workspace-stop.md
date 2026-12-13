---
description: "Stop a named executor or reviewer, selected panes, or managed workspace sessions."
argument-hint: "[TARGET|all] [--config PATH] [--no-save] --confirmed [--all] | SESSION --pane NAME [--pane NAME...] --confirmed [--force] | --worker NAME [--confirmed] [--force] | --environment ID [--services|--development] --confirmed"
allowed-tools: Bash(bash:*)
---

When the plan reports `peers.advisory: true`, `workspace stop --worker NAME`
stops that worker immediately.
Use the name from `workspace status --json`. Consider any unfinished work.
The orchestrator decides when to stop it, even if busy or attached to a
different orchestrator. No `--force` or `--confirmed` is needed for this form.

For a session stop, check live sessions and `behavior.stop_scope` first.
A bare stop, `--all` or `stop_scope: all` can end multiple sessions, including
their workers. Verify authorization for that scope before using `--confirmed`.
Never widen a missing worker or pane to a session stop.

Use `--environment ID --services` for a repository's service group.
Use `--confirmed` and check the effective stop scope first.

Follow the `session-workspace:workspace-stop` skill for the selected scope.
Pass only the requested arguments to the dispatcher after resolving scope.

```bash
bash "${CLAUDE_PLUGIN_ROOT}/scripts/workspace.sh" stop $ARGUMENTS
```

Report the result, including any skipped or failed operations.
