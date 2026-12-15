---
name: send
description: "Send one new, short, single-line message to a named tmux pane."
---

# Send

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

Parse the first argument as the target pane name and the rest as the message. If either is missing, tell the user:

```text
Usage: $session-chat:send <pane-name> <message>
```

Send to one uniquely named agent on the same tmux server, including across providers, projects or roles. Use `$session-chat:panes all` for discovery. If overriding the mailbox, use the same private path on both ends. For delivery problems see [delivery settings](references/delivery.md).

Use this skill only for single-line messages up to `SESSION_CHAT_SEND_MAX_LEN` characters, default 1024. For long, multi-line, or quoting-sensitive content, use `$session-chat:dispatch` instead.
If this message responds to an incoming session-chat message or dispatch, use
`$session-chat:reply <pane> <incoming-id> <message>` instead so the transport
records correlation automatically.

Run:

```bash
bash "$PLUGIN_ROOT/scripts/send-message.sh" [--priority high] [--ttl <minutes>] [--reply-to <incoming-id>] [--task <task-id>] "<target-name>" "<message>"
```

If tmux is not active, explain that messaging requires running Codex inside tmux.
If the target is not found, suggest `$session-chat:panes`. If this pane has no name, suggest `$session-chat:whoami <name>`.
If the output reports a single-line or length limit, suggest `$session-chat:dispatch <pane-name> <task prompt>`.
If the output reports multiple panes named the same target, tell the user to rename one pane with `$session-chat:whoami <name>`.
If a live timeout is followed by `Queued ...`, report durable delivery. To prevent duplicates, do not retry a queued result. Raise `SESSION_CHAT_VERIFY_TIMEOUT_MS` only when immediate live delivery matters. Retry only a hard failure that did not queue, after fixing its cause.
If the output is `Unsubmitted to ...` (exit `4`), report it as **not** delivered: the line sits unsubmitted in the recipient's input and its durable copy stays queued. Do not resend. If still blocked on staged input, ask the user to verify the text and press Enter once if it matches. Use `$session-chat:pane-health <target>` only if delivery remains uncertain.
