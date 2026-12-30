# Task lifecycle and ledger

## Lifecycle

For consequential choices in a review or recovery, include the choice,
reason, evidence and observed result in the existing review or reconciliation
note. A handoff can point to that task. Keep routine notes short and preserve
caller-supplied text.

Every command enforces these legal status transitions:

| Current state | Allowed next states |
|---|---|
| `created` | `assigned`, `blocked` |
| `assigned` | `review`, `done`, `blocked`, `assigned` (reassignment) |
| `review` | `done` (approve), `blocked` (reject) |
| `blocked` | `assigned` |

Other transitions are rejected with the current status and legal next steps.
For legacy tasks, `--force` or `SESSION_SCHEDULER_FORCE=1` overrides this gate and records "forced" in history.
These overrides preserve independent review on reviewed executions and never bypass verification contracts.

- For ordinary tasks, first assignment stamps `started_at`; `task-done` records `duration_seconds`.
- `--eta MINUTES` on assign stores `eta_at`; overdue tasks that are not `done` or `blocked` are flagged `OVERDUE`. Tasks in `assigned`/`review` with no update for `SESSION_SCHEDULER_STALE_MINUTES` (default 30) are flagged `STALE`.
- Stages use one or more ASCII letters, digits, underscores or hyphens (`[A-Za-z0-9_-]+`). `task-status --by-stage` groups all tasks except `done`. `task-status --board` renders the stage dashboard.
- `--depends-on` gates assignment. An ordinary prerequisite normally needs status `done`. A contracted prerequisite always needs valid admission, including when the dependent task uses `--force`.
- `--context NAME` attaches an existing canonical knowledge context snapshot (lowercase snake_case matching `^[a-z0-9]+(_[a-z0-9]+)*$`). `--context auto` writes `$SESSION_SCHEDULER_HOME/handoffs/<task-id>/<nonce>.md` from the approved prompt and ledger state, with no live-session summarization. Its nonce is 32 lowercase hex characters from OS randomness. Each file is never overwritten; an existing path is refused. Directories use 0700 and files use 0600, with symlink and ownership checks. The packet carries the absolute path for direct reading, not knowledge context-load commands.
- `--reviewer PANE` records where the ordinary audit packet goes. For an ordinary task in `review`, retry reviewer dispatch only if there is no successful dispatch timestamp and independent recipient or outbox evidence confirms the earlier packet did not arrive. A delivery can succeed before its timestamp is saved. Contracted assignments reserve an attempt and generation before dispatch. If assignment or review delivery is uncertain, inspect the task and use the contract owner's reconciliation procedure before any new assignment.
- `--workflow ID` groups related tasks in canonical `meta.workflow_id`; `--workflow-id` remains an alias. `task-status --by-workflow` shows each complete workflow arc, including done steps, while omitting tasks without a workflow id; `--workflow ID` filters one workflow.
- Each ordinary assignment records and embeds the absolute scheduler home; explicit `--context NAME` also records the context home. Auto records `meta.handoff_file` and `meta.handoff_home` and clears prior context keys; explicit NAME records `meta.context` and `meta.context_home` and clears prior handoff keys. Auto never requires, reads, creates, or resolves `SESSION_CONTEXT_HOME`.
- Ordinary eligible inline `done` and `blocked` transitions write lifecycle acknowledgement files and dispatch them durably to the assigner. A `review` transition does so only when no reviewer received the request. Busy assigners receive them from the queued inbox; the ledger remains authoritative, and `meta.last_ack` records the event, target, delivery outcome, timestamp, and file.
- `task-status --pending` selects only `created` tasks; `--active` selects non-terminal tasks. `--mine` matches the current pane against assigner, assignee, or reviewer. Value-taking flags require a value.
- `tasks-clean` selects task files older than its threshold regardless of status unless `--status` narrows the selection. A bare `--older-than N` previews days. For deletion use explicit units and bind `--preview-sha256` to the confirmed selection. It previews by default and deletes only with explicitly requested and confirmed `--apply`. It keeps tasks referenced by tasks outside the deletion set, reporting `kept <id> (referenced by <ids>)`. Cleanup removes the task JSON, exact assignment/review/ack prompt names, per-task handoffs directory, and lock directory. It separately previews and removes old orphan handoff directories and known-suffix prompt files whose task JSON is absent, under `Orphans:`. No wildcard task-prefix deletion is used.

Cleanup takes affected locks
in sorted order, rechecks the complete selection and removes only the confirmed files.
A new file prevents directory removal. If cleanup stops during deletion, inspect the remaining
ledger before any retry. Use a new preview after upgrading the helper.
Codex task creation holds dependency locks until it publishes the new task. Avoid concurrent
cleanup with older or other-provider writers that can publish dependencies without those locks.

