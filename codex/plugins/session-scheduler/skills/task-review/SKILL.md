---
name: task-review
description: "Submit an assigned task for review. Preserve the reason and evidence for consequential choices in the existing review note."
---

# Task Review

For stage `execute` with a reviewer, only the assigned executor may submit.
For reviewed Git, use `REVIEW <subject> <checks and results>` with the full
commit ID or SHA-256 of the complete change. Keep a draft-only request local.

When drafting a note for a consequential choice, state what you chose,
why, the evidence a reviewer can inspect, and the result or open question.
For example, “Kept the original assignment after the delivery check.
The dispatch receipt is in the task handoff. Reviewer response is pending.”
Use a short ordinary note for a routine handoff. Preserve a note the user
supplies verbatim and the stored note used on a retry. Drafting a note
alone does not request a transition.

For an ordinary dispatch-only retry, supply a note. The helper reuses the latest stored review note when present and otherwise uses the supplied value.
The output labels the note used as `(original review note reused on retry)`.

Resolve the absolute plugin root from this selected skill's installed source
path: it is the directory two levels above this `SKILL.md`. Substitute that
absolute path literally for `<PLUGIN_ROOT>` below; never infer it from the
working directory or hardcode a marketplace cache version.

`SESSION_SCHEDULER_HOME` must already be present in this pane's environment,
inherited when the agent process started (the pane/session launcher sets it —
never export or derive it here). Run exactly one Bash segment (the note is
required — typically a commit SHA or a one-line summary of what to audit), with
no `export` beforehand, no `env` or variable-assignment prefix, and no other
command chained, piped, redirected, or substituted around it:

```bash
bash "<PLUGIN_ROOT>/scripts/task-review.sh" "<task-id>" [--force] "<note>"
```

If the script reports `SESSION_SCHEDULER_HOME` is not set — or the inherited
value differs from the ledger home stated in your assignment — stop and request
a pane relaunch with the correct environment instead of deriving another ledger.

## Transport contract

`task-review` can update the ledger and then perform nested session-chat/tmux
transport to the reviewer and, for an ordinary task, an eligible assigner.
Use existing grants. Request scoped access only if the provider requires it for this exact helper.
Invoke the installed helper as one literal Bash segment. Never bypass the sandbox.

Preserve the recorded role, recipient and authorization. Never use --force to repair transport. On an ordinary task a dispatch-only retry is legal only while
the task is already in `review`, has no successful reviewer-dispatch timestamp,
and the prior dispatch is known to have failed. If dispatch succeeded but
recording its timestamp failed, delivery is ambiguous even though the helper
cannot distinguish that state on a later call: do not retry until recipient or
outbox evidence proves no packet was delivered; never duplicate a delivered
review packet.

For an ordinary assignment with a prompt digest, submission and dispatch-only retries require the matching prompt.
If verification fails, check `task-status` and Chat delivery with the assigner.
Never resend accepted work. Follow [ordinary assignment recovery](../task-assign/references/ledger.md#ordinary-assignment-recovery).

The ordinary transition requires `assigned`. A contracted review requires the assignee, the current generation and its passing verification. Ambiguous contracted delivery requires inspection and owner reconciliation.
The packet and transport records depend on the task type.
An ordinary review routes to a distinct configured reviewer. It includes the note, shared ledger home and the original assignment when the stored prompt passes the read checks. A queued ordinary reviewer dispatch, including status 4, records `queued`. For status 4, involve the user only if staged input still blocks delivery. Never submit a provider choice. The contracted packet contains the task and generation, note, ledger path and review instructions. Its successful dispatch, including status 4, records `contract.review_delivery=delivered`. A reported contract delivery failure marks the task blocked and the phase uncertain. Inspect it and reconcile through the owner.

On an ordinary task, the assigner gets an acknowledgement only when no reviewer
received the request. Otherwise, the verdict notifies the assigner.
`meta.last_ack` records the outcome independently of reviewer-dispatch metadata.
A contracted review dispatches to the reviewer only.
An assigner-ack failure does not undo review or authorize rerunning the transition.
Report the task state, reviewer delivery, and assigner acknowledgement separately.
Do not report work as approved merely because it entered `review`.
The reviewer approves with `$session-scheduler:task-done` or rejects with
`$session-scheduler:task-block`.

For a task with a verification contract, read `../task-contract/SKILL.md`.
Contract assignment accepts only pane, id and one prompt. Review, done and block
require `<id> --generation <N> "<note>"`; only the bound reviewer may complete.
Force never bypasses the contract. Inspect the task first to use its generation.

Only one `task-review` can dispatch for the same task at a time across both providers.
On a busy dispatch, interrupted helper or failed metadata write, inspect task status and Chat delivery before any retry.
A missing timestamp does not prove failure. Never resend uncertain work.
A submitted Chat wake leaves the request queued until a recipient hook processes it.
Use the review request ID to check receipt. The assigner's acknowledgement is separate.
If the reviewer has left, the assigner can inspect `task-block --supersede-review` for an ordinary reviewed execution.
A completed replacement must have its own independent verdict.
