---
description: Mark a task blocked; ack the assigner via session-chat
argument-hint: <id> [--force] <reason> | <id> [--generation <N>] --note-file <own draft> [summary] | <id> --supersede-review <request> <replacement> <new-request> <reason>
allowed-tools: Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/task-block.sh" *)
---

## Instructions

For stage `execute` with a reviewer, the executor may block assigned work.
During review the designated reviewer can block it with a concrete reason.

Lead with the result. Add text only for errors or the follow-ups below. The reason is required.

For a task with a verification contract (see the `task-contract` skill), pass `<id> --generation <N> "<reason>"`. The assignee passes it while the task is assigned. The reviewer passes it while the task is in review. `--force` is refused. The script sends no acknowledgement to the assigner (ledger-only), except for `--note-file` (see below).

Use a short inline verdict when it carries the complete evidence. For long or
multiline verdicts use `--note-file <your draft>` in your own private Chat drafts.
Put `--generation <N>` before that option on contracted tasks.
The helper verifies and copies the draft, then records a verdict event with
the transition. It sends the assigner the verdict with `[task:<id>] [event:<event>]`.
Do not duplicate it with a separate `[re:]` reply.
Check `/task-status <id>` for the full verdict and notification state.
A pending notification is unconfirmed. The limit is
`SESSION_SCHEDULER_NOTE_MAX_BYTES` (default 65536).
Only an unchanged draft is eligible for removal.

`SESSION_SCHEDULER_HOME` must already be present in this session's environment. It is inherited when the agent process started. The pane/session launcher sets it. Never export or derive it here.

Run the helper as exactly one Bash segment. Use no `export` beforehand and no `env` or variable-assignment prefix. Chain, pipe, redirect, or substitute no other command around it. Parse `$ARGUMENTS` as: first word = task id, then optional flags, rest = reason. Pass the reason as one quoted argument with its text unchanged. Inside the double quotes escape only `"`, `$`, backticks and backslashes. Leave apostrophes as they are. The flags come before the reason: `--note-file PATH`, `--generation N` for a task with a verification contract, and `--force` for any other task. Quote each flag value separately. If the reason text itself starts with a flag name, stop and ask, because the helper would read it as the flag.

```
bash "${CLAUDE_PLUGIN_ROOT}/scripts/task-block.sh" "<id>" [flags] "<reason>"
```

If the script reports that `SESSION_SCHEDULER_HOME` is not set, stop. Stop also if your inherited value differs from the ledger home stated in your assignment. Resume in a correctly launched pane. Do not derive another ledger.

Legal from `created`, `assigned`, or `review` (review rejection). The script rejects other transitions. `--force` overrides and records "forced" in history. To reopen an ordinary block, re-run `/task-assign` (blocked → assigned is legal).

For ordinary inline notes, the helper acknowledges the transition by Chat
after the ledger write. It tries file dispatch first and falls back to
`/send` if needed. A busy assigner can receive a queued acknowledgement.

Use existing grants. Request scoped access only if the provider requires it for this exact helper. Use one literal Bash segment. Never bypass the sandbox or change the authorized actor, route or scope.

Distinguish ledger state, notification outcome and any verified recipient action. See `meta.last_ack` for ordinary inline notifications.

Partial success: if the script warns that the durable ack failed after the transition, the task is already `blocked`. Verify with `/task-status <id>`. `meta.last_ack` records the delivery outcome. The transition already succeeded, so never rerun `task-block`. Also never use --force to repair a notification. Report the partial success. Send a separate exact session-chat message to the assigner only when authorized.

## Recover an abandoned review

Only the original assigner can supersede a review of an `execute` task without a contract.
Before recovery, verify every writer on this ledger runs Scheduler 0.10.1 or later.
Earlier writers can reopen the blocked record or overwrite its request ID.
Inspect both records with `task-status <id>`. Verify the original reviewer has left.
A live or reused reviewer name or an unknown pane inventory stops recovery.
Use the current `meta.review_request_msg_id` on each record.
An acknowledgement to the assigner gives no evidence of reviewer receipt.

The original task must still be in review after submission by its executor.
A different independent reviewer must have completed a separate task in the same workflow for the same owner.
In Git mode verify the same reviewed subject and the replacement's own request-bound approval.
Otherwise the helper compares the exact submission notes. The owner must verify the same work and evidence.
Generic matching notes alone cannot establish that both reviewers examined the same change.
Record the evidence that links the two tasks in the reason.
Use the recovery option alone, with the reason in one quoted argument.

```bash
bash "${CLAUDE_PLUGIN_ROOT}/scripts/task-block.sh" "<id>" --supersede-review "<request>" "<replacement-id>" "<replacement-request>" "<reason>"
```

The helper checks both packets against their dispatch digests.
An older record without a digest requires its exact private Chat dispatch copy in the inherited shared mailbox.
A missing request ID or missing or changed evidence prevents supersession.
Keep the record open. Report the gap and inspect Chat delivery with the original sender.
Never infer an ID from an acknowledgement, reconstruct a packet or resend uncertain work.
If the original reviewer is unavailable, track the independent outcome on a separate task in the same workflow.

This records the link in `meta.review_supersession`, preserves history and permanently blocks the old task.
It grants no approval and leaves the replacement and Chat queues unchanged.
Handle an outstanding Chat request separately as its sender.
Dependencies still point to the blocked task. They gain no approval.
The owner can create a new dependent task with `--depends-on <replacement-id>` after verifying all prerequisites.
Preserve any other dependency IDs and keep a record of the earlier task.
For a contracted review, use the contract owner's reconciliation procedure.
