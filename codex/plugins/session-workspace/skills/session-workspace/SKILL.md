---
name: session-workspace
description: "Workspace overview and configuration reference for project layouts, tmux sessions and optional reviewed Git."
---

# Session workspace

The engine reads `.agent-workspace/workspace.json` and manages the project's tmux sessions and panes. Use `plan`, `status` or `doctor` for read-only checks.

For local Codex conversation history, use `$session-manager:session-list`.
For named tmux recipients, use `$session-chat:panes`.
After substantial UI work the orchestrator can offer `$session-walkthrough:session-walkthrough` once.
Open a tour only when requested. Respect text-only requests.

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
A `lead` block adds a [lead session](references/configuration.md#lead-session). `workspace start` then
opens the lead, which delegates to orchestrators. The block also sets its model,
its effort and the caps `max_orchestrators` and `max_agents`. Read [allowed models and efforts](references/configuration.md#allowed-models-and-efforts) for all fields, the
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
[default layout orchestrators](references/configuration.md#default-layout-orchestrators)
and the [upgrade steps](references/configuration.md#upgrade-from-029-and-earlier).

To manage apps or Chrome DevTools, see [the managed example](../../templates/workspace-managed.json).
`services` maps app IDs to command arrays with an optional `repo` (defaults to
the ID). Set `browser.repo` to group Chrome with that repository. Without it,
Chrome runs in a separate session. Set `browsers` for multiple sessions.
Preview resolved names and ports with `workspace plan --json`.

For a compact objective, use the [orchestrator](../workspace-orchestrator/SKILL.md).
Follow project authorization for dispatch, commit and normal work-branch push.
`reviewed_git` requires independent change evidence. Keep deployment separate.

## Commands

In a terminal, the subcommand is the word after `workspace`. Use `status` to report lifecycle state.
In Codex, select the qualified skill and follow its instructions for the installed helper.

| Terminal command | Codex skill | Purpose |
|---|---|---|
| `workspace doctor` | `$session-workspace:workspace-doctor` | Check dependencies and config without making changes |
| `workspace plan` | `$session-workspace:workspace-plan` | Preview the plan in human-readable and JSON formats |
| `workspace start` | `$session-workspace:workspace-start` | Start sessions or create a worker. Each unlabeled worker start in the default layout adds a new worker. |
| `workspace status` | `$session-workspace:workspace-status` | Read lifecycle state. Use `workspace status SESSION --json` for one session. |
| `workspace stop` | `$session-workspace:workspace-stop` | Stop a worker directly in the default layout. Check scope before confirmed session stops. |
| `workspace restart` | `$session-workspace:workspace-restart` | Restart sessions or an environment after checking both scopes. |
| `workspace reconcile` | `$session-workspace:workspace-reconcile` | Preview drift. `--apply` repairs it. Applying adoption also requires `--adopt --confirmed`. |
| `workspace install` | `$session-workspace:workspace-install` | Install or refresh the machine-wide `workspace` dispatcher on PATH without changing config or tmux |
| `workspace browser-config` | `$session-workspace:workspace-browser-config` | Preview browser MCP entries. `--apply` backs up existing files and refuses conflicting unmanaged entries. Report the conflict. |

Use `workspace label` for environment worker labels in schema 5. In schema 6, `workspace show` and `workspace hide` change a peer worker’s visibility.

| Workflow skill | Purpose |
|---|---|
| `$session-workspace:workspace-orchestrator` | Manage autonomous workers or follow the configured reviewed Git workflow. |
| `$session-workspace:design-sketch` | Compare interfaces or competing designs from a real caller before implementation |
| `$session-workspace:engineering-audit` | Find ways to prevent recurring mistakes in a repository or harness. Read-only by default. |
| `$session-workspace:verification-recipe` | Create verification recipes, benchmark performance or evaluate agent behavior. |
| `$session-workspace:blast-radius` | Report indirect breakage risks and check the assumptions that make a diff safe |
| `$session-workspace:adversarial-review` | Run an optional independent review with bounded effort and evidence-based dispositions |
| `$session-workspace:pr-status` | Report structured PR blockers, pending checks, and unknowns without making changes |

## Versioned workspace safeguards

- Before a session stop or restart, check the target and `behavior.stop_scope`. With `all`, even a named session stop can stop every project-marked session. `workspace stop --all` also widens a session stop. A targeted restart then starts only the named session. A full start leaves on-demand workers down.
- Stop requires `--confirmed`. An explicit restart confirms its stop internally. The user-facing restart command takes no `--confirmed` flag. A failed stop prevents the start.
- Schema 6 with `peers` supports declared orchestrator sessions and copies. Only the user can start, stop, restart or run `reconcile --apply` on either. Stopping one ends its workers and removes their records.
- In a versioned project a peer orchestrator manages only its own workers. A busy worker stays running. Only the user can pass `--force` to stop a busy peer worker. Report the owner when a worker belongs to another orchestrator.
- Preview adoption with `reconcile` and inspect the candidates. Applying it requires `--apply --adopt --confirmed`. The engine protects occupied unmanaged slots and same-name unmanaged sessions. It selects the exact tmux session name.
- Lifecycle operations use one tmux socket. To select it, set `SESSION_WORKSPACE_TMUX_SOCKET` to an absolute path. Inside tmux it must match the current socket. Only `start` can create a server. [Socket defaults and connection failures](references/configuration.md#tmux-socket-selection)

## Configuration model (enforced)

[Workspace configuration](references/configuration.md#configuration-model-enforced) covers schemas 1–6, runtimes, roles, stores, pane plans and browser bindings. Read [secret delivery](references/configuration.md#secret-delivery) when changing launch-time access.

See [worker readiness and idle-watcher settings](references/configuration.md#worker-readiness-and-idle-watcher-settings) for their defaults and when changes take effect.
Worker readiness uses `SESSION_WORKSPACE_AGENT_READY_SETTLE_MS` and `SESSION_WORKSPACE_AGENT_READY_TIMEOUT`.
The idle watcher reads `SESSION_WORKSPACE_IDLE_OBSERVE`, `SESSION_WORKSPACE_IDLE_SAMPLE_SECONDS` and `SESSION_WORKSPACE_IDLE_SECONDS_PER_MINUTE` when armed. The watcher sets `SESSION_WORKSPACE_STOP_REASON`.

## Permissions and upgrades

Workspace leaves reads, writes and commands to the model and the provider's
permission settings, including Auto when selected. Reviewers can inspect any
relevant location the provider allows. A project directory needs no Workspace
read grant. Store settings select collaboration data and writable locations.
They do not authorize other actions. Keep native sandbox and approval settings.

An upgrade removes the tool and inline shell hooks. Restart panes on both
providers to clear old launcher state. Optional session and prompt reminders
and Stop health notices only provide context. Use workspace plan, status and
doctor to check the configuration and live panes.

## Versioned reviewed orchestration

For active orchestration in schemas 4–6 with neither `peers.advisory` nor
`orchestration.advisory` true, use the configured role map and
[versioned checkpoints](../workspace-orchestrator/references/lifecycle.md#authorization).
Retain explicit plan, dispatch, audit, commit, push and deployment gates.

## Schema v5: independent environments

Use [environment setup and migration](references/environments.md) for scoped workers, browsers, scheduler routing and shared services. The engine pins scope identity at launch.

## Peer orchestrators in schema 6

Use [peer configuration and ownership](references/environments.md#peer-orchestrators-schema-6) for orchestrator copies and on-demand workers. `workspace status SESSION --json` reports the workers' names, checkouts and owners for one session. Omit the session to inspect them all. [Worker state and visibility](references/environments.md#state-file-and-hidden-workers) covers `XDG_STATE_HOME` and `SESSION_WORKSPACE_HIDDEN_SIZE`.
