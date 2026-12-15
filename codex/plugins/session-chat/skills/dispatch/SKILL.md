---
name: dispatch
description: "Send one tracked, file-backed task or multiline message to a named tmux pane."
---

# Dispatch

For an incomplete Scheduler review, reconcile the ledger and delivery.
An authorized owner can relay the exact current packet by file with
`--reply-to <original-request-id>` from task status and no `--task`.
Do not substitute a new request ID or relay a missing or changed packet.

Use existing grants for authorized coordination. Invoke the installed helper
as one literal Bash segment. Request scoped access only if the provider
requires it for that helper. Check prior delivery before retrying.
Skip routine health checks for a known target.

Accept optional `--task <task-id>` before the positional arguments. Preserve
this association when calling the helper; do not infer a task ID. Task IDs use
letters, digits, `_` and `-`. The helper adds the leading task token after any
reply token. Later quoted tokens remain body text.

Resolve `PLUGIN_ROOT` from this selected skill's installed source path: it is
the directory two levels above this `SKILL.md`. Use that absolute path; never
infer it from cwd or hardcode a marketplace cache version.

After options, parse the first argument as the target pane name and the rest as the task prompt. If either is missing, tell the user:

```text
Usage: $session-chat:dispatch <pane-name> <task prompt>
```

For ordinary responses to an incoming session-chat message or dispatch, use
`$session-chat:reply <pane> <incoming-id> <message>` instead so reply
correlation cannot be omitted.

A named agent can receive a dispatch directly across roles and projects. The recipient keeps its own permissions. For large files and custom mailboxes see [message files](references/message-files.md).

Stage the prompt as data, never as shell source:

Use your private `drafts/<pane-name>/` in the shared messages store
or a fresh private temporary directory. Keep the full body intact and use a fresh filename.
To read past a preview, use the full delivery path from the hook. For task
decisions check the Scheduler copy. Leave transport and ledger files alone.

1. Use `apply_patch` to add `<draft-path>` with the verbatim prompt body.
   Never embed prompt text in a shell heredoc, `echo`, `printf`, command
   substitution, or an interpreter `-c` string.
2. Run:

   ```bash
   bash "$PLUGIN_ROOT/scripts/dispatch-to-session.sh" [--priority high] [--ttl <minutes>] [--reply-to <incoming-id>] [--task <task-id>] "<target>" "<draft-path>"
   ```

3. After a delivered, durable queued or unsubmitted result, the transport removes eligible
   own-pane drafts and reports `Removed delivered draft: <path>`.
   Do not delete a retained draft yourself or resend a successful message.
   `SESSION_CHAT_KEEP_DRAFTS=1` opts out of consumption.
   Keep the draft after a hard failure, fix the cause, then retry.
   Outside the own-draft namespace, remove your temporary file with `apply_patch`
   only after success, then remove the empty temporary directory.

Put a complete task or review packet in one draft. Send corrections as a full
replacement that identifies the earlier message. A cleanup `NOTE` does not undo
delivery: changed or ineligible source files remain for explicit later cleanup.

If tmux is not active, explain that dispatch requires running Codex inside tmux.
If the target is not found, suggest `$session-chat:panes`. If this pane has no name, suggest `$session-chat:whoami <name>`.
Relay the script's `Dispatched task ...` or `Queued dispatch ...` result accurately. Delivery alone does not establish completion.
If the output reports multiple panes named the same target, tell the user to rename one pane with `$session-chat:whoami <name>`.
If a live timeout is followed by `Queued dispatch ...`, report durable queued success and do not retry. Raise `SESSION_CHAT_VERIFY_TIMEOUT_MS` only when immediate live delivery matters. Retry only a hard failure that did not queue, after fixing its cause.
If the output is `Unsubmitted dispatch ...` (exit `4`), report it as **not** delivered: the notification sits unsubmitted in the recipient's input line and its durable copy stays queued. Do not re-dispatch. If still blocked on staged input, ask the user to verify the text and press Enter once if it matches. Use `$session-chat:pane-health <target>` only if delivery remains uncertain.

After a delivered, durably queued or unsubmitted result, the helper prints
`Message id: <hex>` with the transport ID. Hard failures print no ID.
The scheduler can record this ID as the review request linkage.
