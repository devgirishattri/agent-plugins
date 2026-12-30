# Delivery, settings and troubleshooting

## Reliability Contract

Use the inherited file grants. They do not grant tmux or process access.
Keep Codex's configured approval reviewer. Auto-review can handle eligible
requests. Avoid global rules tied to versioned cache paths. If a sandbox
denies access, check for prior effects before requesting the exact operation.

## Delivery evidence and recovery

Each send, dispatch or reply queues one private request for one recipient
instance. The binding includes the tmux server PID, session creation time,
pane ID and pane process ID. A different pane with the same name cannot
drain the queue. A provider relaunched as a child of a surviving shell
can retain all four values. Hold or retire old work before reusing that
pane. Moving the pane between sessions or restarting tmux can invalidate
the binding. Reconcile affected IDs with the user. A new pane cannot adopt
an existing managed record. The recipient retains its existing permissions.

Chat only types `[chat:<id>]` on a verified empty composer. It serializes
sends to that recipient and rechecks the complete wake before one Enter.
It never clears input, retries a partial paste, or answers setup and trust
prompts. Concurrent human input during the last check remains a risk.
Leave drafts to the user. Chat can wake a pane in an unselected window.
Copy mode, a pane behind a zoomed pane, synchronized panes and ambiguous
footers cannot receive a typed wake. Neither can an unverified foreground program.
A generic `node` process alone cannot identify a Claude pane. Reading the
input line needs `python3`. Without it the pane is `UNKNOWN`.

When Chat cannot type, the request does not need the input line. The pane can
be any size, and a draft stays in place. On Claude, a plugin monitor announces
a request that is still queued when the agent is idle. On Codex, the sender
runs `codex queue` for the session that the recipient's last hook recorded.
A Codex session without a prompt yet still needs a readable input line.

Codex can run a session that starts with plain `codex` or `codex resume` in its
shared background server. The hooks of that session run outside its pane, so it
cannot read its messages. Start it with `codex --no-daemon` or
`codex --no-daemon resume <id>`. Workspace panes are not affected, because
Workspace starts Codex with `-c` settings, and Codex then runs in the pane.

A draft containing only spaces can look empty when the cursor is at Home.

A request can arrive after the recipient's `Stop` hook reads the inbox but
before the pane becomes idle. The Claude monitor announces it. On Codex, it
waits for the next `UserPromptSubmit` or `Stop` event.

The recipient's hook reads the body on `UserPromptSubmit`, after each step of a
turn, or on an eligible `Stop`, even after a missed wake. Large batches span
multiple hooks.
Without either route, an idle pane has no delivery deadline. The wake
contains no task keywords for Knowledge recall. Look up relevant decisions
after the hook supplies the task.

Keep the message ID. Do not resend a queued request, even after a delay.
`Queued` means the request is durable and the wake was blocked.
`Submitted` means the bound prompt hook saw the exact wake, or Chat
observed the wake in the transcript with the composer clear. The recipient
may already be busy.
`Unsubmitted` or `Uncertain` (exit 4) means the wake stayed staged or
the result could not be verified. None establishes hook receipt.

### A working agent

Chat types nothing into the pane of a working agent, because an approval dialog
can open there at any moment. The hook of the recipient reads the inbox after the
current step instead: `PostToolBatch` on Claude and `PostToolUse` on Codex. The
agent gets the message with the result of that step. A draft, the pane size and
the visible window do not matter.

A long command is one step, and so is the sleep tool of Codex. A message that
arrives after the last step waits for `Stop`. Codex runs a new or changed hook
only after you approve it in `/hooks`. Until then, a message waits for `Stop`.

A subagent does not take messages from its parent. An agent that runs as a
command of another agent, such as `claude -p` or `codex exec`, does not take them
either. The hooks compare its parent processes with the recorded process of the
main agent. This needs a readable process list, and an earlier prompt or step of
the main agent.

### What can wake an agent

Only a message that needs action wakes an agent or continues its turn.

| Class | Examples | Effect |
|---|---|---|
| Actionable | Assignment, review request, verdict, blocker, reply or ordinary message | Wakes an idle agent. A working agent gets it after the current step, or `Stop` continues the turn for it. The waiting messages of the other classes come with it. |
| Information | `--quiet`, routine update or courtesy acknowledgement | Appears with the next actionable message or prompt. |
| Outdated | Scheduler notice of a task that moved on | One shared line gives the task, its state and the message IDs. |

