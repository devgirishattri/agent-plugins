---
description: Send a message to another named tmux pane
argument-hint: <pane-name> <message>
---

## Instructions

Use existing grants for authorized coordination. Invoke the installed helper
as one literal Bash segment. Request scoped access only if the provider
requires it for that helper. Check prior delivery before retrying.
Skip routine health checks for a known target.

Accept optional `--task <task-id>` before the positional arguments. Pass it
through to the helper; do not infer an ID. Task IDs use letters, digits, `_`
and `-`. Follow the canonical skill for envelope and conflict behavior.

`$session-chat:send` is for single-line messages up to 1024 characters by default. Use `$session-chat:dispatch` for multi-line or quoting-sensitive content.
For a response to an incoming message, use `$session-chat:reply` so correlation
is transport-generated rather than manually typed.

1. Parse `$ARGUMENTS`: optional `--priority high` (surfaces before normal messages if queued) and `--ttl <minutes>` (suppress delivery after the window and retain the row for reconciliation) come first; then the target pane name; everything after is the message.
2. If either value is missing, tell the user: `Usage: $session-chat:send <pane-name> <message>`.
3. Resolve `PLUGIN_ROOT` from the installed plugin source containing this
   command reference. Do not infer it from cwd or hardcode a cache version.

4. Run:

   ```bash
   bash "$PLUGIN_ROOT/scripts/send-message.sh" [--priority high] [--ttl <minutes>] [--reply-to <incoming-id>] [--task <task-id>] "<target-name>" "<message>"
   ```

5. Report the ID and exact transport result. `Submitted` means Chat observed the wake in the transcript. The receiving hook supplies the body separately.
6. If there is an error about no name, suggest `$session-chat:whoami <name>`.
7. If the target is not found, suggest `$session-chat:panes`.
8. For single-line or length limits, suggest `$session-chat:dispatch <pane-name> <task prompt>`.
9. For duplicate names, suggest `$session-chat:whoami <name>` in one pane.
10. The body is durable. To avoid duplicate work, do not retry a queued result. Retry only a confirmed failure before enqueue after fixing its cause.
11. For `Unsubmitted` or `Uncertain` (exit 4), keep the ID. Leave the composer untouched. Do not resend or press Enter. See [delivery and recovery](../skills/send/references/delivery.md).
