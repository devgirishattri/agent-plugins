---
name: session-scheduler
description: "Use a file-backed task ledger to coordinate an orchestrator pane with executor or reviewer panes through session-chat."
---

# Session scheduler

Select the qualified skill for the operation. All participating panes must inherit the same absolute `SESSION_SCHEDULER_HOME`. A missing store stops the helper. Relaunch with the correct environment. Use a unique session-chat pane name and session-chat 0.17.24 or newer.

## Command Set

| Goal | Command |
| --- | --- |
| Create a task | `$session-scheduler:task-new <name> [--meta k=v] [--stage NAME] [--depends-on id1,id2] [--reviewer PANE] [--workflow ID]` |
| Assign a task | `$session-scheduler:task-assign <pane> <task-id> [--eta MIN] [--stage NAME] [--context NAME\|auto] [--reviewer PANE] [--workflow ID] [--force] <prompt>` |
| View tasks | `$session-scheduler:task-status [task-id\|--all\|--pending\|--mine\|--by-stage\|--by-workflow\|--workflow ID]` |
| Dashboard | `$session-scheduler:task-board` |
| Request review | `$session-scheduler:task-review <task-id> [--force] <note>` |
| Mark done | `$session-scheduler:task-done <task-id> [--force] [note]` |
| Mark blocked | `$session-scheduler:task-block <task-id> [--force] <reason>` |
| Clean old tasks | `$session-scheduler:tasks-clean [--older-than 7d] [--status STATUS] [--apply]` |
| Inspect setup | `$session-scheduler:scheduler-doctor` |

Use `$session-scheduler:task-contract` to attach pinned checks to a new task with a distinct reviewer. For `--note-file` or a contracted task, read [verification contracts and reviewer verdicts](references/verdicts.md) before acting.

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

Only `--context NAME` needs an inherited `SESSION_CONTEXT_HOME`. Names match `^[a-z0-9]+(_[a-z0-9]+)*$`. `--context auto` creates `handoffs/<task-id>/<nonce>.md` under the scheduler home. The nonce is 32 lowercase hex characters. An existing file is never overwritten. The ledger records `meta.handoff_file` and `meta.handoff_home` as `"handoff_file"` and `"handoff_home"` under `meta`. Ledger updates use `locks/<id>.lock`. See [ledger, attachments and cleanup](references/ledger.md).

## Transport contract

Request scoped approval for the exact installed helper on the first attempt whenever it can dispatch or notify. Run it as one literal Bash segment. Keep the recorded actor, route, confirmations and generation. Ordinary assignment dispatches before the ledger update. Contracted assignment reserves the attempt and generation first.

| Observation | Next action |
| --- | --- |
| Successful or durably queued dispatch | One packet is already in transport. Do not send it again. For file dispatch exit 4, press Enter once in the named pane. |
| Uncertain assignment or review delivery | Inspect `$session-scheduler:task-status <id>` and recipient or outbox evidence. Use the contract owner's reconciliation procedure for a contracted attempt. |
| Ordinary task in `review`, missing dispatch timestamp | Retry reviewer dispatch only if independent evidence proves the earlier packet never arrived. A missing timestamp alone cannot establish failure. |
| Notification failed after a durable review, done or block | Inspect the ledger. Never rerun the completed transition or use `--force` to repair transport. A separate notification needs authorization. |
| Confirmed hard ordinary assignment failure | Fix the transport cause before retrying. |

Contracted review, completion and blocking require the active `--generation`. Report completion only with valid reviewer admission. For a verdict file, use the reviewer's own draft and let the helper record the event and notify the assigner. Read the durable verdict through `task-status` when delivery is uncertain.

Use [transport outcomes and diagnostics](references/transport.md) for recovery details. `$session-scheduler:tasks-clean` previews by default and deletes only after an explicit, confirmed `--apply`.
