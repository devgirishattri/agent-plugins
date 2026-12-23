---
description: Mark a task done; ack the assigner via session-chat
argument-hint: <id> [--force] [note] | <id> [--generation <N>] --note-file <own draft>
allowed-tools: Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/task-done.sh" *)
---

## Instructions

For stage `execute` with a designated reviewer, only that reviewer can close
the task from `review`. For reviewed Git, verify the exact change and start the
note or own verdict draft with `APPROVE <subject> <request-id> <evidence>`.
Block on incomplete evidence. Approval grants no release permission.

Lead with the result. Add text only for errors or the follow-ups below.

Only the bound reviewer can complete a task with a verification contract (see the `task-contract` skill). The reviewer passes `<id> --generation <N> "<note>"`. `--force` is refused. A bare done status is not acceptance. The script sends no acknowledgement to the assigner (ledger-only), except for `--note-file` (see below).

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

Run the helper as exactly one Bash segment. Use no `export` beforehand and no `env` or variable-assignment prefix. Chain, pipe, redirect, or substitute no other command around it. Parse `$ARGUMENTS` as: first word = task id, then optional flags, rest = note. Pass the note as one quoted argument with its text unchanged. Inside the double quotes escape only `"`, `$`, backticks and backslashes. Leave apostrophes as they are. The flags come before the note: `--note-file PATH`, `--generation N` for a task with a verification contract, and `--force` for any other task. Quote each flag value separately. If the note text itself starts with a flag name, stop and ask, because the helper would read it as the flag.

```
bash "${CLAUDE_PLUGIN_ROOT}/scripts/task-done.sh" "<id>" [flags] "<note>"
```

If the script reports that `SESSION_SCHEDULER_HOME` is not set, stop. Stop also if your inherited value differs from the ledger home stated in your assignment. Resume in a correctly launched pane. Do not derive another ledger.

- Legal from `assigned` or `review` (review approval). The script rejects other transitions. `--force` overrides and records "forced" in history.
- The script records `duration_seconds` (done time minus `started_at`) when the task was assigned at some point.

For ordinary inline notes, the helper acknowledges the transition by Chat
after the ledger write. It tries file dispatch first and falls back to
`/send` if needed. A busy assigner can receive a queued acknowledgement.

Use existing grants. Request scoped access only if the provider requires it for this exact helper. Use one literal Bash segment. Never bypass the sandbox or change the authorized actor, route or scope.

Partial success: if the script warns that the durable ack failed after the transition, the task is already `done`. Verify with `/task-status <id>`. `meta.last_ack` records the delivery outcome. The transition already succeeded, so never rerun `task-done`. Also never use --force to repair a notification. Report the partial success. Send a separate exact session-chat message to the assigner only when authorized.

Distinguish ledger state, notification outcome and any verified recipient action. See `meta.last_ack` for ordinary inline notifications.

Then report the note and the duration, if present.