Scheduler 0.11.0 and later marks each notice with its task and state. Chat checks
marked notices against the ledger in `SESSION_SCHEDULER_HOME`. A notice is
outdated when its task has another state now, when the task reached the same
state again, or when an assigned task has another owner. An assignment stays
actionable until the ledger names its message. Every notice stays actionable for
the agent that has the task. Without a mark or a readable ledger, a message stays
actionable. Replies never have a mark.

A batch has at most 20 messages and keeps the order of the inbox. If not
everything fits, actionable messages go first, then information, then outdated
notices. The rest stays in the inbox.

The hook shows a dispatch of up to 600 characters in full. For a longer one, it
shows the command that reads the file and the first 200 characters. Every
message keeps its dispatch file, archive row and delivery history.

### Check a request

For a stuck request, inspect just the affected pane. Use existing permissions.
Run one installed helper per invocation.

```bash
bash "$PLUGIN_ROOT/scripts/delivery-status.sh" --list RECIPIENT
bash "$PLUGIN_ROOT/scripts/delivery-status.sh" ID
bash "$PLUGIN_ROOT/scripts/delivery-status.sh" ID --history
```

Check the recorded sender and recipient instances, age, transport, state,
queue, reply and next action. Age starts when the durable record is created.
For older traffic, this is the time of adoption or retirement hold. The
original enqueue time may be unknown. New status and archive records omit
payloads. A missing archive entry cannot establish non-receipt.

`stage` gives the progress in one word. `queued` means that no hook showed the
message yet. `received` means that a hook showed it. `acknowledged` means that
a correlated reply exists. A reply that came during a hold or after a
replacement stays in the history as `late-reply` and acknowledges nothing.
`completed` means that Scheduler records the task of this dispatch as done. Any
other word is the state that stopped the message.

| State | Meaning |
|---|---|
| `pending` | A matching hook can claim an eligible row, subject to available space. If `queue=deferred`, wait for the ready time. |
| `expired` | The requested lifetime ended. The hook skips this row. |
| `oversized` | An older inline request exceeds the safe budget. Reconcile the ID, hold the old request and use a linked dispatch if still needed. |
| `missing-row`, `unsafe-row`, `missing-dispatch`, `unsafe-dispatch` | Delivery is blocked. Reconcile the exact ID and private store with the owner. Hold the ID before replacing work. |
| `emitting` | A hook reserved this ID. Even a crash after writing output cannot automatically replay it. |
| `received` | The verified hook wrote its output. This leaves agent execution and task completion unverified. |
| `confirmed` | The original sender resolved uncertain output as received. |
| `held` | The sender paused delivery of this request alone. |
| `superseded` | History links the old request to its replacement. Follow the replacement's own receipt and verdict. |

The queue field describes the row itself. A held or emitting request stays
reserved even if the row expires. Expiry never proves non-receipt. Retain
expired rows until the owner resolves them.

A correlated reply is separate evidence. An acknowledgement to the assigner
cannot establish reviewer receipt. Check the exact review request ID and
use Scheduler to verify the verdict. Superseding a Chat request grants no
approval and does not change Scheduler state.

### Owner decisions

Only the original verified sender instance can decide receipt, release
a held request or supersede work. Append the appropriate option to
`delivery-status.sh ID`. Recheck history after each decision. If the
owner has retired, leave unresolved assignments intact and report the IDs.

- For an uncertain wake, have the user inspect the composer. Never press
  Enter or edit it. After verifying the composer is empty, use `--confirm-clear`
  to release that wake hold. This sends nothing and leaves receipt unchanged.
  If the sender has retired, the original recipient can confirm this same
  ID only after the old wake process has exited. The helper must verify
  the sender pane is absent on the original server and observe a stable
  empty composer. If these checks fail, leave the hold intact.
- If `emitting` persists after the hook exits, reconcile the exact ID with
  the user and recipient. Use `--confirm-received` only for verified receipt.
  Use `--confirm-not-received` only after establishing that no output reached
  the recipient. It permits another hook to claim the same row. If unsure,
  leave it held.
