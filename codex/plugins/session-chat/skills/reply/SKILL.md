---
name: reply
description: "Answer or acknowledge an incoming message or dispatch using its original message ID."
---

# Reply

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

This is a skill, not a shell executable. Run the installed `send-message.sh`
with `--reply-to` as shown below; there is no `reply.sh` or `session-chat reply`
command. Codex internal agent-messaging tools do not address tmux panes.
Substitute the resolved absolute plugin path literally in the shell command.

Parse the first argument as the sender pane, the second as the incoming message
id, and the remainder as the reply. The id must be the 8-16 character lowercase
hex value from the incoming hook’s reply hint. If anything is missing, report:

```text
Usage: $session-chat:reply <pane-name> <message-id> <message>
```

Never compose `[re:<id>]` manually. The transport owns that protocol marker and
adds it exactly once through `--reply-to`.

For a courtesy acknowledgement that nobody requires, you can run
`send-update.sh --event acknowledgement` with `--reply-to <message-id>`. See
"Optional task updates" in `$session-chat:send`. Keep every required answer,
receipt, verdict and failure on this reply path. Never add `--quiet` to an
answer that the sender asked for. A quiet reply wakes nobody, so the sender
could wait for it. Use `--quiet` only for information that nobody asked for.

For a safe single-line reply within `SESSION_CHAT_SEND_MAX_LEN`, run:

```bash
bash "$PLUGIN_ROOT/scripts/send-message.sh" --reply-to "<message-id>" [--task <task-id>] "<pane-name>" "<message>"
```

The generated token counts toward the send limit. If this reports the length
guard, retry the same reply id through the dispatch-file path below.

For a multi-line, long, or quoting-sensitive reply:

Use your private `drafts/<pane-name>/` in the shared messages store
or a fresh private temporary directory. Keep the full body intact and use a fresh filename.
To read past a preview, use the full delivery path from the hook. For task
decisions check the Scheduler copy. Leave transport and ledger files alone.

1. Use `apply_patch` to add the chosen `<draft-path>` containing the verbatim
   reply. Never embed reply text in a heredoc, `echo`, `printf`, command
   substitution, or interpreter `-c` string.
2. Run:

   ```bash
   bash "$PLUGIN_ROOT/scripts/dispatch-to-session.sh" --reply-to "<message-id>" [--task <task-id>] "<pane-name>" "<draft-path>"
   ```

3. After durable enqueue, including exit 4, the transport removes eligible
   own-pane drafts and reports `Removed delivered draft: <path>`.
   Do not delete a retained draft yourself or resend a successful message.
   `SESSION_CHAT_KEEP_DRAFTS=1` opts out of consumption.
   Keep the draft after a hard failure, fix the cause, then retry.
   Outside the own-draft namespace, remove your temporary file with `apply_patch`
   only after success, then remove the empty temporary directory.

Put a complete verdict or packet in one file reply. A correction is one full
replacement that names the message id it replaces. Separate short sends remain
appropriate for an urgent STOP, scope change, or later state change.

Cleanup checks the source identity and SHA-256; a changed or ineligible draft
is retained. A `NOTE: kept draft` or cleanup warning does not undo delivery.
These sequential checks do not isolate concurrent same-user filesystem changes.

If the reply id is invalid, relay the validation error and stop. If tmux is not
active, explain that replies require tmux. For target, duplicate-name, busy,
unsubmitted, or sandbox-denial results, follow the same guidance as
`$session-chat:send` and `$session-chat:dispatch`.
