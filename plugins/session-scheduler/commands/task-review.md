---
description: Move an assigned task to review; route its audit packet to the reviewer
argument-hint: <id> [--force] <note> | <id> --generation <N> <note>
allowed-tools: Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/task-review.sh" *)
---

## Instructions

For stage `execute` with a reviewer, only the assigned executor may submit.
For reviewed Git, use `REVIEW <subject> <checks and results>` with the full
commit ID or SHA-256 of the complete change. Keep a draft-only request local.

Lead with the result. Add text only for errors or the follow-ups below. The note is required. For other tasks, summarize what to audit.

When the work included a consequential choice, write the decision, its reason, the evidence and the observed result in the same single-line note. See "Decision notes" in [the scheduler guide](../references/workflow.md#decision-notes). Pass a note that the user supplied verbatim.

**Draft or submit.** Decide this before you run anything. If the user asked only to draft, write, or show a review note, do not run the helper. Show the note and stop. Submit only when authorized by the user or the assignment.

For a task with a verification contract (see the `task-contract` skill), pass `<id> --generation <N> "<note>"` as the assignee. Do this only after a passing `task-contract.sh verify`. `--force` is refused.

`SESSION_SCHEDULER_HOME` must already be present in this session's environment. It is inherited when the agent process started. The pane/session launcher sets it. Never export or derive it here.

Run the helper as exactly one Bash segment. Use no `export` beforehand and no `env` or variable-assignment prefix. Chain, pipe, redirect, or substitute no other command around it. Parse `$ARGUMENTS` as: first word = task id, then optional flags, rest = note. Pass the note as one quoted argument with its text unchanged. Inside the double quotes escape only `"`, `$`, backticks and backslashes. Leave apostrophes as they are. The only flag comes before the note: `--generation N` for a task with a verification contract, `--force` for any other task. Quote each flag value separately. If the note text itself starts with a flag name, stop and ask, because the helper would read it as the flag.

```
bash "${CLAUDE_PLUGIN_ROOT}/scripts/task-review.sh" "<id>" [flags] "<note>"
```

If the script reports that `SESSION_SCHEDULER_HOME` is not set, stop. Stop also if your inherited value differs from the ledger home stated in your assignment. Resume in a correctly launched pane. Do not derive another ledger.

- Ordinary transition and force rules apply to tasks without a verification contract.
- For an ordinary assignment with a prompt digest, submission and dispatch-only retries require the matching prompt.
  If verification fails, check `/task-status` and Chat delivery with the assigner.
  Never resend accepted work. Follow [ordinary assignment recovery](../references/workflow.md#ordinary-assignment-recovery).
- For ordinary reviews the reviewer approves with `/task-done <id> [note]` or rejects with `/task-block <id> <reason>`. A contracted reviewer must pass the current `--generation <N>` after the task ID and provide the approval note or rejection reason.
- On an ordinary task, the assigner gets a one-line "ready for REVIEW" ack only when no reviewer received the request. Otherwise, the verdict notifies the assigner. The ack uses the same durable delivery ladder as `/task-done` and `/task-block`. File-backed dispatch goes first, and a busy assigner gets it queued to its inbox. Inline `/send` is the last-resort fallback. `meta.last_ack` records the outcome. The script sends the ack only the first time the task moves into `review`. A retry (below) never resends it. If the ack fails completely, the script emits a WARN and the task stays in `review`. Never rerun the transition to repair the notification.
- An ordinary review routes to a distinct configured reviewer. It includes the note, shared ledger home and the original assignment when the stored prompt passes the read checks. A queued ordinary reviewer dispatch, including status 4, records `queued`. For status 4, involve the user only if staged input still blocks delivery. Never submit a provider choice. The contracted packet contains the task and generation, note, ledger path and review instructions. Its successful dispatch, including status 4, records `contract.review_delivery=delivered`. A reported contract delivery failure marks the task blocked and the phase uncertain. Inspect it and reconcile through the owner.
- Transport: after the status write, this helper performs nested session-chat/tmux transport (ordinary reviewer dispatch or assigner ack, or reviewer dispatch only for a contracted task). Use existing grants. Request scoped access only if the provider requires it for this exact helper. Use one literal Bash segment. Never bypass the sandbox or change the authorized actor, route or scope.
- Report the actual ledger state, reviewer transport outcome, and any ordinary assigner acknowledgement separately. Verify the reviewer's action through a correlated reply, their receipt or a ledger transition by the bound reviewer. Otherwise report their action as unverified.
- For an ordinary task in `review`, a missing successful dispatch timestamp can also mean delivery succeeded and the timestamp write failed. Check the recipient or outbox before retrying and never duplicate a delivered packet. A dispatch-only retry uses the latest stored review note when present, and the supplied note otherwise. Claude prints `(original review note reused on retry)` only when it actually reuses a stored note. Never use --force to repair a notification. For contracted review, inspect and reconcile an uncertain outcome through the owner.

Only one `task-review` can dispatch for the same task at a time across both providers.
On a busy dispatch, interrupted helper or failed metadata write, inspect task status and Chat delivery before any retry.
A missing timestamp does not prove failure. Never resend uncertain work.
A submitted Chat wake leaves the request queued until a recipient hook processes it.
Use the review request ID to check receipt. The assigner's acknowledgement is separate.
If the reviewer has left, the assigner can inspect `task-block --supersede-review` for an ordinary reviewed execution.
A completed replacement must have its own independent verdict.
