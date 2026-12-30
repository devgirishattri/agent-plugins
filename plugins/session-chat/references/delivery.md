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
bash "${CLAUDE_PLUGIN_ROOT}/scripts/delivery-status.sh" --list RECIPIENT
bash "${CLAUDE_PLUGIN_ROOT}/scripts/delivery-status.sh" ID
bash "${CLAUDE_PLUGIN_ROOT}/scripts/delivery-status.sh" ID --history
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
