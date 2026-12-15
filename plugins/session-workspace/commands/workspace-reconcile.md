---
description: Reconcile drifted tmux state against config; recommended preview-first path for adopting unmanaged panes
argument-hint: "[TARGET|all] [--config PATH] [--apply] [--adopt --confirmed] | --environment ID [--services|--development] [--apply]"
allowed-tools: Bash(bash:*)
---

## Result

!`bash "${CLAUDE_PLUGIN_ROOT}/scripts/workspace.sh" reconcile $ARGUMENTS`

## Instructions

The command above has already run. Report its result and do not run it again.

`reconcile` is **dry-run by default**. It mutates nothing. It reports what would change with these markers: `[would-create]`, `[would-start]`, `[would-relaunch]`, `[would-keep]`, `[would-adopt]`, `[would-fail]`, `[skipped]`.

| Run | Closing output |
|---|---|
| Dry run | `(dry run — nothing was changed; re-run with --apply to perform these repairs)`. No numeric summary. |
| With `--apply` | The summary `repaired/adopted: N  kept (already healthy): N  failed: N`. |

`--apply` performs the repair. Either way, the command only creates or repairs MISSING managed resources. It leaves a healthy, managed pane completely alone (never respawned).

The command never claims an unmanaged pane in a planned slot implicitly. Claiming it
always requires `--adopt --confirmed`. A dry run prints the adoption-candidate details
(current command, existing markers). Review them, then re-run with
`--apply --adopt --confirmed`. `workspace-start --adopt --confirmed` skips the preview.

The same rule applies one level up. It covers a tmux **session** whose name matches the config but which carries no managed marker. Every session that predates the plugin is in this state.

- Without `--adopt --confirmed`, `start`/`reconcile` refuse to touch such a session.
- With `--adopt --confirmed`, the command first prints the session adoption plan: name, window, existing pane count, and any panes that already carry markers.
- Only `--apply` labels the session managed and proceeds to its panes. The panes keep their own per-pane adoption rules.
- A dry run adopts nothing.

Report what changed or would change, every failed or skipped pane with its reason, and whether this was a dry run.

Group selection (`--environment ID`) cannot be combined with a positional session
or `--all`. See `${CLAUDE_PLUGIN_ROOT}/skills/session-workspace/references/environments.md`.
