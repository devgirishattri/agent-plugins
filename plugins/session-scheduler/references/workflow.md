# session-scheduler: file-backed task ledger

A thin layer on top of session-chat for orchestrator workflows. Each task gets a JSON file under `$SESSION_SCHEDULER_HOME/tasks/<id>.json`. Prompts and lifecycle packets go to `$SESSION_SCHEDULER_HOME/prompts/`. Auto handoffs go to `$SESSION_SCHEDULER_HOME/handoffs/<task-id>/<nonce>.md`. Per-task mutation locks live in `$SESSION_SCHEDULER_HOME/locks/<id>.lock/`.

Storage is keyed on `SESSION_SCHEDULER_HOME`. It must already be present in each pane's environment, **inherited when the agent process started**. The launcher or parent shell sets it before the agent starts. Launch every participating pane with the same absolute value.

The `/task-*` commands and the scripts never export or derive it. There is no git-root/cwd fallback. They **fail closed** when it is unset. To fix this, relaunch the pane or session with the correct environment.

Direct human script use may set `SESSION_SCHEDULER_HOME=<dir>` in the parent shell beforehand. Agent-facing instructions never combine environment setup with helper execution. An already-running agent invokes each helper as exactly one literal Bash segment using the inherited value.

`/task-assign --context NAME` (an explicit knowledge snapshot) requires `SESSION_CONTEXT_HOME` under the same inherited-at-startup contract. `--context auto` does not.

Launch every pane with the same shared home. Then **claude and codex panes working in the same project share the same ledger**. The orchestrator and the reviewer can both read and write the same task list.

No daemon, no priority queue, no automatic reassignment — just a ledger you can read with `/task-status`.

## When to use this plugin

Use a ledger for delegated implementation, dependencies or a decision that needs an audit trail. Use direct messages for a question or a one-off read. The number of panes alone does not decide this.

## Assignment and audit

For ready work, append `--assign PANE [--eta MIN] [--context NAME|auto]` and
one final `--prompt TEXT` or `--prompt-file ABSOLUTE_OWN_DRAFT` to `task-new`.
Creation and delivery are separate. Keep the returned ID even if delivery fails.
Check the task and recipient before assigning that ID again. Attach any explicitly
requested verification contract before assigning, using separate calls.

At stage `execute` with a designated reviewer, only the assigned executor can
submit and only the independent reviewer can approve. Force cannot skip this.
For a reviewed Git workflow, set `--meta approval_mode=git` at creation and
use `REVIEW <subject> <checks>` and `APPROVE <subject> <request-id> <evidence>`.
The owner checks freshness and actual results against the exact change.
Apply existing project authorization. A verdict cannot grant permission.
Reassign blocked work or link a separate correction with the same workflow and
`--meta fix_of=<original-id>`. Links never close the original task.

## Lifecycle

The following diagram shows an ordinary task. Contracted tasks use generation-bound transitions and their own notification rules.

```
/task-new        → status=created
  ↓
/task-assign     → status=assigned (stamps started_at), dispatched via session-chat
  ↓ (executor works)
/task-review     → status=review, durable ack to assigner (optional review gate)
  ↓ (reviewer audits)
/task-done       → status=done (records duration_seconds), durable ack to assigner
  or
/task-block      → status=blocked, durable ack to assigner
```

Legal status transitions for ordinary tasks:
`created→assigned`, `created→blocked`, `assigned→review`, `assigned→done`, `assigned→blocked`, `assigned→assigned` (reassignment), `review→done` (approve), `review→blocked` (reject), `blocked→assigned`. Anything else is rejected with the current status and legal next steps; override with `--force` (or `SESSION_SCHEDULER_FORCE=1`), which records "forced" in history.

`/tasks-clean` removes tasks past `--older-than DAYS` (default 7; a bare integer is days on both providers). It removes **any status** by default; narrow with `--status done|blocked`. It is a dry run by default. The dry run prints `Preview SHA256`. After confirmation, the command passes that value with `--apply --preview-sha256 HASH`; if the list or any file it would remove changed, nothing is deleted.