- To replace pending work, apply `--hold` to the old ID first. Verify `held`
  before issuing a replacement. If the hook won the race, reconcile the old
  work before proceeding. Verify the replacement ID and intended recipient.
  Link the old ID with `--supersede REPLACEMENT_ID`. The replacement must
  belong to the same sender instance. It needs its own receipt, confirmation
  or an eligible pending row for a matching recipient. This retires only the
  old row and preserves its history. To resume an eligible held assignment,
  rule out replacement work and verify the original recipient before using
  `--release`.
- Older rows identify the sender and recipient by name alone. Reconcile
  sender ownership, scope and non-receipt with the user first. The helper
  checks the caller's pane and recorded sender name. It cannot verify the
  original process for a legacy row.
  - For retired work, use `--hold-legacy RECIPIENT` on the exact ID.
    The old recipient can be offline. Verify `state=held` and
    `instance=unbound` before sending a replacement. Only the sender
    instance that made this hold can use `--supersede REPLACEMENT_ID`.
    This hold cannot be released or adopted, even if the name is reused.
  - For valid deferred work, verify the current recipient with the user.
    Only then use `--adopt-legacy RECIPIENT` on the exact unbound ID.
    A matching name alone cannot justify adoption.

Ordinary sends default to 1024 characters. A 9000-byte ceiling also
applies, including reply and task labels. For larger requests, dispatch a
file. Cleanup excludes unresolved managed dispatches and queued bodies,
including older rows. Keep active work out of manual cleanup.

Pause senders and hooks before a coordinated upgrade. All participants
must load compatible Chat versions. Back up private state and retain
pending dispatch bodies. Never let an older name-only hook drain the new
store. For rollback, isolate new records and reconcile completed work
before restoring prior state.

For delivery, the sender writes the queue row and dispatch file into the recipient runtime's message directory. Codex recipients use `${CODEX_HOME:-~/.codex}/messages`; Claude recipients use `${CLAUDE_HOME:-~/.claude}/messages`. When `SESSION_CHAT_TARGET_MESSAGES_DIR` is exported in every participating pane, it becomes the shared sender and receiver mailbox root instead. Queue operations lock under that message directory so mixed Codex/Claude fallback does not depend on both runtimes sharing the same `TMPDIR`.

Session-chat uses umask `077`, enforces directories `0700` and files `0600`, and performs a one-time safe migration of an existing owner-owned, non-symlink message tree. Transport and trusted dispatch reads validate their target paths. History search scans archive files and top-level Markdown in the resolved mailbox. Dispatch files use atomic no-clobber creation and are revalidated before notification and before trusted reads.

The sender publishes an optional, short-lived digest of the exact wake and
recipient in `notices/`. The legacy Knowledge filter recognizes old transport
headers. A wake itself includes no message body.

`send-update.sh` keeps one file per optional update in `updates/`. The file name is a digest of the sender, recipient, task, assignment, event and evidence. It holds the message ID and the sending process ID, never the text. Only the sent log or the recipient's archive proves a result. A queue row or the sender's own archive row shows that a durable copy was accepted, so the update stays unconfirmed. An unsafe or damaged record proves nothing. A file expires after the archive retention only if its name and whole content are generated. After that, the same update can be sent again. Scheduler files are only read.

## Tunables

- `SESSION_CHAT_VERIFY_TIMEOUT_MS` (4000) — Maximum wait to see the complete wake before Enter.
- `SESSION_CHAT_SETTLE_MS` (300) — Pause after observing submission before releasing the wake lock.
- `SESSION_CHAT_SUBMIT_VERIFY_MS` (1000) — Wait for evidence of wake submission after Enter. `0` checks once.
- `SESSION_CHAT_SUBMIT_RETRY_DELAY_MS` (250) — Pause before the single Enter. The sender rechecks the staged wake after the delay.
- `SESSION_CHAT_SEND_MAX_LEN`: character limit for `$session-chat:send`, default `1024`. The 9000-byte ceiling always applies.
- `SESSION_CHAT_SKIP_VERIFY` (Ignored) — Composer checks always apply.
- `SESSION_CHAT_KEEP_DRAFTS`: set to `1` to retain eligible own-pane drafts after
  durable dispatch. Default: `0`; read per invocation.
