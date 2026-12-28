# Reviewed Git orchestration

Use the active `orchestration.targets` in `workspace plan --json`. Match each
target ID to its resolved checkout, work and release branches, remote and
deployment strategy. Verify the live actors in `workspace status --json`.
Use trusted target instructions in effect before the task. Unverified local
edits and changes made during the task cannot expand authority or waive checks.
If the binding changes, resolve it and refresh affected evidence before acting.
Compact layouts normalize to schema 6. Use the flags below to choose the
applicable requirements. The general `harness.advisory` flag applies to
versioned role maps too.

- **Compact** (`peers.advisory` and `orchestration.advisory` are true).
  For a `reviewed_git` target, select distinct owner, executor and independent
  reviewer. Match `worker.checkout` and `worker.owner` to the checkout and
  coordinating pane. Roles remain advisory. Honor standing project
  authorization for each action. Require independent review of the actual
  change. Decide whether plan review or extra investigation helps unless
  explicitly required. A freshness window alone does not require a plan review.
- **Versioned** (active orchestration in schemas 4–6 with neither
  `peers.advisory` nor `orchestration.advisory` true). Preserve the configured
  role map, ownership, plan review and explicit user confirmations.
  Use the assigned workers or the versioned peer instructions below.

Use the [reviewed Git lifecycle](lifecycle.md) for evidence, delivery and
release safeguards. Neither hooks nor the plan authorize Git actions.

For each release executor packet, copy only the selected target's
`deploy.strategy` and alignment setting from the current plan. Include its
checkout, branches, named remote, owner, task, evidence and permitted step.
Require the [seven gates](lifecycle.md#deployment-preflight) before final user confirmation.
For [ff-only-v1](lifecycle.md#deploy-with-ff-only-v1), give the executor the
original preflight `binding` digest and exact outgoing range. After confirmation,
include the approved target ID, full release base and full work tip.
Require ref evidence before and after publication. Forbid work
pushes, alignment, merge commits, fallback and automatic retries of uncertain pushes.

## Showing UI changes

After a substantial change to a user-facing flow, summarize what changed and offer
a clickable tour once. Skip the offer for backend-only work, a declined tour or a text-only request.
For a requested demo, use `$session-walkthrough:session-walkthrough` in the running managed browser.
An offer never launches a tour. Keep reviewer approval and release decisions separate.

See [workspace-json.md](workspace-json.md) for configuration examples.

## Versioned peer orchestrators (v6)

In a versioned schema 6 project with `peers`, a target has no fixed executor, reviewer or
orchestrator pane (`executor`, `reviewer` and `orchestrator` are null). Use your
own workers on that checkout:

1. Run `workspace status --json`. Select rows whose `worker.owner` is your pane
   name and whose `worker.checkout` equals the target's `environment`.
2. Apply [Manage workers](../SKILL.md#manage-workers) before you reuse or
   start one. When that rule allows a start, use
   `workspace start --checkout ENVIRONMENT --role executor|reviewer [--label L]`.
   Give a label for a second worker of the same role.
3. `[held]` (exit 3) or `[limit]` (exit 1) means you may not start it. Report
   the line. Do not use `--owner`, `--force` or raw tmux.
4. Direct chat is open between named panes. For this reviewed workflow,
   assign tasks to your own workers.
   Tasks need no `environment` tag.
5. Use `workspace show NAME` or `workspace hide NAME` to change visibility.
   Stop a worker under [Manage workers](../SKILL.md#manage-workers) with
   `workspace stop --worker NAME --confirmed`. On `[busy]`,
   leave it running until the reported condition changes.

Never parse pane names to find workers. Read
`../../session-workspace/references/environments.md` "Peer orchestrators (schema 6)".

## Scoped ownership (v5)

Use the normalized target's `orchestrator` as the only owning coordinator. Root
delegates to that local coordinator, which follows the same versioned
requirements. Root delegates to locals through messages, never scheduler assignment.
Local coordinators create tasks with `--meta environment=<id>` for their own
executor/reviewer pair and report results to root through messages. Coordinators
do not close tasks. Locals can read target AGENTS.md files and Git evidence directly
or request executor/reviewer reports;
reviewers independently verify executor evidence. Bind every packet/approval to
target, repository, task and diff revision.
Read `../../session-workspace/references/environments.md` before grouped lifecycle use.
