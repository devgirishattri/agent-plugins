# Reviewed Git orchestration

Use `workspace plan --json` and `workspace status --json`. Require an
active `orchestration` plan. Select one target by ID, confirm the live
orchestrator and use the resolved directory, branches, remote, deployment
strategy and `orchestration.gates`. Route repository changes to its executor.

- For a `reviewed_git` project, check `peers.advisory` and
  `orchestration.advisory`. The role harness stays inactive. Choose distinct
  executor and reviewer workers for the target checkout. Check their
  `worker.checkout` and `worker.owner` in status. Start missing workers
  using `workspace start --checkout ID --role executor` or `--role reviewer`.
  Approval checks are workflow instructions. No hook enforces them.
- For versioned `orchestration` in schemas 4–6, require `harness.active` and
  a matching live identity from `workspace harness-status`. Use the assigned
  workers or the versioned peer instructions below.

Follow [the lifecycle gates](lifecycle.md) for the requested action.

Stop if the target is absent/ambiguous, identity does not match, a configured
pane is unhealthy, or the plan/config changed after evidence was collected.
Never infer missing coordinates or fall back to a project-local command.

A target executor or reviewer whose plan pane has `"launch": "on_demand"` is
down until you need it, and that is not unhealthy. Start it with `--pane`
before its first packet and close it once its part is done, as in
[lifecycle.md](lifecycle.md) "On-demand workers". Never
stop or restart the session that holds your own pane.

## Showing UI changes

After a substantial change to a user-facing flow, summarize what changed and offer
a clickable tour once. Skip the offer for backend-only work, a declined tour or a text-only request.
For a requested demo, use `$session-walkthrough:session-walkthrough` in the running managed browser.
An offer never launches a tour. Keep reviewer approval and release decisions separate.

## Immutable boundary

- Follow this order: status → plan → independent plan
  approval → explicit user confirmation → scheduler assignment → independent
  audit → separately authorized commit → push → deploy.
- Plan approval is a correlated reviewer reply containing an explicit
  `APPROVE` token. For the audit, require a reviewer-authored closing note
  `APPROVE <subject> <request-id> <evidence>`. Verify the current change and
  request with `task-status --approval` and check the evidence independently.
  A dispatch, pane scrape, `task-review` or `task-done` alone cannot authorize a commit.
- Plan and audit evidence expire using the plan’s `orchestration.gates` fields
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

- [lifecycle.md](lifecycle.md) — exact gates, packets,
  Git floor, deploy preflight, and evidence rules.
- [workspace-json.md](workspace-json.md) — schema-v4
  configuration contract and example.

## Versioned peer orchestrators (v6)

In a versioned schema 6 project with `peers`, a target has no fixed executor, reviewer or
orchestrator pane (`executor`, `reviewer` and `orchestrator` are null). Use your
own workers on that checkout:

1. Run `workspace status --json`. Select rows whose `worker.owner` is your pane
   name and whose `worker.checkout` equals the target's `environment`.
2. If the role you need is missing, start it:
   `workspace start --checkout ENVIRONMENT --role executor|reviewer [--label L]`.
   Give a label for a second worker of the same role.
3. `[held]` (exit 3) or `[limit]` (exit 1) means you may not start it. Report
   the line. Do not use `--owner`, `--force` or raw tmux.
4. Direct chat is open between named panes. For this reviewed workflow,
   assign tasks to your own workers (`routing.owner`, `task.scope`).
   Tasks need no `environment` tag.
5. Use `workspace show NAME` or `workspace hide NAME` to change visibility.
   Use `workspace stop --worker NAME --confirmed` when idle. On `[busy]`,
   leave it running until the reported condition changes.

Never parse pane names to find workers. Read
`../../session-workspace/references/environments.md` "Peer orchestrators (schema 6)".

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
Read `../../session-workspace/references/environments.md` before grouped lifecycle use.
