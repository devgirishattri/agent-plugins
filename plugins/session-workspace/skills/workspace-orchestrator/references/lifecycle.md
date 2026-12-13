# Reviewed Git Lifecycle

The normalized `workspace-plan --json` target is authoritative throughout a
workflow. Re-run status before each mutating authorization. If its coordinates
or the workspace config changed, discard prior evidence and restart at plan
review.

## Shared packet

Every plan, assignment, audit, and authorization packet includes:

```text
WHAT: exact requested outcome
WHY: user/business reason
WHERE: target id, resolved cwd, and concrete components
WHEN: timing/deadline or n/a
PAST: diagnostics, prior attempts, source verification, and reviewer conditions or n/a
```

Multiline packets use file-backed dispatch or scheduler assignment. A delivered
or durably queued packet is successful and must not be resent merely because a
reply is pending.

## Status

1. Use session-chat pane discovery and health to verify the configured
   orchestrator, target executor, and target reviewer are live and not locked.
   An executor or reviewer whose plan pane has `"launch": "on_demand"` may be
   down; report it as on demand, not missing, and start it as in "On-demand
   workers" before you send it anything.
   In a project with advisory roles or schema 6 with `peers`, the target has no fixed panes. Use the workers
   you own on that checkout (`status --json` rows whose `worker.owner` is your
   pane and `worker.checkout` is the target's `environment`), and start missing
   ones with `workspace start --checkout ENVIRONMENT --role executor|reviewer`.
   Use `workspace show NAME` or `workspace hide NAME` to change visibility.
   In a project with advisory roles, `workspace stop --worker NAME` interrupts immediately.
   In a versioned project, stop an idle worker with `workspace stop --worker NAME --confirmed`.
   On `[busy]` leave it running until the reported condition changes.
2. In a project with advisory roles, confirm the live orchestrator and advisory review
   plan. For versioned projects verify harness status and identity. Run
   harness doctor when identity or hook health is uncertain.
3. Inspect the root read-only. When the orchestrator may read the target checkout,
   use literal Git queries without changing into it. A v5 environment coordinator
   obtains the target's Git evidence from its executor and has its reviewer verify it.
4. Report current branch, dirty state, HEAD, existing local/remote-ref
   divergence, work-to-release and release-to-work counts, and active scheduler
   tasks.
5. Halt downstream actions on missing panes, dirty/incorrect branch state not
   expected by that stage, release ahead of work, or stale/ambiguous evidence.

These checks use existing refs only. An executor preflight refreshes remote refs
before push or deploy.

## Plan review

1. Run status and obtain the applicable target `AGENTS.md` files. A v5 environment coordinator obtains them through its executor and has its reviewer verify the supplied evidence.
2. File-dispatch a read-only `PLAN REVIEW` to the configured reviewer. Include
   the shared packet, complete plan, files, acceptance criteria, verification,
   risks, and exclusions.
3. Wait for its correlated reply. Approval requires an explicit `APPROVE` token
   plus any conditions. `task-done`, delivery, silence, or inferred sentiment
   is insufficient.
4. Record no extra evidence file. The correlated session-chat record is the
   evidence and expires after `plan_review_ttl_minutes`.
5. Stop after approval unless the user explicitly confirms executor dispatch.

Optional: when the plan introduces an interface or has competing designs, the
plan can include a design sketch. The sketch gives the actual caller, the
proposed interface, a simpler alternative, and the observation that would
change the decision. See the
[`design-sketch` skill](../../design-sketch/SKILL.md). Skip it for simple plans.
The sketch adds no approval step and no extra evidence file.

## Executor dispatch and audit

1. Recheck status and the fresh, correlated plan approval. Obtain explicit
   dispatch authorization. Use direct chat for a question or a read-only plan
   check. Use a scheduler task for every implementation assignment.
2. Prefer one `/session-scheduler:task-new` call for ready work. Supply a name,
   `--stage execute --workflow ID --reviewer PANE --meta approval_mode=git`,
   any required environment tag, then `--assign EXECUTOR --prompt TEXT`.
   Use `--prompt-file PATH` for a long packet in your own private chat draft.
   Add `--context auto` before the prompt only if a separate handoff adds value.
   When the user explicitly selects a verification contract, create, attach
   and assign separately. Preserve its generation and admission requirements.
3. Send one self-contained assignment. Include the shared packet, approved
   plan and conditions, repository instructions, scope, acceptance criteria,
   required tests and the boundaries below. Let the executor choose how to
   implement and verify the work within those limits.

```text
Stay inside the configured target cwd.
Do not commit, push, merge, or deploy without a separate authorization.
When implementation and tests finish, call task-review so the configured reviewer receives the audit packet.
Report exact changed paths and verification results.
```

4. The executor records `REVIEW <subject> <checks>` in the task-review note. Agree on one
   exact subject, either the full commit ID or the SHA-256 of the complete change including
   any applicable untracked content. The configured reviewer verifies the same bytes and
   chooses the checks that address the material risks. For strict reads use
   `rg --no-config -n -e PATTERN PATH` or `sed -n '10,30p' FILE` in the assigned checkout.
   Route prohibited checks to the executor. Obtain the whole packet through the scheduler
   when the hook supplies its digest. For an incomplete delivery, check the ledger first.
   When authorized, the owner can forward the unchanged packet once via file dispatch
   with `--reply-to <original-request-id>` from single-task status. Omit `--task`.
   If either the ID or the original packet is missing, stop recovery.
   If recovery fails, report missing evidence and withhold approval.
5. Record an approval as `APPROVE <subject> <request-id> <evidence>` in the task-done note
   or own verdict draft. Otherwise use task-block with a concrete reason. Contracted
   transitions require the current `--generation N` immediately after the task ID.
6. Before any commit authorization, independently recompute the subject. Use
   `/session-scheduler:task-status <id> --approval <request-id> <subject> <audit_ttl_minutes>`
   with the current request and normalized TTL. Check the structured reviewer, task, generation,
   timestamp and subject. Verify `reviewer_evidence` against the required results and unresolved
   conditions. The helper cannot judge free text or run the checks for you. A changed target invalidates
   affected approval. A done receipt or an informal reply cannot replace this
   check. Retain the contract admission and explicit user gates below.

If delivery is uncertain, inspect the existing task and receipt before retrying.
Do not send a second implementation packet via chat. Reassign a blocked task
when the scope is unchanged and authorized. For a distinct corrective task,
use the same workflow with `--meta fix_of=ORIGINAL_ID`. Read `task-status --workflow ID`
to resolve the chain. Check on a new message, a missed ETA or a decision
point. Report the latest work and outstanding blockers without treating
a linked correction as approval of the original task.

## On-demand workers

A target executor or reviewer whose normalized plan pane has
`"launch": "on_demand"` runs only while it has work. `<session>` below is the
plan session that holds the pane.

1. Just before its first packet or scheduler assignment, start it with
   `workspace start <session> --pane <pane>` and wait for `[ready]`: the
   reviewer before plan review and again before the audit, the executor before
   the assignment and before each authorized commit, push, or deploy step.
   `[kept]` means it is already running.
2. On `[not ready]`, the pane is running. Its agent did not keep an input line
   on screen, or it shows a choice. Read the pane: a first-run question such
   as folder trust needs the user.
   Do not dispatch until a later start reports `[ready]`.
3. A started worker has an empty conversation. Every packet must stand alone;
   the shared packet, the scheduler task, and the session-chat archive are the
   record, never the worker's memory of an earlier step.
4. Close it with `workspace stop <session> --pane <pane> --confirmed` once its
   part is done: the reviewer after it has replied to a plan review or closed
   the task with its verdict, the executor after the audit closes its task and
   after each authorized step it ran. Leave a worker running when its next
   step follows right away.
5. `[busy] ... left running` (exit 1) names why: a task still `assigned` to
   it, a task it reviews in `review`, unread messages, or a running turn.
   Leave it and check again later. Never pass `--force`; that is the user's
   override, and the harness denies it.
6. Never stop or restart the session that holds your own pane, or `all`,
   `--all`, or an environment that covers it. The harness denies it under
   `orchestrator.self_stop`: it would end your own turn and leave the workers
   you started without a coordinator.

## Commit

For a task with a verification contract, require a fresh successful
`task-contract inspect <id> --fresh` before authorizing the commit preflight. It checks
the actual current source, generation, receipt and independent reviewer
admission. A ledger `done` value or old helper's closing note cannot substitute.
After committing, use `task-contract inspect <id> --committed` before push or
deployment preflight. That mode requires three things. The tree is clean and holds exactly the
reviewed file bytes. The check specification is unchanged. The verified base is
an ancestor of the resulting commit. If files differ, evidence expires, or a check
is unavailable, stop and obtain fresh verification/review. Never rewrite an
admission to make it fit a new revision.

These checks add evidence requirements; all existing explicit approval and
authorization gates below still apply. They do not authorize commit or push.

Requires a user-explicit commit request and fresh audit approval.

Dispatch the executor to verify the work branch and pending reviewed changes,
then commit only that reviewed scope using repository conventions. The packet
explicitly forbids push, release checkout, merge, and deploy. Require the commit
SHA, final status, and recent log. Commit authorization never implies push.

## Push

Requires a separate user-explicit push request after commit.

1. Dispatch a read-only executor preflight that refreshes the configured remote.
   The preflight proves four facts. The current branch is the work branch. The tree
   is clean. Local work is ahead of `<remote>/<work>`. Local work is not behind it.
2. Show the exact outgoing commits and obtain final user confirmation.
3. Dispatch only a normal `git push <remote> <work_branch>`. Require the pushed
   SHA and empty post-push ahead/behind output.

Never force, use a leading `+`, delete a ref, bypass hooks, or infer deploy
authority.

## Deploy: `merge-no-ff-v1`

Requires a separate user-explicit deploy request. Every command runs in the
executor pane.

The read-only executor preflight refreshes the configured remote and proves all
six gates:

1. work and release branches exist locally and at the configured remote;
2. release-to-work contains at least one commit to ship;
3. work-to-release is empty (release is not ahead of work);
4. local work exactly equals its remote ref;
5. local release exactly equals its remote ref;
6. the working tree is clean.

Show the exact commits and obtain final user confirmation. The executor may
then take these steps. Push the work ref normally. Check out release without `-B`.
Update release only by fast-forward. Merge work into release with `--no-ff`.
Push release normally. The executor returns to work afterwards.

When `align_work_after_release` is true, the executor may fast-forward work to
the exact newly-created release merge commit and push work normally. It must use
`--ff-only`; if that is impossible, stop and report without merge, rebase,
reset, or force. When false, report the expected release-ahead-of-work state.

The fixed Git floor permits only these operations: fetch/status/read checks,
commit on work, normal pushes of the configured work/release refs, the reviewed
`--no-ff` work-to-release merge, and optional `--ff-only` alignment. Never force,
delete a ref, rewrite history, use `checkout -B` on release, or bypass verification.
The strict-v1 hook does not refuse these executor Git commands. Put the floor
in every executor packet, and describe it as this workflow's contract, never
as harness enforcement. The one exception is a lane: a schema-v5 environment
that declares `branch`. There the hook holds the executor to that branch
(`git.lane_ref`). Commit and push of the work branch still work; deploy to the
release branch is refused. Merge lanes into the release branch in the main
checkout instead (see the environments reference, Lane branches).

## Selftest and prompt preview

Selftest checks the plan, workspace doctor, configured pane health and ledger
readability. For versioned projects also check harness identity and harness
doctor. For projects with advisory roles, verify advisory roles and the current worker
assignments. Keep the check read-only.

Prompt preview formats the selected workflow packet. The packet holds the target,
required evidence, acceptance criteria, verification, reply contract, and
prohibitions. Prompt preview labels the packet `UNSENT`. It performs no dispatch
and no ledger write.

## Evidence taxonomy

Machine-verifiable: validated plan coordinates, pane identity/health, correlated
review replies, scheduler state/history/authorship, TTL calculations, and Git
preflight output. Conversational only: the user's dispatch, commit, push, and
deploy confirmations. Never claim the harness enforces those confirmations.
