# Session scheduler

Track delegated implementation and durable reviews here. Use direct messages for a simple question. All participating panes must inherit the same absolute `SESSION_SCHEDULER_HOME`. A missing store stops the helper. Relaunch with the correct environment. Use a unique session-chat pane name and session-chat 0.17.24 or newer.

## Command Set

| Goal | Command |
| --- | --- |
| Create a task | `$session-scheduler:task-new <name> [--meta k=v] [--stage NAME] [--depends-on id1,id2] [--reviewer PANE] [--workflow ID]` |
| Assign a task | `$session-scheduler:task-assign <pane> <task-id> [--eta MIN] [--stage NAME] [--context NAME\|auto] [--reviewer PANE] [--workflow ID] [--force] <prompt>` |
| View tasks | `$session-scheduler:task-status [task-id\|--all\|--pending\|--mine\|--by-stage\|--by-workflow\|--workflow ID]` |
| Dashboard | `$session-scheduler:task-status --board` |
| Request review | `$session-scheduler:task-review <task-id> [--force] <note>` |
| Mark done | `$session-scheduler:task-done <task-id> [--force] [note]` |
| Mark blocked | `$session-scheduler:task-block <task-id> [--force] <reason>` |
| Clean old tasks | `$session-scheduler:tasks-clean [--older-than 7d] [--status STATUS] [--apply]` |
| Inspect setup | `$session-scheduler:task-status --doctor` |

Use `$session-scheduler:task-contract` to attach pinned checks to a new task with a distinct reviewer. For `--note-file` or a contracted task, read [verification contracts and reviewer verdicts](verdicts.md) before acting.

## Assignment and audit

For ready work, append `--assign PANE [--eta MIN] [--context NAME|auto]` and
one final `--prompt TEXT` or `--prompt-file ABSOLUTE_OWN_DRAFT` to `task-new`.
Creation and delivery are separate. Keep the returned ID even if delivery fails.
Check the task and recipient before assigning that ID again. Attach any explicitly
requested verification contract before assigning, using separate calls.

At stage `execute` with a designated reviewer, only the assigned executor can
submit and only the independent reviewer can approve. Force cannot skip this.
For a reviewed Git workflow, set `--meta approval_mode=git` at creation and
use `REVIEW <subject> <checks>` and `APPROVE <subject> <request-id> <evidence>`.
The owner checks freshness and actual results against the exact change.
Apply existing project authorization. A verdict cannot grant permission.
Reassign blocked work or link a separate correction with the same workflow and
`--meta fix_of=<original-id>`. Links never close the original task.

## Lifecycle

| Current state | Allowed next states |
|---|---|
| `created` | `assigned`, `blocked` |
| `assigned` | `review`, `done`, `blocked`, `assigned` (reassignment) |
| `review` | `done` (approve), `blocked` (reject) |
| `blocked` | `assigned` |

Other transitions are rejected with the current status and legal next steps.
For legacy tasks, `--force` or `SESSION_SCHEDULER_FORCE=1` overrides this gate and records "forced" in history.
These overrides never bypass verification contracts.

An ordinary prerequisite must normally be done. A contracted prerequisite needs valid admission even with `--force`. Record consequential choices, reasons, evidence and outcomes in the existing review or reconciliation note. Coordinate assignments to one task serially.

Only `--context NAME` needs an inherited `SESSION_CONTEXT_HOME`. Names match `^[a-z0-9]+(_[a-z0-9]+)*$`. `--context auto` creates `handoffs/<task-id>/<nonce>.md` under the scheduler home. The nonce is 32 lowercase hex characters. An existing file is never overwritten. The ledger records `meta.handoff_file` and `meta.handoff_home` as `"handoff_file"` and `"handoff_home"` under `meta`. Ledger updates use `locks/<id>.lock`. See [ledger, attachments and cleanup](ledger.md).

## Transport contract

Use existing grants. Request scoped access only if the provider requires it for this exact helper. Run it as one literal Bash segment. Keep the recorded actor, route, confirmations and generation. Ordinary assignment dispatches before the ledger update. Contracted assignment reserves the attempt and generation first.

| Observation | Next action |
| --- | --- |
| Successful or durably queued dispatch | One packet is already in transport. Do not send it again. For status 4, involve the user only if staged input still blocks delivery. Never submit a provider choice. |
| Uncertain assignment or review delivery | Inspect `$session-scheduler:task-status <id>` and recipient or outbox evidence. Use the contract owner's reconciliation procedure for a contracted attempt. |
| Ordinary task in `review`, missing dispatch timestamp | Retry reviewer dispatch only if independent evidence proves the earlier packet never arrived. A missing timestamp alone cannot establish failure. |
| Notification failed after a durable review, done or block | Inspect the ledger. Never rerun the completed transition or use `--force` to repair transport. A separate notification needs authorization. |
| Confirmed hard ordinary assignment failure | Fix the transport cause before retrying. |

Contracted review, completion and blocking require the active `--generation`. Report completion only with valid reviewer admission. For a verdict file, use the reviewer's own draft and let the helper record the event and notify the assigner. Read the durable verdict through `task-status` when delivery is uncertain.

Use [transport outcomes and diagnostics](transport.md) for recovery details. `$session-scheduler:tasks-clean` previews by default and deletes only after an explicit, confirmed `--apply`.
