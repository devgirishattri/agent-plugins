---
description: "Restart complete workspace sessions or an environment group after checking stop and start scope."
argument-hint: "[TARGET|all] [--config PATH] [--no-save] [--no-agents] [--no-services] [--no-attach] | --environment ID [--services|--development]"
allowed-tools: Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/workspace.sh" restart *)
---

Read `${CLAUDE_PLUGIN_ROOT}/skills/workspace-restart/SKILL.md` and follow it.
Its `PLUGIN_ROOT` is `${CLAUDE_PLUGIN_ROOT}`.

Restart affects complete sessions or an environment group. An omitted target
means `all`. Never remove an unsupported `--pane`, `--worker` or `--confirmed`
flag and restart a session. Check the live sessions and `behavior.stop_scope`
first. With `all`, even a named restart can stop every project-marked session.
Confirm that the effective stop and start sets are authorized before proceeding.

Requested arguments: `$ARGUMENTS`

Report the result, including any skipped or failed operations.
