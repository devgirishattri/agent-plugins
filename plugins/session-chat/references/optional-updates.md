# Optional task updates

Use this route only for a copy that the recipient can do without: routine progress,
a courtesy acknowledgement, or a note about a change that is already recorded
elsewhere. A project can mute these copies. The helper sends each one once.

Never use it for an assignment, approval request, required review or receipt,
blocker that needs action, failure or safety report. Use `/send`, `/reply`,
`/dispatch` or the Scheduler operation. Those routes ignore the setting and
never remove duplicates.

Resolve `${CLAUDE_PLUGIN_ROOT}` to the directory that contains this `references/`
folder. Run the helper as one literal Bash segment. No command grants access to
it. Use existing authorization that covers it. Otherwise, request access for
this exact helper only.

```bash
bash "${CLAUDE_PLUGIN_ROOT}/scripts/send-update.sh" --event <event> --task <task-id> --evidence <revision> --change "<what changed>" --next "<next action>" [--fallback "<summary>"] [--reply-to <message-id>] "<target-name>"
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
| `Sent to`, `Queued to`, `Already sent to` | Continue. Do not resend. |
| `Muted` | Nothing was sent. Continue. If the recipient must know, use an ordinary send. |
| `Unsubmitted to`, exit `4` | Not delivered yet. The text waits in the recipient's input line and its durable copy stays queued. Do not resend. The same update reports this again until the recipient receives it. If it still blocks, ask the user to verify the text and press Enter once. |
| `Unconfirmed`, exit `5` | An earlier attempt has no proven result. This includes a queued or staged copy whose sent-log row is missing. Check with the recipient before you use an ordinary send. |
| Any other failure | This call sent nothing. Fix the reported cause, then retry. |
