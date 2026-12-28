---
name: session-workspace
disable-model-invocation: true
description: "Workspace overview and configuration reference for project layouts, tmux sessions and optional reviewed Git."
---

# session-workspace: config-driven tmux workspace engine

`session-workspace` is a shared engine. It reads a project-local
`.agent-workspace/workspace.json` config and drives tmux session/window/pane
lifecycle from it. The engine covers config load/validation, mutation-free
planning, runtime argv/env construction, and create/adopt/reconcile/stop/restart.

## Project setup

Start with `{"project":"x"}` in `.agent-workspace/workspace.json`. Choose a
unique project ID. The orchestrator and checkout `main` default to `.`. Set
`orchestrator` to choose its directory. Set `repos` to replace the default map.
The [example layout](../../templates/workspace-layout.json) uses paths relative
to the project directory. Absolute paths also work.

Omit `stores` to use `.tmp/messages`, `.tmp/scheduler` and `.tmp/contexts`.
To change paths, add `"stores": {"base": ".state", "overrides": {"messages": ".private/chat"}}`.
This puts Chat in `.private/chat`, Scheduler in `.state/scheduler` and
Context in `.state/contexts`. Each override replaces a whole path.
Relative paths start at the project root. Use separate private subdirectories
inside the project without symlinks or `..` components. Prepare them before
first use. Restart affected panes together after a change.

Workspace pins all three stores and grants each agent role access to them
and shared `.agents/memory`. The memory grant does not set `KNOWLEDGE_MEMORY_HOME`.
Only versioned files (schemas 1–6) support custom pins and per-role grants.
They require `stores.pin` and default `roles.<role>.grants` to an empty list.

To choose automatic recall for all agent roles, add a `knowledge` object to the project layout.
For example, `"knowledge": {"auto_recall":"prompt","recall_on_agent_messages":false}` runs prompt recall and skips verified Session Chat deliveries.

- Set `knowledge.auto_recall` to `off`, `session` (startup index), `prompt` (prompt recall) or `both`.
  The launcher exports that value as `KNOWLEDGE_AUTO_RECALL`. Omission exports `1`, which means `both`.
- Set `knowledge.recall_on_agent_messages` to a JSON boolean. The launcher exports `KNOWLEDGE_RECALL_ON_AGENT_MESSAGES` as `true` by default.
  With `false`, Knowledge skips prompt recall only when it verifies the entire prompt as a Session Chat delivery.

Both settings, including their defaults, override inherited values for the lead, orchestrators, executors and reviewers on either provider.
Versioned projects keep their `env.groups.<group>.values` overrides and do not accept the `knowledge` object.
Check `peers.knowledge` in `workspace plan --json` or `workspace doctor`. Restart affected sessions and relaunch workers after changes.

To mute routine Chat updates and courtesy replies, add `"notifications":{"routine":false,"acknowledgement":false}`.
Each optional event defaults to `true`. The other keys are `milestone`, `decision`, `blocker`, `handover` and `completion`.
Use JSON booleans. Check `peers.notifications` in the plan or doctor.
New agents get `SESSION_CHAT_NOTIFICATIONS` from the compact layout. Omission sends `{}` to clear inherited preferences.
Versioned projects can set the same JSON string in an existing environment group.
Only the Chat optional update helper reads these preferences.
Always send receipts, approvals, required reviews, delivery failures and safety reports through the existing channels.
Use [workspace usage](../workspace-usage/SKILL.md) for an on-demand report of recorded activity.

