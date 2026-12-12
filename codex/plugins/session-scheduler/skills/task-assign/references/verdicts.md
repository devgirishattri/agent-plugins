# Verification and reviewer evidence

## Verification contracts (opt-in)

Use `$session-scheduler:task-contract` to attach pinned checks to a new task
with a distinct reviewer. Contracted assignments carry generations and bounded
attempts; review/done/block require `<id> --generation <N> "<note>"`.
Every writer refuses legacy contract updates under lock, including forced ones.
Completion consumers require a valid reviewer admission, not a bare done status.
Cleanup retains all contracted tasks. Every participating pane and consumer
must use scheduler 0.7.0 or later; see the task-contract skill for evidence,
recovery, migration and rollback limits.

New task IDs use `task-<epoch>-<8hex>`, with randomness from the OS.
Existing task IDs remain valid. Missing or failed randomness aborts creation.
Creation holds the shared task lock, refuses any existing target and publishes
complete JSON by atomic rename. This prevents collisions among cooperating
scheduler writers; it does not isolate unrelated same-user filesystem writes.
A crash can leave a staging file named `<task-id>.json.tmp.*`. Confirm there is
no live task-lock holder before manually removing an exact stale staging file.
Do not remove a task JSON file or an active writer's staging file.

The scheduler resolves the actor for review, block and completion from the calling process's tmux pane.
The inherited `SESSION_CHAT_PANE_NAME` must match that pane when set. If verification fails, the helper refuses the transition.

## Reviewer verdicts from a note file (`--note-file`)

A reviewer puts the complete verdict in the reviewer's own session-chat draft (`<messages>/drafts/<own-pane>/<name>.md`) and gives the path to the helper. Use `--note-file` instead of sending a separate `[re:]` reply to the master:

```
$session-scheduler:task-done  <id> --note-file <own draft>                        (contracted task only: <id> --generation <N> --note-file <own draft>)
$session-scheduler:task-block <id> --note-file <own draft>                        (contracted task only: <id> --generation <N> --note-file <own draft>)
```

Before any change, the helper checks the draft with session-chat's `own-draft-check.sh` (run as a subprocess). It refuses a draft that is not this pane's own private regular file (peer draft, symlink, hardlink, other directory, bad name, unreadable). It also refuses a file larger than `SESSION_SCHEDULER_NOTE_MAX_BYTES` (default 65536; read on each call; the check uses the file size before it hashes or copies anything), a file with a NUL byte, and a file that is not valid UTF-8. Upgrade session-chat in each participating pane before recording verdicts or sending correlated replies.

After the checks, the helper copies the verdict to an exclusive file `prompts/<id>-verdict-<event>.md` (mode 0600) and verifies its SHA-256. `<event>` is 16 random hex characters. One atomic ledger write then records the transition and the event `meta.verdict_events[<event>]`: transition (`done` or `blocked`), actor, `route_to` (the assigner at that time), `request_msg_id`, `generation`, artifact path, `artifact_sha256`, and `notification`. The history note is a short excerpt (at most 200 bytes of the first line) plus the artifact path and SHA-256.

`request_msg_id` is the transport id of the latest review request. `$session-scheduler:task-review` reads it from the single `Message id: <hex>` line that session-chat prints for a delivered or queued dispatch. It stores `meta.review_request_msg_id`; a contracted task stores it in the engine's review step. An older session-chat prints no such line. The value is then `null` and `$session-scheduler:task-status` shows `unknown`. The helper never guesses it.

After it leaves the lock, the helper sends ONE notification to the assigner. The body starts with `[task:<id>] [event:<event>]` and the first line, then a blank line and the full verdict, then the status-check footer. The notification has no `[re:]` token, because the master never sent a request with that id. Then the helper records the outcome on that event:

| `notification.state` | Meaning |
|---|---|
| `pending` | No outcome was recorded. A stop or crash after the transition can cause this. The notification may or may not have been sent. Treat it as unconfirmed. |
| `delivered` | The dispatch reached the assigner. |
| `queued` | The dispatch is in the assigner's durable inbox. This is a success. The helper does not resend or use the fallback. |
| `inline-fallback` | A verdict notification used an inline pointer. The pointer is bounded by `SESSION_CHAT_SEND_MAX_LEN` (default 1024 UTF-8 bytes here). It includes the task and event IDs and the `task-status <id>` recovery instruction. It shortens or omits the first verdict line to fit. A partial transport side effect can duplicate a pointer. |
| `failed` | Notification could not be confirmed. Preparation can fail before transport begins, and a transport can fail after a side effect. Read the durable verdict with `$session-scheduler:task-status <id>`. |
| `not-required` | The assigner is unknown or is the actor. |

Rules:

- `--generation <N>` with `--note-file` is valid only for a contracted task. The helper refuses it for any other task.
- The verdict is committed before any notification. Never rerun `$session-scheduler:task-done` or `$session-scheduler:task-block` to repair a notification: the rerun is refused. There is no retry helper. The assigner reads the full verdict with `$session-scheduler:task-status <id>`.
- `$session-scheduler:task-status <id>` shows each event (event id, request id or `unknown`, artifact path, SHA-256, notification state) and the verdict text only after the SHA-256 matches. `--all` lists one line per event. Status preserves ledger records and leaves `pending` events unresolved. Its directory initialization can create directories or harden modes.
- Afterwards, the helper asks session-chat to remove the draft. It removes the draft only if it is still the same own draft that was checked (same file identity and SHA-256). Otherwise it keeps the draft and prints a NOTE. A kept draft never undoes the verdict. `SESSION_CHAT_KEEP_DRAFTS=1` keeps the draft.
- Only `--note-file` creates a verdict event. On an ordinary task an eligible inline transition can replace `meta.last_ack`. Contracted inline completion or blocking records the transition in the ledger. A contracted note-file completion or block also records the verdict notification outside the admission digest.
- These claims are narrow: the helper does not promise exactly-once delivery or that the assigner sees the message. A crash before the draft check or before the ledger write leaves no event and keeps the draft. A crash before the artifact is referenced can leave one unreferenced artifact file; `$session-scheduler:tasks-clean` removes it after the task is removed or when it ages as an orphan.
- Under the strict harness, `--note-file` is allowed only for the pane's own existing draft inside its messages grant, and only as `<id> --note-file <draft>` or `<id> --generation <N> --note-file <draft>`.

## Draft checks and partial success

A draft must pass the installed chat read check for this pane, size, UTF-8 and NUL checks.
The default `SESSION_SCHEDULER_NOTE_MAX_BYTES` is 65536. If the read check is missing, update chat.
The helper consumes only an unchanged own draft after the event commits.
`SESSION_CHAT_KEEP_DRAFTS=1` preserves it. A retained draft does not undo the verdict.

An ordinary inline verdict saves the transition before notifying. Inspect `meta.last_ack` for
`dispatched`, `inline-fallback` or `failed`. A failed delivery leaves the transition committed.
Only a separately authorized message to the recorded recipient may follow an inline delivery failure.
Never repeat the transition or send another reply for a file verdict. Delivery is not exactly once.
An exceptional ordinary force transition records `forced` in history. Strict mode refuses routine
`--force` and it cannot override a verification contract.
