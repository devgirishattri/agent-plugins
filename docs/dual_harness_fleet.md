# Dual-Harness Fleet

**Status:** Active reference
**Last updated:** 2026-12-25
**Applies to:** this marketplace (agent-plugins) and the projects that use it

Use synthetic labels such as `ProjectA` and `ProjectB`, and synthetic paths, code
and configuration, in examples.

## Choosing a fleet

See the [project setup guide](session_workspace_plugin_manual.md#1-set-up-a-project).

## Architecture

**Native dual-harness with first-party interoperability.** Claude Code runs
Claude models; Codex CLI runs GPT models; each in its own panes with its own
native auth. Both plugin trees (`plugins/` and the `codex/` mirror),
provider-parity validation, and per-provider hook mechanics are maintained.
Cross-model review diversity comes from routing work between panes via
session-chat and the scheduler, not from swapping backends inside a harness.

## Interop layer to pilot: OpenAI's official Codex plugin for Claude Code

Pilot [`openai/codex-plugin-cc`](https://github.com/openai/codex-plugin-cc) in one Claude orchestrator pane first, and test `rescue` against project hooks, sandbox and permissions before allowing mutation.
Keep session-chat and dedicated native Codex panes for all formal fleet tasks; the plugin must not be assumed to carry a pane's role identity, env, or trust status.

## Roles and coordination

Role ownership is advisory: Workspace does not enforce it, and the provider or
the OS controls file and command access. The orchestrator owns cross-repo
planning, dispatch, review routing and final integration decisions. Executors
own implementation changes only inside their assigned checkout. Reviewers are
read-only for repository and application state.

Reviewers may use plugin-owned coordination writes only where a plugin
explicitly defines the write as coordination state rather than product state:

- sending a session-chat reply;
- recording an audit with `task-done` or `task-block` for a task routed to that reviewer;
- loading context snapshots when the context command permits it.

This exception never covers durable knowledge writes, docs edits, application
files, commits, releases, or destructive cleanup.

Pane identity is the role source. A helper that performs durable writes must
resolve a trusted pane name before writing. For knowledge memory/docs writes,
the plugin-neutral precedence is:

1. `KNOWLEDGE_PANE_NAME`;
2. `SESSION_CHAT_PANE_NAME`;
3. tmux pane `@name`.

Inside tmux, unresolved identity fails closed. Outside tmux, a solo non-fleet
process may proceed when the command explicitly allows solo use.

Scheduler transitions are durable once the ledger update succeeds. A failed
notification after a committed transition is partial success: report the
notification failure, do not rerun the transition, and only send a separate
message if the user authorizes it.

## Verification checks

A reusable fleet setup is accepted only when these checks are green for the
active project:

- pane list and names match the launcher topology;
- helpers resolve from installed plugin cache versions, not stale hardcoded paths;
- shared mailbox, scheduler, and context stores are inherited by all managed panes;
- release validation confirms provider marketplace and command parity where a
  plugin ships both Claude and Codex trees;
- a live message/dispatch/reply loop proves transport, lock handling, and
  correlation IDs under the active sandbox.

## Harness constraint

- **Pane-env invariant.** Startup-env/profile changes require a pane restart;
  never patch a running pane's environment — exports sent to a running agent do
  not reach its process env.

## Reusable asset: agent-CLI edit-fidelity battery

A backend-agnostic 6-task battery for qualifying ANY agent CLI's exact-edit
behavior before a model, backend, or harness change. Reconstruct the battery
by seeding a small repo (config.yaml with three identical env blocks; two near-identical
functions; two service files sharing call sites), then in ONE continuous
session run: T1 scoped config edit (ambiguous siblings), T2
near-identical-function edit, T3 project-wide rename with call sites, T4
stale-file trap (external sed between reads), T5 same-region follow-up
(context retention), T6 wide refactor with per-call-site conditions. Score:
edit rejections, whole-file Write fallbacks, read-retry loops (3+ = bad),
`git diff` correctness/minimality.
