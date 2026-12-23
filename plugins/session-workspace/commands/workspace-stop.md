---
description: "Stop a named executor or reviewer, selected panes, or managed workspace sessions."
argument-hint: "[TARGET|all] [--config PATH] [--no-save] --confirmed [--all] | SESSION --pane NAME [--pane NAME...] --confirmed [--force] | --worker NAME [--confirmed] [--force] | --environment ID [--services|--development] --confirmed"
allowed-tools: Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/workspace.sh" stop *)
---

Read `${CLAUDE_PLUGIN_ROOT}/skills/workspace-stop/SKILL.md` and follow it.
Its `PLUGIN_ROOT` is `${CLAUDE_PLUGIN_ROOT}`.

Stop only the requested scope. Never widen a missing worker or pane to a session
stop. A bare stop, `--all` or `stop_scope: all` can end multiple sessions,
including their workers. Check the live sessions and `behavior.stop_scope`, and
verify authorization for that scope, before using `--confirmed`.

Requested arguments: `$ARGUMENTS`

Report the result, including any skipped, failed or `[unknown]` operations. Do
not report an `[unknown]` target as stopped.
