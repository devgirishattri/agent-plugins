---
description: Reply to an incoming session-chat message with automatic correlation
argument-hint: <pane-name> <message-id> <message>
---

## Instructions

Use existing grants for authorized coordination. Invoke the installed helper
as one literal Bash segment. Request scoped access only if the provider
requires it for that helper. Check prior delivery before retrying.
Skip routine health checks for a known target.

Accept optional `--task <task-id>` before the positional arguments. Pass it
through to the helper; do not infer an ID. Task IDs use letters, digits, `_`
and `-`. Follow the canonical skill for envelope and conflict behavior.

1. Parse the sender pane, incoming lowercase-hex message id, and reply from
   `$ARGUMENTS`. If any is missing, report:
   `Usage: $session-chat:reply <pane-name> <message-id> <message>`.
2. Resolve `PLUGIN_ROOT` from the installed plugin source containing this
   command reference. Do not infer it from cwd or hardcode a cache version.
3. Never type `[re:<id>]` into the reply yourself. Pass the incoming id through
   `--reply-to`; the transport validates it and adds the marker exactly once.
4. For a safe single-line reply, run:

   ```bash
   bash "$PLUGIN_ROOT/scripts/send-message.sh" --reply-to "<message-id>" [--task <task-id>] "<pane-name>" "<message>"
   ```

5. For file dispatch, follow `$session-chat:reply`'s canonical staging
   instructions. Use native `apply_patch` in a private temporary directory or
   your own draft directory in the configured messages store. Preserve the
   verbatim body as data and never interpolate it into shell source.
   Dispatch using the installed `dispatch-to-session.sh` helper with `--reply-to` and the supplied `--task`, if any.
   After a delivered, durable queued or unsubmitted result, the transport consumes eligible
   own-pane drafts unless `SESSION_CHAT_KEEP_DRAFTS=1`. Do not delete retained
   drafts or resend successful messages. Preserve drafts after hard failure.
   Outside that namespace, remove your temporary file with `apply_patch` after
   success.
   Put complete verdicts in one file; corrections identify the replaced message.

6. Relay the transport result or shortest actionable error.
