---
description: Read-only health check for the opt-in session-workspace harness — config validity, activation, hook registration, schema-v3–v6 guards, python3 runtime, and live identity match
argument-hint: "[--config PATH] [--json]"
allowed-tools: Bash(bash:*)
---

## Result

!`bash "${CLAUDE_PLUGIN_ROOT}/scripts/harness-doctor.sh" $ARGUMENTS`

## Instructions

Lead with the result. Add text only for errors or the follow-ups below. Report the result above.

`harness-doctor` is **strictly read-only**. It diagnoses and never repairs.

Each check reports `OK`, `INFO`, `WARN`, or `ERROR`. The command exits non-zero only when at least one check is `ERROR`. `--json` always emits one structured report, even when config validation itself fails.

The checks:

- `config.validation` — the workspace config validates and a plan resolves. Schema v1 through v6 all pass.
  - A v1 config has no harness.
  - A v3–v6 config without `harness.guards` behaves exactly like v2.
  - A v4 config without `orchestration` behaves exactly like v3.
- `harness.activation` — `OK` when `harness.enabled: true`. `INFO` when inactive.
  - When inactive, the hook is a no-op for panes launched with an empty harness mode.
  - A pane that still carries a stale harness mode is drift. `identity.live` reports it.
- `hook.registration` checks the bundled `hooks/hooks.json` for non-empty `PreToolUse`, `SessionStart`, `UserPromptSubmit` and `Stop` lists.
  - On Claude it also checks that `PreSkillShellCommand` runs the policy synchronously for Bash and PowerShell and blocks on failure.
  - Check `/hooks` in Claude Code 2.1.332 or later to confirm the client loaded both gates. The doctor only inspects the bundled file.
  - Codex trusts each hook entry by hash. A plugin upgrade that adds or changes entries needs those hashes re-accepted.
- `guards.configuration` — `OK` when the validated plan exposes schema-v3–v6 `harness.guards` packs. `INFO` when none are configured.
  - The lifecycle and Stop guard hooks are silent no-ops unless two conditions hold. The pane was launched with a guarded v3–v6 config (`SESSION_WORKSPACE_GUARDS_JSON` present). The matching feature flag is on.
  - Stop workspace-health diagnostics emit only from the configured orchestrator pane.
- `runtime.python3` — required only while a harness is active. An active harness without `python3` fails closed: every gated tool call is blocked.
- `identity.env` — whether this process inherits engine identity. `INFO` when none. `OK` when all five core variables are present. `ERROR` when only some are.
  - `identity.live` checks harness mode and guarded-v3–v6 identity separately.
  - An active policy blocks a partial core identity.
- `identity.alias` — `SESSION_CHAT_PANE_NAME` / `KNOWLEDGE_PANE_NAME` agree with `SESSION_WORKSPACE_PANE_NAME`. A disagreement is `ERROR`.
  - An *active* policy blocks a disagreement.
  - An inactive config with an empty launcher mode no-ops before the alias check. There, `identity.live` stays a no-op.
- `identity.live` — the verdict of `harness-policy.py` *itself*. It is probed in this process with a harmless unknown-tool payload. It is the policy engine's decision for this environment. It presumes the bundled hook is loaded and trusted. It is not proof of runtime enforcement. Verdicts:
  - `OK` — active, accepted.
  - `ERROR` — active and blocking every gated call here. Relay the rule and reason. The recovery command is `/session-workspace:workspace-restart <session-id>`. Check `behavior.stop_scope` first. If it is `all`, a targeted restart stops all project-marked sessions and starts only the named session. A full start leaves on-demand workers down.
  - `INFO` — the hook is a no-op here, or the probe could not run and the pane has no inherited identity.
  - `WARN` — the inactive pane has partial or mismatched identity, or the probe could not run and the pane has inherited identity.

Relay the per-check lines and the `summary:` line verbatim. Do not run any fix yourself. Restarting sessions and editing the config are the user's decisions.
