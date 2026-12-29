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

Use this skill only for single-line messages up to `SESSION_CHAT_SEND_MAX_LEN` characters, default 1024. The complete payload cannot exceed 9000 bytes. For long, multi-line, or quoting-sensitive content, use `$session-chat:dispatch` instead.
If this message responds to an incoming session-chat message or dispatch, use
`$session-chat:reply <pane> <incoming-id> <message>` instead so the transport
records correlation automatically.

Run:

```bash
bash "$PLUGIN_ROOT/scripts/send-message.sh" [--quiet] [--priority high] [--ttl <minutes>] [--reply-to <incoming-id>] [--task <task-id>] "<target-name>" "<message>"
```

`--quiet` is for information that needs no action and that nobody asked for. It wakes nobody and never continues a turn. The recipient sees it with its next message or prompt.
If tmux is not active, explain that messaging requires running Codex inside tmux.
If the target is not found, suggest `$session-chat:panes`. If this pane has no name, suggest `$session-chat:whoami <name>`.
If the output reports a single-line or length limit, suggest `$session-chat:dispatch <pane-name> <task prompt>`.
If the output reports multiple panes named the same target, tell the user to rename one pane with `$session-chat:whoami <name>`.
Report the ID and exact transport result. `Submitted` means Chat observed the wake in the transcript. The receiving hook supplies the body separately.
If the recipient is working, its hook delivers the message after the current step.
The body is durable. To avoid duplicate work, do not retry a queued result. Retry only a confirmed failure before enqueue after fixing its cause.
For `Unsubmitted` or `Uncertain` (exit 4), keep the ID. Leave the composer untouched. Do not resend or press Enter.
See [delivery and recovery](references/delivery.md) before resolving any hold.

## Optional task updates

Use this route only for a copy that the recipient can do without: routine progress,
a courtesy acknowledgement, or a note about a change that is already recorded
elsewhere. A project can mute these copies. The helper sends each one once.
`routine` and `acknowledgement` updates are quiet: the recipient sees them with
its next message or prompt.

Never use it for an assignment, approval request, required review or receipt,
blocker that needs action, failure or safety report. Use `$session-chat:send`, `$session-chat:reply`,
`$session-chat:dispatch` or the Scheduler operation. Those routes ignore the setting and
assign a new ID to each invocation.

```bash
bash "$PLUGIN_ROOT/scripts/send-update.sh" --event <event> --task <task-id> --evidence <revision> --change "<what changed>" --next "<next action>" [--fallback "<summary>"] [--reply-to <message-id>] "<target-name>"
```

- `--event`: `routine`, `acknowledgement`, `milestone`, `decision`, `blocker`, `handover` or `completion`. Any other event is always sent.
- `--task`: the original task ID. Do not copy the task history into the update.
- `--evidence`: the current revision of the proof, such as a commit, file digest or verdict event. For an acknowledgement, use the received message ID.
- `--change` and `--next`: one short line each.
- `--fallback`: required when the recipient cannot open the task, or when you do not know. The helper cannot check this. Give the scope, constraints and next action in up to 320 characters. Include only what the recipient is authorized to see. If you cannot do that, leave it out and tell the task owner. It never replaces an approval packet or evidence.

The same event with the same evidence goes to a recipient once per assignment.
New evidence or a new assignment sends again. New wording alone does not.
`SESSION_CHAT_NOTIFICATIONS` mutes an event only with an explicit JSON `false`,
for example `{"routine":false}`. If the setting or the assignment cannot be read, the
update is sent and a `NOTE` says so. If a delivery record cannot be read, the
result stays unconfirmed and nothing is sent.

| Result | Action |
|---|---|
| `Submitted wake to`, `Queued to`, `Already sent to` | Continue. Do not resend. |
| `Muted` | Nothing was sent. Continue. If the recipient must know, use an ordinary send. |
| `Unsubmitted` or `Uncertain`, exit `4` | Inspect the ID and wake hold. Do not resend or press Enter. |
| `Unconfirmed`, exit `5` | An earlier attempt has no proven result. This includes a queued or staged copy whose sent-log row is missing. Check with the recipient before you use an ordinary send. |
| Any other failure | This call sent nothing. Fix the reported cause, then retry. |