The launcher defaults each role to Codex. For a mixed project add
`"runtimes": {"executor":"claude"}`. If you leave the reviewer provider unspecified,
the [orchestrator](../workspace-orchestrator/SKILL.md#choose-workers)
prefers the other provider for review.
Set optional role defaults with `"defaults": {"orchestrator":{"model":"MODEL","effort":"high"}}`.
Replace `MODEL` with an available identifier. Executors and reviewers accept
the same fields. Check `peers.defaults` in `workspace plan --json`.

To list what agents may choose, use `models` and `efforts` in place of `runtimes`
and `defaults`, for example `"models": {"claude":["opus"],"codex":["gpt-6.3-astra"]}`
and `"efforts": {"executor":["medium","high"]}`. The first entry is the default.
Start refuses any other value. `"workers": {"show":true}` shows new workers.
A `lead` block adds a [lead session](../../README.md#lead-session). `workspace start` then
opens the lead, which delegates to orchestrators. The block also sets its model,
its effort and the caps `max_orchestrators` and `max_agents`. Read [allowed models and efforts](../../README.md#allowed-models-and-efforts) for all fields, the
migration example and the downgrade notes.

Claude Code panes do not connect to VS Code automatically, because a window
accepts one session at a time. The engine sets `CLAUDE_CODE_AUTO_CONNECT_IDE=false`
and clears an inherited `CLAUDE_CODE_SSE_PORT`. Run `/ide` in the Claude Code
pane that needs the editor. Only versioned files can opt a group back in,
with `"CLAUDE_CODE_AUTO_CONNECT_IDE": "true"` in `env.groups.<g>.values`.

Start with `workspace start`. Use `workspace start --checkout web --role executor`
or `--role reviewer` as often as needed. Each new worker gets six random letters.
Inspect `workspace status --json`, then `workspace show NAME`, `workspace hide NAME`
or `workspace stop --worker NAME`. Worker stop is immediate, even when busy.
An orchestrator stops a worker only under [Manage workers](../workspace-orchestrator/SKILL.md#manage-workers).
Reviewers should read anywhere relevant and report findings without editing.
Roles guide the agents. Each model uses its provider's permissions for reads and commands.

A terminal `workspace start` numbers orchestrators: `x-development-1` with pane
`x-orchestrator-1`, then `-2` and higher. It creates a new orchestrator when
every existing one is in use, which costs model usage. Read
[orchestrator sessions](../../README.md#orchestrator-sessions) and the
[upgrade steps](../../README.md#upgrade-from-029-and-earlier).

To manage apps or Chrome DevTools, see [the managed example](../../templates/workspace-managed.json).
`services` maps app IDs to command arrays with an optional `repo` (defaults to
the ID). Set `browser.repo` to group Chrome with that repository. Without it,
Chrome runs in a separate session. Set `browsers` for multiple sessions.
Preview resolved names and ports with `workspace plan --json`.

For a compact objective, use the [orchestrator](../workspace-orchestrator/SKILL.md).
Follow project authorization for dispatch, commit and normal work-branch push.
`reviewed_git` requires independent change evidence. Keep deployment separate.

## Commands

| Command | Purpose |
|---|---|
| `/session-workspace:workspace-doctor` | Read-only dependency/config health check |
| `/session-workspace:workspace-plan` | Dry-run plan (human + JSON); mutates nothing |
| `/session-workspace:workspace-start` | Start sessions or create a worker. Each unlabeled worker start in the default layout adds a new worker. |
| `/session-workspace:workspace-status` | Current lifecycle state; mutates nothing |
| `/session-workspace:workspace-stop` | Stop a worker directly in the default layout. Check scope before confirmed session stops. |
| `/session-workspace:workspace-restart` | Restart sessions or an environment after checking both scopes. |
| `/session-workspace:workspace-reconcile` | Dry-run by default; `--apply` repairs drift; `--adopt --confirmed` claims unmanaged panes |
| `/session-workspace:workspace-install` | Install/refresh the machine-wide `workspace` dispatcher on PATH; no config, no tmux, idempotent |
| `/session-workspace:workspace-browser-config` | Render/apply project MCP entries for the configured browser |
| `/session-workspace:workspace-orchestrator` | Manage autonomous workers or follow the configured reviewed Git workflow. |
| `/session-workspace:engineering-audit` | Find ways to prevent recurring mistakes in a repository or harness. Read-only by default. |
| `/session-workspace:verification-recipe` | Create verification recipes, benchmark performance or evaluate agent behavior. |
| `/session-workspace:design-sketch` | Read-only sketch for an ambiguous interface or competing designs: actual caller, proposed interface, simpler alternative, discriminating observation; needs no configured orchestrator; guidance only |
| `/session-workspace:blast-radius` | Report-only review of a diff's indirect consumers and safety assumptions, with checks only within existing authorization |
| `/session-workspace:adversarial-review` | Optional budgeted independent pass that tries to break an exact subject; evidence-based dispositions; consensus is not approval |
| `/session-workspace:pr-status` | Read-only GitHub PR blocker report (ready/blocked/waiting/inconclusive); never merges or comments |

## Versioned projects

See the [versioned workspace reference](references/versioned-workspaces.md) for
schemas 1–6, stores, roles and reminders. Reviewers can inspect any relevant
location the provider allows. No Workspace read grant is needed.
Use the [environment reference](references/environments.md) for services,
checkout ownership and peer workers. A session stop can cover the whole project
with `behavior.stop_scope: all`. Restart starts just the selected target.
