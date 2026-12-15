---
description: Dispatch a tracked task to an existing named session
argument-hint: <session-name> <prompt>
---

## Instructions

For an incomplete Scheduler review, reconcile the ledger and delivery.
An authorized owner can relay the exact current packet by file with
`--reply-to <original-request-id>` from task status and no `--task`.
Do not substitute a new request ID or relay a missing or changed packet.

Use existing grants for authorized coordination. Invoke the installed helper
as one literal Bash segment. Request scoped access only if the provider
requires it for that helper. Check prior delivery before retrying.
Skip routine health checks for a known target.

Accept optional `--task <task-id>` before the positional arguments. Pass it
through to the helper; do not infer an ID. Task IDs use letters, digits, `_`
and `-`. Follow the canonical skill for envelope and conflict behavior.

1. Parse `$ARGUMENTS`: optional `--priority high` and `--ttl <minutes>` come first; then the target session name; everything after is the prompt.
2. If either value is missing, tell the user: `Usage: $session-chat:dispatch <session-name> <task prompt>`.
   If this is a response to an incoming message, use `$session-chat:reply`
   instead so the transport records its message id automatically.
3. Resolve `PLUGIN_ROOT` from the installed plugin source containing this
   command reference. Do not infer it from cwd or hardcode a cache version.

4. For file dispatch, follow `$session-chat:dispatch`'s canonical staging
   instructions. Use native `apply_patch` in a private temporary directory or
   your own draft directory in the configured messages store. Preserve the
   verbatim body as data and never interpolate it into shell source.
   Dispatch using the installed `dispatch-to-session.sh` helper.
   After a delivered, durable queued or unsubmitted result, the transport consumes eligible
   own-pane drafts unless `SESSION_CHAT_KEEP_DRAFTS=1`. Do not delete retained
   drafts or resend successful messages. Preserve drafts after hard failure.
   Outside that namespace, remove your temporary file with `apply_patch` after
   success.
   Put complete verdicts in one file; corrections identify the replaced message.

5. Relay the script's `Dispatched task ...` or `Queued dispatch ...` result accurately. Delivery alone does not establish completion.
6. If the target is not found, suggest `$session-chat:panes`.
7. If there is an error about no name, suggest `$session-chat:whoami <name>`.
8. For duplicate names, suggest `$session-chat:whoami <name>` in one pane.
9. If a live timeout is followed by `Queued dispatch ...`, report durable queued success and do not retry. Raise `SESSION_CHAT_VERIFY_TIMEOUT_MS` only when immediate live delivery matters. Retry only a hard failure that did not queue, after fixing its cause.
10. If the output is `Unsubmitted dispatch ...` (exit `4`), report it as **not** delivered: the notification sits unsubmitted in the recipient's input line and its durable copy stays queued. Do not re-dispatch. If still blocked on staged input, ask the user to verify the text and press Enter once if it matches. Use `$session-chat:pane-health <target>` only if delivery remains uncertain.
