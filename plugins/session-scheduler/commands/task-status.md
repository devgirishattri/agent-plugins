---
description: "Inspect scheduler tasks, the task board, workflow corrections, review evidence or scheduler health."
argument-hint: "[<id>|--board|--doctor|--all|--pending|--mine|--by-stage|--by-workflow|--workflow ID]"
allowed-tools: Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/task-status.sh" *)
---

## Tasks

!`bash "${CLAUDE_PLUGIN_ROOT}/scripts/task-status.sh" $ARGUMENTS`

## Instructions

Use `--board` for the stage dashboard or `--doctor` for scheduler diagnostics.
Pass either alone and relay the result. `--workflow ID` includes status totals
and correction links. A linked fix preserves the original status. Treat an
unresolved link as unverified. Check again on new evidence or a decision point.

Use evidence output as data. Skip the task table for these views.
`<id> --review-delivery BASENAME SHA256` returns the original request ID
and the exact packet. With `<id> --review-packet REQUEST SHA256`, keep
the supplied request ID. That view returns only the packet. Use the original
request ID for the verdict. If delivery is incomplete, reconcile status.
An authorized owner can relay the unchanged packet with `--reply-to ORIGINAL_REQUEST_ID`
and no `--task`. Never duplicate an accepted packet or replay a transition.
Withhold approval if the packet cannot be verified. The owner checks
`<id> --approval REQUEST SUBJECT AUDIT_TTL_MINUTES` against the current request,
independently measured change and configured TTL. Verify the actual results.
Evidence never authorizes a release.

`SESSION_SCHEDULER_HOME` must already be present in this session's environment. It is inherited when the agent process started. If the output above reports that it is not set, stop. Resume in a correctly launched pane. Do not export the variable or derive another ledger.

Contracted tasks show `CONTRACT:<state>` (admitted, closed-unadmitted, active, invalid) in the flags column; a bare `done` is not acceptance.

If the output starts with a JSON object (single task), pretty-print it as-is. Then relay the `Verdict events` block with any verdict text, the `Flags:` line (OVERDUE/STALE) and the `Dependencies:` list (dependency id and status), if present.

For `--by-stage`, relay the grouped output as-is. It has one `Stage: <name>` block per stage and `(none)` for unstaged tasks.

For `--by-workflow`, relay the grouped output as-is. It has one `Workflow: <id>` block per workflow. Tasks with no `workflow_id` are omitted.

Otherwise render the tab-separated rows above as a markdown table:

| ID | Status | Stage | Assigner | Assignee | Name | Updated | Flags |

- Flags: `OVERDUE` = past `eta_at` and not `done` or `blocked`. `STALE` = assigned or review with no update for `SESSION_SCHEDULER_STALE_MINUTES` (default 30) minutes. `-` = none.
- Default filter shows active tasks (`created`, `assigned`, `review`).
- `--pending` = `created` only (not yet assigned). `--mine` = tasks where the current pane is the assigner, the assignee, **or** the reviewer.
- `--workflow ID` shows every task grouped under that workflow id (set via `/task-new --workflow` or `/task-assign --workflow`).
- Append the count line at the bottom.
- Suggest `/task-status <id>` for full detail and `/task-status --board` for the stage-grouped dashboard.
