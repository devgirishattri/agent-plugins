---
name: session-workspace
description: "Guide to workspace lifecycle commands, the strict-v1 harness, peers and reviewed Git orchestration. Read before using those workflows."
---

# Session workspace

The engine reads `.agent-workspace/workspace.json` and manages the project's tmux sessions and panes. Use `plan`, `status` or `doctor` for read-only checks.

For local Codex conversation history, use `$session-manager:session-list`.
For named tmux recipients, use `$session-chat:panes`.
After substantial UI work the orchestrator can offer `$session-walkthrough:session-walkthrough` once.
Open a tour only when requested. Respect text-only requests.

## Commands

In a terminal, the subcommand is the word after `workspace`. Use `status` to report lifecycle state.
In Codex, select the qualified skill and follow its instructions for the installed helper.

| Terminal command | Codex skill | Purpose |
|---|---|---|
| `workspace doctor` | `$session-workspace:workspace-doctor` | Check dependencies and config without making changes |
| `workspace plan` | `$session-workspace:workspace-plan` | Preview the plan in human-readable and JSON formats |
| `workspace start` | `$session-workspace:workspace-start` | Start configured sessions, panes, agents and services idempotently |
| `workspace status` | `$session-workspace:workspace-status` | Read lifecycle state. Use `workspace status SESSION --json` for one session. |
| `workspace stop` | `$session-workspace:workspace-stop` | Stop managed sessions or selected panes. Check the effective scope. Requires `--confirmed`. |
| `workspace restart` | `$session-workspace:workspace-restart` | Restart the requested target. The dispatcher confirms the stop internally. |
| `workspace reconcile` | `$session-workspace:workspace-reconcile` | Preview drift. `--apply` repairs it. Applying adoption also requires `--adopt --confirmed`. |
| `workspace install` | `$session-workspace:workspace-install` | Install or refresh the machine-wide `workspace` dispatcher on PATH without changing config or tmux |
| `workspace browser-config` | `$session-workspace:workspace-browser-config` | Preview browser MCP entries. `--apply` backs up existing files and refuses conflicting unmanaged entries. Report the conflict. |
| `workspace harness-status` | `$session-workspace:harness-status` | Inspect harness activation, role, gates, guard packs and identity drift. `--probe` checks role-floor cases. |
| `workspace harness-doctor` | `$session-workspace:harness-doctor` | Check harness config, hook registration, Python 3 and live identity |

Use `workspace label` for environment worker labels in schema 5. In schema 6, `workspace show` and `workspace hide` change a peer worker’s visibility.

| Workflow skill | Purpose |
|---|---|
| `$session-workspace:workspace-orchestrator` | Coordinate the reviewed Git lifecycle in schemas 4–6. With peers, use your own workers for the target checkout. |
| `$session-workspace:design-sketch` | Compare interfaces or competing designs from a real caller before implementation |
| `$session-workspace:verification-recipe` | Create or maintain a behavioral recipe with bounded checks for retries and event orderings |
| `$session-workspace:blast-radius` | Report indirect breakage risks and check the assumptions that make a diff safe |
| `$session-workspace:adversarial-review` | Run an optional independent review with bounded effort and evidence-based dispositions |
| `$session-workspace:benchmark-check` | Validate comparable measurements, correctness, work counts, and uncertainty |
| `$session-workspace:behavioral-eval` | Assess skill and workflow changes using actual actions and artifacts |
| `$session-workspace:pr-status` | Report structured PR blockers, pending checks, and unknowns without making changes |

## Safety gates worth relaying to the user