- `SESSION_CHAT_LOCK_TIMEOUT_MS`: how long a sender waits for a per-pane send lock. Default: auto-derived from the send budget (~4× one send) and reset whenever the lock holder changes, so fan-in to one pane queues instead of failing. When set explicitly, it is a hard cap.
- `SESSION_CHAT_SEND_RETRIES` (Legacy) — No automatic re-paste.
- `SESSION_CHAT_RETRY_BACKOFF_MS` (Legacy) — No retry delay.
- `SESSION_CHAT_QUEUE_RECOVERY_GRACE_MS` (Legacy) — New requests are eligible immediately.
- `SESSION_CHAT_RECENT_ID_TTL_MS` (600000) — Legacy duplicate suppression window. Managed ID history survives this window.
- `SESSION_CHAT_REPLY_SCAN_BYTES`: maximum dispatch prefix bytes for reply correlation. Default: `4096`; an undecided envelope records nothing.
- `SESSION_CHAT_DISPATCH_INLINE_MAX`: largest dispatch body that the hook shows in full, from 256 to 8000 characters. Default: `600`. Total hook context remains capped at `10000`.
- `SESSION_CHAT_NOTIFICATIONS`: JSON object of optional update events to booleans, read only by `send-update.sh`. Only `false` mutes an event. Default: unset, so every update is sent.
- `SESSION_CHAT_TARGET_MESSAGES_DIR` (Auto-detected) — Overrides every mailbox. Supply the same absolute directory at launch for each participant.

## Common Failures

- `Operation not permitted` or `Permission denied` while accessing tmux: the
  sandbox blocked the tmux socket. This is not an empty pane list, an unnamed
  pane, or a missing target. Check for prior effects. Only for confirmed
  non-delivery, request scoped access for the exact installed helper if
  permitted. Never bypass a denial or replay an inner `tmux` command.
- `timed out waiting for send lock`: if `SESSION_CHAT_LOCK_TIMEOUT_MS` is set, that value is treated as an absolute cap.
- If the recipient is at a shell prompt, verify its identity and readiness with the owner.
- `Multiple panes named X`: rename one pane with `$session-chat:whoami <name>` in that pane.
- `No pane named X`: run `$session-chat:panes all` and confirm the recipient has a unique registered name; use `$session-chat:whoami <name>` there if SessionStart auto-naming did not provide one.
- `$session-chat:send only supports single-line messages`: use `$session-chat:dispatch`.
- `$session-chat:send payload exceeds ... characters`: use `$session-chat:dispatch`.

## Message Files

Use `$session-chat:messages-list` to inspect trusted dispatch message files in `${SESSION_CHAT_TARGET_MESSAGES_DIR:-${CODEX_HOME:-~/.codex}/messages}`. Cleanup requires the launch-inherited absolute `SESSION_CHAT_TARGET_MESSAGES_DIR`, including for a preview.
Confirm the exact preview before using `--apply` and its digest.
Listing and cleanup skip ambiguous sender and recipient names and warn. Never widen a filter to recover them.

## Priorities and TTL

`$session-chat:send` and `$session-chat:dispatch` accept `--priority high` (a queued message surfaces before normal ones when the recipient drains its inbox — use for abort signals and gating decisions) and `--ttl <minutes>` (suppress delivery after the window and retain the row for reconciliation — use for time-sensitive pings, never for tasks that must eventually run).

## Related operations

- `$session-chat:message-search <pattern> [--days N] [--peer NAME]` searches archive rows and matching dispatch bodies. Archiving is best effort. Only legacy excerpts contain message text. Retention runs on append (30 days by default). `--peer` filters only archive rows.
- `$session-chat:check-replies [--pending] [--since MIN] [--task TASK_ID]`: which sent messages have confirmed correlated replies. Use `$session-chat:reply <pane> <id> <message>` for responses; it generates `[re:<id>]` automatically. An unconfirmed row is not evidence that the peer still has an active task.
- `$session-chat:pane-health [name] [--all]` checks liveness, location, staged input, inbox backlog and send locks on request or when delivery is uncertain. For a stuck message, check the named recipient. Skip routine scans and polling.

## Reinstalling Source Changes

This source tree may be newer than the running Codex plugin cache. To make the running registry pick up this version after publishing or local marketplace refresh, run:

```bash
codex plugin marketplace upgrade girishattri-plugins
```

Verify the installed version with `codex plugin list --json` and check that the
intended skills and hooks are visible in the running session. Start a new Codex
session if content remains stale; review changed hook trust separately. Plugin
refresh does not replace launch-inherited environment, which requires relaunch.
Inspect `$HOME/.codex/plugins/cache/girishattri-plugins/session-chat/` only when
diagnosing installed contents; never patch that cache manually.