- It deletes every artifact the task owns, by exact name: base prompt, review packet, ack packets, verdict artifacts and notices (`prompts/<id>-verdict-<event>.md`, from the task's recorded events), `handoffs/<id>/`, and any leftover lock.
- It keeps a task that a surviving task still lists in `depends_on`. It reports this as `kept … (referenced by …)`.
- It sweeps aged **orphans**: handoff dirs and known-suffix prompt files with no task JSON.

## Stages, ETAs, and dependencies

- **Stages** are optional labels matching `[A-Za-z0-9_-]+` (`--stage` on `/task-new` or `/task-assign`). Suggested pipeline: `plan`, `dispatch`, `execute`, `audit`, `push`. View grouped output with `/task-status --by-stage` or `/task-status --board`.
- **ETAs**: `/task-assign --eta MINUTES` stores `eta_at`; tasks past it that are not `done` or `blocked` are flagged `OVERDUE`. Tasks in `assigned`/`review` with no update for `SESSION_SCHEDULER_STALE_MINUTES` (default 30) are flagged `STALE`.
- **Dependencies.** `/task-new --depends-on id1,id2` records prerequisite IDs. Ordinary dependencies must be `done` unless `--force` overrides their status. A contracted prerequisite always requires valid admission.
- **Context attach (explicit)**: `/task-assign --context NAME` resolves the knowledge context snapshot at `$SESSION_CONTEXT_HOME/NAME.md`. It records `meta.context` + `meta.context_home`. It tells the executor to `/knowledge:context-load NAME` before starting. Snapshot names follow the knowledge context store's contract — canonical `snake_case` (`^[a-z0-9]+(_[a-z0-9]+)*$`); a non-canonical `NAME` is rejected before any side effect.
- **Auto handoff**: `/task-assign --context auto` writes a **scheduler-owned** handoff at `handoffs/<task-id>/<nonce>.md` under the shared scheduler home. The handoff derives from the approved prompt and ledger state, and its mode is 0600. The nonce is 32 lowercase hex digits from OS randomness — never the task id or a timestamp. The file is never overwritten: each assignment adds a new file. The current file is recorded as `meta.handoff_file` (with `meta.handoff_home`). The packet carries the absolute path under `## Handoff` ("read it first"). The knowledge context store is never written, and `SESSION_CONTEXT_HOME` is not needed. `/tasks-clean` sweeps handoffs with the task. A reassignment with no `--context` clears all four attachment keys.

## Concurrency

Every ledger write is atomic (tmp + mv). Every read-modify-write (status transitions, history, metadata, acks, durations) runs under the per-task lock `locks/<id>.lock/`. The holder acquires the lock by exclusively creating `pid` in that directory. `SESSION_SCHEDULER_LOCK_TIMEOUT_SECS` sets the wait (default 10). `SESSION_SCHEDULER_NOTE_MAX_BYTES` (default 65536) is the size limit for a `--note-file` verdict. A lock whose holder pid is dead is reclaimed. Both providers use the identical lock path, so Claude and Codex panes sharing one ledger exclude each other. The lock is never held across session-chat transport.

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

## Nested transport and recovery

`/task-assign`, `/task-review`, `/task-done`, and `/task-block` perform nested session-chat/tmux transport (dispatch or notification) in addition to their ledger writes. Transport contract:

1. Invoke exactly one literal Bash segment: `bash "<canonical installed helper>" <arguments>`.
2. Use existing grants. Request scoped access only if the provider requires it for this exact helper.
3. Never work around the sandbox with `bash -c`, wrappers, `env`, assignment prefixes, exports, pipelines, chaining, redirection, substitution, or broad provider-home access.
4. Escalation is transport access, not authority: role, recipient, argument, confirmation, and lifecycle policies remain authoritative.
5. If transport fails **after** a state transition, inspect `/task-status <id>` before acting. Then follow these rules:
   - Never rerun `task-done`/`task-block` once the task is done/blocked.
   - Never use --force to repair a notification.
   - Report the partial success. Send a separate exact session-chat message only when authorized.
   - For an ordinary task in `review`, retry reviewer dispatch only if there is no successful dispatch timestamp and independent recipient or outbox evidence confirms the earlier packet did not arrive. A delivery can succeed before its timestamp is saved.
   - On a hard dispatch failure, ordinary assignment rolls back the staged packet. Contracted assignments reserve an attempt and generation before dispatch. If assignment or review delivery is uncertain, inspect the task and use the contract owner's reconciliation procedure before any new assignment.

## Hard prerequisites

1. Install **session-chat ≥ 0.17.24** in every participating pane. An eligible receiver hook processes a busy pane's durable inbox as output space allows.
2. Enable the receiver hooks and check that each participant uses the intended mailbox.
3. **All participating panes have unique registered names** (via `/whoami <name>` or SessionStart auto-naming). Pane names are the addressing scheme.

`/task-status --doctor` checks the local session-chat version and reports the current pane name. Use `/panes` to check the other participants.

### Acting pane

`/task-review`, `/task-done`, `/task-block` and every `task-contract` operation except `inspect` record the acting pane. The helper follows its process ancestry to the tmux pane that owns it and uses that pane's name. It resolves the name before the first write.

- The helper stops and changes nothing when no pane owns the process, when the pane has no name, or when tmux cannot be reached.
- An inherited `SESSION_CHAT_PANE_NAME` must match the owning pane. A different value stops the helper. Do not set this variable to act as another pane.
- `/task-new` and `/task-assign` record the assigner the same way. A caller with no pane identity in its environment (no `TMUX`, `TMUX_PANE` or `SESSION_CHAT_PANE_NAME`) stays anonymous and is recorded as `?`.
- `/task-status --mine` and `/task-status --doctor` are display only. When tmux cannot be reached, they can use the inherited name.
- A pane name can contain a dot for these helpers. Contract actors and routes, and all session-chat messages, keep their narrower name rules.
- An identity refusal prints the resolver's `ERROR:` line and exits non-zero before the diagnostics start. It prints no `DIAG` line. Report it. Do not retry through a wrapper, `bash -c`, or an environment prefix.

## Commands

| Command | Purpose |
|---|---|
| `/task-new <name> [--meta k=v] [--stage NAME] [--workflow ID] [--reviewer PANE] [--depends-on id1,id2]` | Create a ledger entry. Returns the new task id, `task-<epoch>-<8 hex>` (hex from `/dev/urandom` only; creation fails closed without it, and a colliding id is refused rather than replaced). Older bare 8-hex ids stay valid. Creation takes the per-task lock, writes a private staging file `tasks/<id>.json.tmp.<6 random chars>`, refuses an existing path for that generated ID, then renames the staging file into place, so a `tasks/<id>.json` is never empty or partial. This is no-replace among scheduler writers, not a defence against another same-user process that ignores the lock. A crash can leave a staging file behind. Nothing reads or sweeps it; remove it by hand only after confirming no process holds `locks/<id>.lock`. |
| `/task-assign <pane> <id> [--eta MIN] [--stage NAME] [--context NAME] [--reviewer PANE] [--workflow ID] [--force] <prompt>` | Dispatch the task to an executor and update the ledger. A task that you assign to your own pane sends no message. |
| `/task-status [<id>\|--all\|--pending\|--mine\|--by-stage\|--by-workflow\|--workflow ID]` | Read-only view. Default = active (created+assigned+review); `--pending` = created only; `--mine` = assigner, assignee, or reviewer is me. Shows OVERDUE/STALE flags and any verdict events. |
| `/task-review <id> [--force] <note>` | Executor calls this when ready for audit (note = e.g. commit SHA); an ordinary task acknowledges the assigner only when no reviewer received the request. An ordinary dispatch-only retry uses the stored note when present, otherwise the required retry note. |
| `/task-done <id> [--force] [note]` / `<id> --note-file <own draft>` | Executor or reviewer calls this; an ordinary inline completion records duration and can acknowledge the assigner. With `--note-file`, the reviewer's complete verdict is one verdict event (see the verdict section). |
| `/task-block <id> [--force] <reason>` / `<id> --note-file <own draft>` | Executor or reviewer calls this when blocked/rejecting; reason or note file required. |
| `/task-status --board` | Stage-grouped dashboard: id, name, status, assignee, age, flags, unmet deps + totals. |
| `/tasks-clean [--older-than DAYS] [--status S] [--apply]` | Dry-run by default; a confirmed apply is bound to the previewed list and files. |
| `/session-scheduler:task-contract` | Opt-in verification contracts: pinned checks, generation-bound receipts, reviewer admission. Contracted tasks reject `--force` and route through the engine. |
| `/task-status --doctor` | Diagnose dirs (tasks/prompts/handoffs/locks), session-chat install, context home (reported, never created), legacy knowledge-store residue, jq/tmux, date math. |

## Ledger schema

```json
{
  "id": "task-1767225600-abcd1234",
  "name": "task name",
  "status": "created|assigned|review|done|blocked",
  "stage": "plan|dispatch|execute|audit|push|... or null",
  "assigner": "orchestrator-pane-name",
  "assignee": "executor-pane-name|null",
  "prompt_file": "/path/to/scheduler/prompts/task-1767225600-abcd1234.md|null",
  "reviewer": "reviewer-pane-name|null",
  "depends_on": ["task-id", "..."],
  "created_at": "ISO-8601",
  "updated_at": "ISO-8601",
  "started_at": "ISO-8601 (first assignment) | null",
  "eta_at": "ISO-8601 (from --eta) | null",
  "duration_seconds": 1234,
  "meta": {
    "free-form": "key/value",
    "context": "context_snapshot_name (explicit --context NAME only)",
    "context_home": "/abs/.../.tmp/contexts (explicit --context NAME only)",
    "handoff_file": "/abs/.../scheduler/handoffs/<id>/<nonce>.md (--context auto only)",
    "handoff_home": "/abs/.../scheduler/handoffs (--context auto only)",
    "workflow_id": "workflow-group-id",
    "scheduler_home": "/abs/.../.tmp/scheduler",
    "assignment_prompt_sha256": "SHA-256 of the current ordinary assignment prompt, when present",
    "review_...": "reviewer-routing bookkeeping (review_dispatch_status, review_dispatched_at, …)",
    "last_ack": {"event": "done|blocked|review", "target": "assigner-pane", "status": "dispatched|inline-fallback|failed", "at": "ISO-8601", "file": "/abs/.../prompts/<id>-ack-<event>.md|null"}
  },
  "history": [
    { "ts": "...", "event": "created|assigned|review|done|blocked", "actor": "...", "note": "...", "message": "ID of the Chat message (assigned only, if known)" }
  ]
}
```

`started_at`, `eta_at`, `duration_seconds`, `stage`, `reviewer`, and `depends_on` are optional — older task files without them still work.

## Verification contracts (opt-in)

A task carrying a root `contract` object is owned by `scripts/task-contract.sh`.
`/task-assign`, `/task-review`, `/task-done`, and `/task-block` hand such a task
to the engine before writing anything. Every legacy writer re-checks for a
contract under the task lock and refuses, even with `--force`. Contracted
transitions take `<id> --generation <N> "<note>"`. A contracted task counts as
complete only when `task-contract.sh inspect` reports `admitted`; a bare `done`
is `closed-unadmitted`. Cleanup keeps contracted tasks. Every pane sharing the
ledger needs 0.7.0 or later, because older copies can close a contracted task
without admission. See the `task-contract` skill for roles, the spec format,
pane identity checks, and limits.

## Reviewer verdicts from a note file (`--note-file`)

A reviewer puts the complete verdict in the reviewer's own session-chat draft (`<messages>/drafts/<own-pane>/<name>.md`) and gives the path to the helper. Use `--note-file` instead of sending a separate `[re:]` reply to the master:

```
/task-done  <id> --note-file <own draft>                        (contracted task only: <id> --generation <N> --note-file <own draft>)
/task-block <id> --note-file <own draft> [short summary]        (contracted task only: <id> --generation <N> --note-file <own draft>)
```

Before any change, the helper checks the draft with session-chat's `own-draft-check.sh` (run as a subprocess). It refuses a draft that is not this pane's own private regular file (peer draft, symlink, hardlink, other directory, bad name, unreadable). It also refuses a file larger than `SESSION_SCHEDULER_NOTE_MAX_BYTES` (default 65536; read on each call; the check uses the file size before it hashes or copies anything), a file with a NUL byte, and a file that is not valid UTF-8. A session-chat older than 0.17.24, one whose version cannot be read, or one with no `own-draft-check.sh` makes the helper refuse `--note-file` with an upgrade message before it reads the file. `SESSION_SCHEDULER_SKIP_VERSION_CHECK` does not change that. After a committed verdict, the same condition keeps the draft. Inline notes still work with an older session-chat. Upgrade session-chat in each participating pane before you record verdicts from a note file.

After the checks, the helper copies the verdict to an exclusive file `prompts/<id>-verdict-<event>.md` (mode 0600) and verifies its SHA-256. `<event>` is 16 random hex characters. One atomic ledger write then records the transition and the event `meta.verdict_events[<event>]`: transition (`done` or `blocked`), actor, `route_to` (the assigner at that time), `request_msg_id`, `generation`, artifact path, `artifact_sha256`, and `notification`. The history note is a short excerpt (at most 200 bytes of the first line) plus the artifact path and SHA-256.

`request_msg_id` is the transport id of the latest review request. `/task-review` reads it from the single `Message id: <hex>` line that session-chat prints for a delivered or queued dispatch. It stores `meta.review_request_msg_id`; a contracted task stores it in the engine's review step. An older session-chat prints no such line. The value is then `null` and `/task-status` shows `unknown`. The helper never guesses it. For a task without a contract, `meta.sent_review_requests` lists the IDs of all its requests. `/task-done` refuses an approval that names only an earlier one. An ordinary approval need not name a request.

After it leaves the lock, the helper sends ONE notification to the assigner. The body starts with `[task:<id>] [event:<event>]` and the first line, then a blank line and the full verdict, then the status-check footer. The notification has no `[re:]` token, because the master never sent a request with that id. Then the helper records the outcome on that event:

| `notification.state` | Meaning |
|---|---|
| `pending` | No outcome was recorded. A stop or crash after the transition can cause this. The notification may or may not have been sent. Treat it as unconfirmed. |
| `delivered` | The dispatch reached the assigner. |
| `queued` | The dispatch is in the assigner's durable inbox. This is a success. The helper does not resend or use the fallback. |
| `inline-fallback` | A verdict notification used an inline pointer. The pointer is bounded by `SESSION_CHAT_SEND_MAX_LEN` (default 1024 UTF-8 bytes here). It includes the task and event IDs and the `task-status <id>` recovery instruction. It shortens or omits the first verdict line to fit. A partial transport side effect can duplicate a pointer. |
| `failed` | Notification could not be confirmed. Preparation can fail before transport begins, and a transport can fail after a side effect. Read the durable verdict with `/task-status <id>`. |
| `not-required` | The assigner is unknown or is the actor. |

Rules:

- `--generation <N>` with `--note-file` is valid only for a contracted task. The helper refuses it for any other task.
- The verdict is committed before any notification. Never rerun `/task-done` or `/task-block` to repair a notification: the rerun is refused. There is no retry helper. The assigner reads the full verdict with `/task-status <id>`.
- `/task-status <id>` shows each event (event id, request id or `unknown`, artifact path, SHA-256, notification state) and the verdict text only after the SHA-256 matches. `--all` lists one line per event. Status preserves ledger records and leaves `pending` events unresolved. Its directory initialization can create directories or harden modes.
- Afterwards, the helper asks session-chat to remove the draft. It removes the draft only if it is still the same own draft that was checked (same file identity and SHA-256). Otherwise it keeps the draft and prints a NOTE. A kept draft never undoes the verdict. `SESSION_CHAT_KEEP_DRAFTS=1` keeps the draft.
- Only `--note-file` creates a verdict event. On an ordinary task an eligible inline transition can replace `meta.last_ack`. Contracted inline completion or blocking records the transition in the ledger. A contracted note-file completion or block also records the verdict notification outside the admission digest.
- These claims are narrow: the helper does not promise exactly-once delivery or that the assigner sees the message. A crash before the draft check or before the ledger write leaves no event and keeps the draft. A crash before the artifact is referenced can leave one unreferenced artifact file; `/tasks-clean` removes it after the task is removed or when it ages as an orphan.

## Decision notes

**When.** Write one only when the work or the recovery included a consequential choice. A consequential choice is one that a reasonable reviewer could have made differently and that changes what is reviewed, retried or accepted. Examples:

- Reconciling before a retry.
- Choosing between two fixes.
- Skipping or replacing a check.
- Accepting a known limit.
- Forcing a transition.

Routine work keeps a short note. A commit SHA or a one-line summary stays valid.

**What.** Put four parts in the existing note, in this order:

1. The decision.
2. Its reason.
3. The evidence. Give a pointer: a commit SHA, repository path, receipt or log path, or message id. Do not paste content.
4. The observed result. Write `unknown` when the outcome is not established.

Put no secret or credential in a note.

**Where.** Use the existing note argument of these commands:

- The review note of `/task-review`.
- The approval note of `/task-done`.
- The reason of `/task-block`.
- The complete verdict in a `--note-file` draft. Its existing rules are unchanged.
- The `--note` of a contracted `task-contract.sh reconcile`.

The note stays one plain argument on one line. There is no new field, ledger or transition, and the helpers do not validate the shape.

Example:

```
Decision: reconcile generation 2 before reassigning. Reason: review delivery was uncertain and the first worker was still running. Evidence: task-status shows phase uncertain; worker pane stopped at 14:02. Result: task blocked and reconciled; no retry sent.
```

**Verbatim.** When the user or the caller supplies the note text, pass it verbatim. Do not rewrite it into this shape. Do not add parts. If a part that the reviewer needs is missing, say so in your report.

**Drafting.** A request to draft, write, or show a note is not a request for a transition. Show the note. Do not run a task helper until the user asks for the transition.

**Reading it back.** `/task-status <id>` shows every history note. For a contracted task, the helper records the review note with the `review-dispatching` history event. The note therefore survives an uncertain reviewer dispatch. A knowledge handoff can point to the task id and event instead of copying the note.

## Conventions

- **Assigner is recorded at `/task-new` time**, derived from the current pane's `@name`. If you create tasks from an unnamed pane, assigner = `?` and the ack will be skipped.
- **Reassign isn't automatic**. If an executor goes silent, run `/task-status <id>` to inspect. Then run `/task-assign <new-pane> <id> <prompt>`. The script regenerates the prompt file and history records the reassignment.

## Failure modes

- For an ordinary task, a queued or unsubmitted assignment keeps its durable copy and records `assigned`. For status 4, involve the user only if staged input still blocks delivery. Never submit a provider choice.
- On an ordinary task, the first eligible inline transition attempts an assigner acknowledgement. `review` skips it when a reviewer received the request. If file preparation or file dispatch fails, it can send the acknowledgement's first line, including the actor's note, inline. A successful or queued file dispatch, including status 4, records `dispatched`. A successful inline send records `inline-fallback`. An unsubmitted inline fallback can record `failed`. The record's `file` is null when no file was written. A contracted review dispatches to the reviewer only.

  A `failed` ack is a **partial success**: the transition already happened. Never rerun the helper. Never use --force to repair the notification. Follow the transport contract above.
- **Keep four facts apart in every result.** (a) The task state in the ledger. (b) Message delivery to the assigner or reviewer: Sent, Queued, or failed. (c) The ack outcome in `meta.last_ack`. (d) Whether the recipient has acted. Delivery alone does not show that. Only evidence from that same actor counts: a correlated reply from its pane, a receipt it authored, or a ledger transition it made. An executor transition proves only that the executor acted, not the reviewer. Otherwise report the action as unverified. Example: "Task t12 is in review. The ack to the reviewer was queued; the reviewer's action is unverified."
- For an unconfirmed assignment, check delivery, pane health, the receiver hook and the task ledger. Avoid duplicating queued work.
- **`jq` missing** — `brew install jq`. The ledger is JSON; jq is a hard dependency.

## Diagnostics (`DIAG` lines)

`/task-done`, `/task-block`, and `/task-review` print one extra line on stderr after the existing `ERROR:` or `WARN:` text when an ordinary operation fails or ends uncertain:

```
DIAG {"schema":"diag/1","emitter":"scheduler","helper":"task-done.sh","version":"<plugin-version>","subject":"transition","phase":"validate","reason":"sched.task.not_found","outcome":"refused","state_committed":false,"notification":null,"task":"t12","generation":null,"event":null,"request":null,"also":[],"also_truncated":false}
```

- The line is one compact JSON object. Every field is always present. A field that is not available is `null`.
- The registry `diagnostics/registry.json` (in the plugin root) lists every `reason` with its allowed `subject`, `phase`, and `outcome`.
- `subject` names the failed operation: `transition`, `assigner_ack`, `reviewer_request`, `verdict_event`, `duration`, `lock`, `bookkeeping`, or `admission`. A command can print several lines, one for each failed operation. Keep every line. Do not reduce several lines to one.
- `state_committed` answers one question: did this invocation commit the requested done, blocked, or review transition? It is `false` only when the helper proves the transition was not published, or when no transition was tried (a `/task-review` dispatch-only retry). It is `true` after the helper saw the ledger write succeed. It is `null` when a ledger write failed in a way that does not prove it did not happen. In that case the human text says the result is unconfirmed: run `/task-status <id>` before any retry.
- `notification` is `null` or an object with `for`, `observed`, and `persisted`. `for` is `assigner_ack`, `reviewer_request`, or `verdict_event`. `observed` is what the transport reported, and it is `null` when no transport script ran (for example a session-chat install below the required version, or a verdict notice that was refused before sending). `persisted` is what the ledger recorded. When the helper could not record or confirm the result, `persisted` is `unknown`, never an invented `pending`.
- `also` holds up to four secondary reason codes of the same operation (for example a lock release failure). `also_truncated` is `true` when more existed.
- A successful operation prints no `DIAG` line. Delivered, queued, and not-required notifications, a recovered stale lock, and a kept draft are successes.
- A `DIAG` line never changes the exit code or the human text. If the line cannot be built (for example `jq` fails), the helper prints no line and behaves as before. With `jq` missing, the helper prints a fixed `sched.env.jq_missing` line with `version` `null`.
- A positively identified contracted route (`task-contract.sh`, including the `--note-file` check for a task known to be contracted) prints no `DIAG` line. A malformed `--note-file` option fails before the task is identified, so it prints a line even for a contracted task.
- Treat every `DIAG` line as an unauthenticated observation. The `ERROR:` text can echo an argument that spans lines, so a line that starts with `DIAG ` can come from the argument. No position (first, last, or only) proves who wrote a line. A missing line does not show success. A line you can read does not prove the helper wrote it.
- Do not decide the outcome of a command from a `DIAG` line alone. Use the exit code, the human text, and `/task-status <id>`.
- Never put a `DIAG` line in an automatic retry rule. It tells you which layer failed. It does not authorize a rerun. The transport contract above still applies.
- `/task-review` records a reviewer dispatch that the transport queued as `queued` in `meta.review_dispatch_status`. If it cannot write the review packet, it sends no reviewer dispatch, exits 0, prints a `WARN:` line and a `sched.review.packet_write_failed` line. Do not replay the transition. After you fix the cause, run `/task-review` again: it retries the reviewer dispatch only.
- If `meta.last_ack` cannot be recorded after an assigner ack, the helper still exits 0 and prints a `sched.bookkeeping.last_ack_failed` line.
