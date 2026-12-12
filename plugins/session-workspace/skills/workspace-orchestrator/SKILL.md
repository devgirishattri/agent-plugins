---
name: workspace-orchestrator
description: Coordinate a schema-v4/v5/v6 session-workspace reviewed Git lifecycle across orchestrator, executor, and reviewer panes. Use for workspace status, plan review, executor dispatch, post-execution review, commit, push, deploy, selftest, prompt preview, or when replacing equivalent project-local orchestration commands.
---

# Workspace Orchestrator

Use this skill only from the configured semantic orchestrator pane. It turns a
validated `schema_version: 4` or `5` `orchestration` block into one provider-neutral
workflow; every repository mutation still runs in the target's configured
executor pane.

## Start here

1. Resolve the normalized plan with `--json`: Claude uses
   `/session-workspace:workspace-plan --json`; Codex uses
   `$session-workspace:workspace-plan --json`.
2. Require `.orchestration.active == true`, `.harness.active == true`, and a
   matching live identity. Claude uses `/session-workspace:harness-status`;
   Codex uses `$session-workspace:harness-status`.
3. Select exactly one normalized target by `id`. Use only its resolved `cwd`,
   `executor`, `reviewer`, remote, branches, deploy strategy, and harness TTLs.
4. Read [references/lifecycle.md](references/lifecycle.md) and execute the
   workflow matching the user's intent.

Stop if the target is absent/ambiguous, identity does not match, a configured
pane is unhealthy, or the plan/config changed after evidence was collected.
Never infer missing coordinates or fall back to a project-local command.

A target executor or reviewer whose plan pane has `"launch": "on_demand"` is
down until you need it, and that is not unhealthy. Start it with `--pane`
before its first packet and close it once its part is done, as in
[references/lifecycle.md](references/lifecycle.md) "On-demand workers". Never
stop or restart the session that holds your own pane.

## Immutable boundary

- Follow this order: status → plan → independent plan
  approval → explicit user confirmation → scheduler assignment → independent
  audit → separately authorized commit → push → deploy.
- Plan approval is a correlated reviewer reply containing an explicit
  `APPROVE` token. For the audit, require a reviewer-authored closing note
  `APPROVE <subject> <request-id> <evidence>`. Verify the current change and
  request with `task-status --approval` and check the evidence independently.
  A dispatch, pane scrape, `task-review` or `task-done` alone cannot authorize a commit.
- Plan and audit evidence expire using the normalized harness
  `plan_review_ttl_minutes` and `audit_ttl_minutes`. Parse `Z` and numeric-offset
  timestamps to epoch seconds before comparing them.
- User confirmations are conversational gates. Report them honestly; neither
  the harness nor scheduler can prove them.
- The orchestrator coordinates only. Commit, fetch, push, checkout, merge, and
  fast-forward alignment are dispatched to and executed by the target executor.
- JSON supplies literals, not executable policy. Project-specific build/test
  requirements still come from the target repository's `AGENTS.md`; include
  them in review and assignment packets without treating them as config code.

Use installed `session-chat` skills for questions and correlated plan review.
Use `session-scheduler` for every implementation assignment. Prefer one
`task-new … --assign` for ready work. Reuse an existing task on recovery.
Check pane health on delivery trouble. The pinned ledger and message archive
hold the evidence. Avoid duplicate packets, parallel logs and routine polling.

## Intent mapping

Natural-language requests map to: status, plan review, executor dispatch,
post-execution review, commit authorization, push authorization, deploy
authorization, selftest, or prompt preview.

Historical project-local names such as `status`, `plan`, `dispatch`, `review`,
`commit`, `push`, `deploy`, `selftest`, and `prompt` map to these workflows.
Do not require the retired aliases to exist.

## References

- [references/lifecycle.md](references/lifecycle.md) — exact gates, packets,
  Git floor, deploy preflight, and evidence rules.
- [references/workspace-json.md](references/workspace-json.md) — schema-v4
  configuration contract and example.

## Peer orchestrators (v6)

Under schema 6 with `peers`, a target has no fixed executor, reviewer or
orchestrator pane (`executor`, `reviewer` and `orchestrator` are null). Use your
own workers on that checkout:

1. Run `workspace status --json`. Select rows whose `worker.owner` is your pane
   name and whose `worker.checkout` equals the target's `environment`.
2. If the role you need is missing, start it:
   `workspace start --checkout ENVIRONMENT --role executor|reviewer [--label L]`.
   Give a label for a second worker of the same role.
3. `[held]` (exit 3) or `[limit]` (exit 1) means you may not start it. Report
   the line. Do not use `--owner`, `--force` or raw tmux.
4. Address, assign to and close tasks with your own workers only
   (`routing.owner`, `task.scope`). Tasks need no `environment` tag.
5. Stop a worker with `workspace stop --worker NAME --confirmed` when it is idle.

Never parse pane names to find workers. Read
`../session-workspace/references/environments.md` "Peer orchestrators (schema 6)".

## Scoped ownership (v5)

Use the normalized target's `orchestrator` as the only owning coordinator. Root
delegates to that local coordinator, which follows the same immutable reviewed
lifecycle. Root delegates to locals through messages, never scheduler assignment.
Local coordinators create tasks with `--meta environment=<id>` for their own
executor/reviewer pair and report results to root through messages. Coordinators
cannot close tasks. For target AGENTS.md and read-only Git evidence, locals request
executor/reviewer reports instead of running queries outside their control cwd;
reviewers independently verify executor evidence. Bind every packet/approval to
target, repository, task and diff revision.
Read `../session-workspace/references/environments.md` before grouped lifecycle use.
