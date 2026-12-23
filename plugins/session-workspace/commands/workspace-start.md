---
description: "Start a workspace or launch additional executor and reviewer panes on demand."
argument-hint: "[TARGET|all] [--config PATH] [--no-agents] [--no-services] [--no-attach] [--adopt --confirmed] | SESSION --pane NAME [--pane NAME...] | SESSION-N [--runtime codex|claude] [--model MODEL] [--effort LEVEL] | --checkout ID --role executor|reviewer [--label L] [--show|--hide] [--owner PANE] [--runtime codex|claude] [--model MODEL] [--effort LEVEL] | --environment ID [--services|--development]"
allowed-tools: Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/workspace.sh" start *)
---

Read `${CLAUDE_PLUGIN_ROOT}/skills/workspace-start/SKILL.md` and follow it.
Its `PLUGIN_ROOT` is `${CLAUDE_PLUGIN_ROOT}`.

Start only the requested scope. A repository's service group can launch Chrome.

Requested arguments: `$ARGUMENTS`

Report the result, including any skipped or failed operations.