## Shared ledger storage

`tasks/`, `prompts/`, and `handoffs/` are private, vetted subtrees of the shared scheduler home. Reassignment creates another handoff in the same task directory; task cleanup removes all of that task's handoffs. Hard dispatch rollback removes the new handoff file and its directory if empty.

Example auto-handoff ledger metadata (explicit context assignments use `context` and `context_home` instead of the two handoff keys):

```json
{
  "meta": {
    "scheduler_home": "/abs/shared/scheduler",
    "handoff_file": "/abs/shared/scheduler/handoffs/task-id/0123456789abcdef0123456789abcdef.md",
    "handoff_home": "/abs/shared/scheduler/handoffs"
  }
}
```

Every task JSON read-modify-write uses a non-reentrant lock at `$SESSION_SCHEDULER_HOME/locks/<id>.lock/`.
Both providers acquire this lock by exclusively creating the `pid` file inside the directory.
Acquisition waits up to `SESSION_SCHEDULER_LOCK_TIMEOUT_SECS` (default 10).
A timeout names the lock path. The helper reclaims a lock only when its holder is verified dead.
Permission-denied PID checks count as alive.
The private `locks/` directory is outside the vetted content subtrees.
New task files are written atomically. Transport runs outside the task lock.

Reassignment without `--context` clears `meta.context`, `meta.context_home`, `meta.handoff_file` and `meta.handoff_home`.

### Ordinary assignment recovery

Each ordinary assignment writes its own draft `locks/<id>.prompt.XXXXXX`.
Under the task lock, one JSON write records the status, history, route, attachments and `meta.assignment_prompt_sha256`.
The digest covers the full prompt, including its final newline. Both providers use `sha256sum` or `shasum -a 256`.
The helper then moves the draft to `prompts/<id>.md`. An interruption can leave the previous prompt in place.
If the move fails, rollback requires both the draft and evidence that the previous prompt stayed unchanged.

`task-review` checks the saved prompt against the digest before submission and on a dispatch-only retry.
If verification fails, stop. Check `task-status` and Chat delivery with the assigner.
Match the recipient and assignment message ID, when available, to the accepted packet.
The assigner needs the exact prompt bytes and matching digest for an authorized restore.
If the packet cannot be verified, keep review on hold. Never resend accepted work or remove the digest to bypass verification.

Older assignments without a digest retain their existing prompt checks until reassignment.
Upgrade both providers together. Older readers ignore the digest, so reconcile interrupted assignments before reverting.
Coordinate assignments serially. If assignments overlap, both recipients can get their text and the last recorded assignment counts.

## Scope

The scheduler defers a full role registry, fanout, timeout reassignment, priority queues, and daemon behavior.

## Requirements

- Install `session-chat` 0.17.24 or newer for notifications and `--note-file` verdicts. It verifies the calling pane and recovers dispatches to busy panes from the durable inbox. The scheduler checks the chat version before reading a verdict draft and again before consuming it after commit.
- Executor panes must have unique session-chat names.
- Named agents can communicate directly. The task ledger still governs who may change state or record a verdict.
- Task files are stored under `SESSION_SCHEDULER_HOME`, which must already be present in each pane's environment, inherited when the agent process started: the launcher/parent shell establishes it before the agent starts, and every participating pane must be launched with the same absolute value. The `$session-scheduler:*` skills and commands never export or derive it — an already-running agent invokes each helper as exactly one literal Bash segment using the inherited value.
- Scripts require `SESSION_SCHEDULER_HOME` and fail closed without it rather than guessing a cwd/.tmp location; the fix is to relaunch the pane/session with the correct environment. With project-local defaults, recorded provenance looks like `"context_home": "/abs/.../.tmp/contexts"` and `"scheduler_home": "/abs/.../.tmp/scheduler"`. Direct human script use may set the variable in the parent shell before invoking a script, but generated agent instructions never combine environment setup with helper execution.
- Only explicit `$session-scheduler:task-assign --context NAME` requires `SESSION_CONTEXT_HOME` under the same inherited-at-startup contract. Auto handoffs use the shared scheduler home alone. Explicit context packets repeat both absolute homes as provenance and relaunch guidance.
- `task-status --doctor` reports the ledger home, whether it is inside the current git root, the number of Markdown files under `handoffs/`, and whether `SESSION_CONTEXT_HOME` is set, without creating or resolving the context home. Custom workspace store locations are supported; there is no fixed `.tmp/scheduler` expectation. Legacy `auto_handoff_*.md` context files produce a warning with manual removal guidance; diagnostics never delete them.
