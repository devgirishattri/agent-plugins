---
name: task-resource
disable-model-invocation: true
description: "Explicitly reserve a named project resource, inspect the FIFO queue, cancel, release after cleanup or recover a failed owner's reservation."
---

# Task resource

Use this optional operation for a shared suite, build, disposable database or browser.
Agree on one name for the same resource in this project's Scheduler store.
Use 1–64 lowercase letters, digits, underscores or hyphens. Start with a letter or digit.
Reservations coordinate participating tasks. They grant no permission to run a job or perform cleanup.
The helper operates only on local records. It starts no work, sends no messages and changes no task stage.

Use the inherited absolute `SESSION_SCHEDULER_HOME`. If missing or wrong, stop and request a correct relaunch.
Never derive or export a replacement. Use existing grants.
The helper needs Python 3, jq, Bash and a verified named tmux pane.
Substitute the installed directory two levels above this `SKILL.md` for `<PLUGIN_ROOT>`.
Run one literal Bash segment per invocation. Use no wrapper, environment prefix, pipe, chain, redirection or substitution.

## Request a turn

```bash
bash "<PLUGIN_ROOT>/scripts/task-resource.sh" status NAME
bash "<PLUGIN_ROOT>/scripts/task-resource.sh" acquire NAME TASK
bash "<PLUGIN_ROOT>/scripts/task-resource.sh" acquire NAME TASK --generation TICKET
bash "<PLUGIN_ROOT>/scripts/task-resource.sh" renew NAME TASK --generation GRANT
bash "<PLUGIN_ROOT>/scripts/task-resource.sh" cancel NAME TASK --generation TOKEN
```

The assignee of an assigned task or the reviewer during review can request a turn.
Use a task with a named assigner. Start with `acquire NAME TASK`. Read the JSON result.

- Only `granted` authorizes starting the reserved turn. Save its `generation` as GRANT.
- For `queued`, save `generation` as TICKET. Check `status` when ready to work.
  When the state is `ready` and your ticket heads `queue`, repeat `acquire` with TICKET.
  The grant has a fresh generation. No message to the previous owner is needed.
- `held` identifies an existing reservation. Repeating a request never starts another turn.
  Only the current holder can `renew`. Renewal updates the timestamp. Reservations never expire.
- Cancel a queued ticket with its generation. The bound assigner can also cancel a stranded ticket.
  Cancelling a grant returns `cancelling` and keeps the grant until cleanup succeeds.

## Finish safely

Check the exact resource, task, pane and generation before touching any fixture.
Verify the active grant with `renew` or confirm `cancelling` with `cancel` before cleanup.
Check actual process and fixture ownership separately. Use only authorized cleanup.
If cleanup fails or ownership is uncertain, keep the reservation and report the blocker.

```bash
bash "<PLUGIN_ROOT>/scripts/task-resource.sh" release NAME TASK --generation GRANT --cleanup-confirmed CLEAN
bash "<PLUGIN_ROOT>/scripts/task-resource.sh" recover NAME TASK --generation GRANT --owner-fenced FENCE --cleanup-confirmed CLEAN [--reconciled CHECK]
```

Each evidence argument is a separate lowercase SHA-256 digest of a verified observation for this resource, task and grant.
Keep evidence private. The helper records the caller's attestation. It cannot verify external observations.

- The current holder releases before submitting, completing or reassigning the task.
  Supply CLEAN only after verifying cleanup and readiness for the next owner.
- On owner failure, only the original task assigner can recover. Inspect the grant and original job first.
  Verify the old job has stopped or cannot affect the resource again. Record that observation as FENCE.
  Then verify cleanup and supply CLEAN.
- A live holder with the current assignment cannot be displaced.
  If the pane survives a task transition, also supply CHECK documenting the changed assignment and prior job identity.
  A tmux restart at the same socket also requires CHECK. Verify the old server and job independently.
  A different socket cannot recover the grant.

Treat `quarantined`, a stale timestamp, silence or a timeout as a reason to inspect.
Never infer cleanup from task status or a missing pane. Do not bypass a stale queue head.
Exit 2 reports `denied` or `unknown`. Inspect `status` after uncertain results before retrying.
If records are damaged, stop and have the authorized owner reconcile the ledger with actual resource use.
Never reset a queue to make it appear free.

Records live under `resources/NAME/state.json` in the inherited store.
Cleanup retains holder and waiter tasks. Resolve open reservations before downgrading to an older Scheduler.