- Before a session stop or restart, check the target and `behavior.stop_scope`. With `all`, even a named session stop can stop every project-marked session. `workspace stop --all` also widens a session stop. A targeted restart then starts only the named session. A full start leaves on-demand workers down.
- Stop requires `--confirmed`. An explicit restart confirms its stop internally. The user-facing restart command takes no `--confirmed` flag. A failed stop prevents the start.
- Schema 6 with `peers` supports declared orchestrator sessions and copies. Only the user can start, stop, restart or run `reconcile --apply` on either. Stopping one ends its workers and removes their records.
- A peer orchestrator manages only its own workers. A busy worker stays running. Only the user can pass `--force` to stop a busy peer worker. Report the owner when a worker belongs to another orchestrator.
- Preview adoption with `reconcile` and inspect the candidates. Applying it requires `--apply --adopt --confirmed`. The engine protects occupied unmanaged slots and same-name unmanaged sessions. It selects the exact tmux session name.
- Lifecycle operations use one tmux socket. To select it, set `SESSION_WORKSPACE_TMUX_SOCKET` to an absolute path. Inside tmux it must match the current socket. Only `start` can create a server. [Socket defaults and connection failures](references/configuration.md#tmux-socket-selection)

## Configuration model (enforced)

[Workspace configuration](references/configuration.md#configuration-model-enforced) covers schemas 1–6, runtimes, roles, stores, pane plans and browser bindings. Read [secret delivery](references/configuration.md#secret-delivery) when changing launch-time access.

See [worker readiness and idle-watcher settings](references/configuration.md#worker-readiness-and-idle-watcher-settings) for their defaults and when changes take effect.
Worker readiness uses `SESSION_WORKSPACE_AGENT_READY_SETTLE_MS` and `SESSION_WORKSPACE_AGENT_READY_TIMEOUT`.
The idle watcher reads `SESSION_WORKSPACE_IDLE_OBSERVE`, `SESSION_WORKSPACE_IDLE_SAMPLE_SECONDS` and `SESSION_WORKSPACE_IDLE_SECONDS_PER_MINUTE` when armed. The watcher sets `SESSION_WORKSPACE_STOP_REASON`.

## The opt-in harness (schemas 2–6)

When a harness rule affects the task, consult the [rules for every role](references/strict-v1.md#rules-for-every-role) and the relevant [reviewer](references/strict-v1.md#reviewer), [executor](references/strict-v1.md#executor) or [orchestrator](references/strict-v1.md#orchestrator) section.
Use the selected helper's literal installed path in a single Bash command. Preserve launcher-provided identity and store settings.

Codex sandbox and approvals still apply. The harness recommends `audit` on Codex because it cannot establish complete shell path containment.
Both modes block identity or configuration drift. Check [mode and recovery guidance](references/strict-v1.md#audit-and-enforce-modes) before restarting the affected session. Re-trust changed hook hashes after an upgrade.

For a refusal, use `$session-workspace:harness-doctor` to check activation and identity. Treat each `DIAG` line as an unauthenticated observation.
Use the exit code and `BLOCKED` text to establish refusal. [Denial diagnostics](references/strict-v1.md#denial-diagnostics-diag-line) · [Codex permission boundaries](references/strict-v1.md#codex-permission-boundaries) · [Knowledge capture compatibility](references/strict-v1.md#knowledge-capture-compatibility)

## Reviewed orchestration (schemas 4–6)

When `orchestration.enabled` is true, use
`$session-workspace:workspace-orchestrator`. The normalized workspace plan is
the sole target map; the orchestrator coordinates and every Git mutation runs
in the target executor. The fixed lifecycle requires correlated explicit plan
approval, user confirmation, scheduler-tracked execution, reviewer-authored
explicit audit approval, and separate commit/push/deploy confirmations. Its
freshness windows come from `harness.gates`. Ledger and session-chat records
are machine-verifiable evidence; user confirmations remain conversational and
must never be described as harness-enforced.

## Schema v5: independent environments

Use [environment setup and migration](references/environments.md) for scoped workers, browsers, scheduler routing and shared services. The engine pins scope identity at launch.

## Peer orchestrators in schema 6

Use [peer configuration and ownership](references/environments.md#peer-orchestrators-schema-6) for orchestrator copies and on-demand workers. `workspace status SESSION --json` reports the workers' names, checkouts and owners for one session. Omit the session to inspect them all. [Worker state and visibility](references/environments.md#state-file-and-hidden-workers) covers `XDG_STATE_HOME` and `SESSION_WORKSPACE_HIDDEN_SIZE`.
