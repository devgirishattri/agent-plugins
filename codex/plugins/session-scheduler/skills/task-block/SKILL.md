---
name: task-block
description: "Mark a scheduler task blocked (or reject a review) and notify the assigner when possible."
---

# Task Block

For stage `execute` with a reviewer, the executor may block assigned work.
During review the designated reviewer can block it with a concrete reason.

Block from `created`, `assigned` or `review` with a specific reason and the evidence needed to unblock.
Include the relevant location and failing case when available. Reassignment can reopen an ordinary block. A superseded review stays blocked.

Inspect the current task, role, subject and contract. Preserve a supplied note verbatim.
Resolve `<PLUGIN_ROOT>` two levels above this installed skill directory's `SKILL.md`.
Require the launch-inherited `SESSION_SCHEDULER_HOME` to match the assignment.
If missing or different, stop for a relaunch. Never derive or export it.

For a [verification contract](../task-contract/SKILL.md), use its current `--generation N` and role rules.
Only the bound reviewer can approve after the required checks pass. The assignee can block while assigned,
the reviewer while in review. Refresh stale evidence. Omit generation on ordinary tasks.

Run one literal Bash segment without wrappers, prefixes, substitutions, pipes, redirects or chaining.
Use existing grants. Request scoped access only if the provider requires it for this exact helper.
Approval covers transport only. Keep the assigned recipient and permissions.
Choose one inline note or one existing private draft in your pane's own drafts directory. Never mix them.

```bash
bash "<PLUGIN_ROOT>/scripts/task-block.sh" "<id>" [--generation N] "<note>"
bash "<PLUGIN_ROOT>/scripts/task-block.sh" "<id>" [--generation N] --note-file "<own-draft>"
```

Contracted inline notes update the ledger only. A file verdict also records an event and can notify.
Report task ID, state, reason and notification separately. Delivery does not prove recipient action.
After a warning or timeout, inspect `$session-scheduler:task-status <id>` first.
If committed, never rerun the transition or use --force to repair delivery.
Do not duplicate a file verdict with a separate reply.
For files, delivery failures or a refused transition, use [verdict details](../task-assign/references/verdicts.md).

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
bash "<PLUGIN_ROOT>/scripts/task-block.sh" "<id>" --supersede-review "<request>" "<replacement-id>" "<replacement-request>" "<reason>"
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
