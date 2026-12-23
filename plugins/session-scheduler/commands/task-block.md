---
description: Mark a task blocked; ack the assigner via session-chat
argument-hint: <id> [--force] <reason> | <id> [--generation <N>] --note-file <own draft> [summary]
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

Legal from `created`, `assigned`, or `review` (review rejection). The script rejects other transitions. `--force` overrides and records "forced" in history. To unblock, re-run `/task-assign` (blocked → assigned is legal).

For ordinary inline notes, the helper acknowledges the transition by Chat
after the ledger write. It tries file dispatch first and falls back to
`/send` if needed. A busy assigner can receive a queued acknowledgement.

Use existing grants. Request scoped access only if the provider requires it for this exact helper. Use one literal Bash segment. Never bypass the sandbox or change the authorized actor, route or scope.

Distinguish ledger state, notification outcome and any verified recipient action. See `meta.last_ack` for ordinary inline notifications.

Partial success: if the script warns that the durable ack failed after the transition, the task is already `blocked`. Verify with `/task-status <id>`. `meta.last_ack` records the delivery outcome. The transition already succeeded, so never rerun `task-block`. Also never use --force to repair a notification. Report the partial success. Send a separate exact session-chat message to the assigner only when authorized.
