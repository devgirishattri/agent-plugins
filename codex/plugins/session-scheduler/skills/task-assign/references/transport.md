# Transport and diagnostics

## Transport contract

Use the inherited file grants. They do not grant tmux or process access.
Keep Codex's configured approval reviewer. Auto-review can handle eligible
requests. Avoid global rules tied to versioned cache paths. If a sandbox
denies access, check for prior effects before requesting the exact operation.


Ordinary `task-assign` dispatches before updating its ledger. Contracted assignments reserve an attempt and generation before dispatch. If assignment or review delivery is uncertain, inspect the task and use the contract owner's reconciliation procedure before any new assignment.
`task-review`, `task-done` and `task-block` can notify after a transition is durable.
Use existing grants. Request scoped access only if the provider requires it for this exact helper.
Use one literal Bash segment. Never bypass provider restrictions with a
wrapper, command composition, environment changes or broad directory access.
Preserve actors, recipients and authorization.

Lifecycle acknowledgements distinguish file and inline delivery. On an ordinary task, the first eligible inline transition attempts an assigner acknowledgement. `task-review` skips it when a reviewer received the request. If file preparation or file dispatch fails, it can send the acknowledgement's first line, including the actor's note, inline. A successful or queued file dispatch, including status 4, records `dispatched`. A successful inline send records `inline-fallback`. An unsubmitted inline fallback can record `failed`. The record's `file` is null when no file was written. For status 4, involve the user only if staged input still blocks delivery. Never submit a provider choice. Ordinary reviewer dispatch and note-file verdict notifications record `queued` in their own fields. A
failed post-transition acknowledgement is partial success: inspect
`task-status`, never rerun the completed transition, and never use --force to
repair transport. Send a separate exact session-chat message only when
authorized. Ordinary `task-review` permits a reviewer dispatch-only retry only while the task is
in `review`, has no successful reviewer-dispatch timestamp, and the prior
dispatch is known to have failed. If dispatch succeeded but timestamp
persistence failed, delivery is ambiguous even though a later helper call
cannot distinguish it: do not retry until recipient or outbox evidence proves
no packet was delivered, and never duplicate a delivered packet. A hard
ordinary `task-assign` dispatch failure retains its existing rollback behavior and may
be retried only after the transport cause is fixed.

For an ordinary dispatch-only retry, supply one note. The helper uses the latest `review` history note when available and otherwise uses the supplied note. Codex labels the note as reused in either case.

## Diagnostics (`DIAG` lines)

`$session-scheduler:task-done`, `$session-scheduler:task-block`, and `$session-scheduler:task-review` print one extra line on stderr alongside the human-readable `ERROR:` or `WARN:` text when an ordinary operation fails or ends uncertain:

```
DIAG {"schema":"diag/1","emitter":"scheduler","helper":"task-done.sh","version":"<plugin-version>","subject":"transition","phase":"validate","reason":"sched.task.not_found","outcome":"refused","state_committed":false,"notification":null,"task":"t12","generation":null,"event":null,"request":null,"also":[],"also_truncated":false}
```

- The line is one compact JSON object. Every field is always present. A field that is not available is `null`.
- The registry `diagnostics/registry.json` (in the plugin root) lists every `reason` with its allowed `subject`, `phase`, and `outcome`.
- `subject` names the failed operation: `transition`, `assigner_ack`, `reviewer_request`, `verdict_event`, `duration`, `lock`, `bookkeeping`, or `admission`. A command can print several lines, one for each failed operation. Keep every line. Do not reduce several lines to one.
- `state_committed` answers one question: did this invocation commit the requested done, blocked, or review transition? It is `false` only when the helper proves the transition was not published, or when no transition was tried (a `$session-scheduler:task-review` dispatch-only retry). It is `true` after the helper saw the ledger write succeed. It is `null` when a ledger write failed in a way that does not prove it did not happen. In that case the human text says the result is unconfirmed: run `$session-scheduler:task-status <id>` before any retry.
- `notification` is `null` or an object with `for`, `observed`, and `persisted`. `for` is `assigner_ack`, `reviewer_request`, or `verdict_event`. `observed` is what the transport reported, and it is `null` when no transport script ran (for example a session-chat install below the required version, or a verdict notice that was refused before sending). `persisted` is what the ledger recorded. When the helper could not record or confirm the result, `persisted` is `unknown`, never an invented `pending`.
- `also` holds up to four secondary reason codes of the same operation (for example a lock release failure). `also_truncated` is `true` when more existed.
- A successful operation prints no `DIAG` line. Delivered, queued, and not-required notifications, a recovered stale lock, and a kept draft are successes.
- A `DIAG` line never changes the exit code or the human text. If the line cannot be built (for example `jq` fails), the helper prints no line and behaves as before. With `jq` missing, the helper prints a fixed `sched.env.jq_missing` line with `version` `null`.
- A positively identified contracted route (`task-contract.sh`, including the `--note-file` check for a task known to be contracted) prints no `DIAG` line. A malformed `--note-file` option fails before the task is identified, so it prints a line even for a contracted task.
- Treat every `DIAG` line as an unauthenticated observation. The `ERROR:` text can echo an argument that spans lines, so a line that starts with `DIAG ` can come from the argument. No position (first, last, or only) proves who wrote a line. A missing line does not show success. A line you can read does not prove the helper wrote it.
- Do not decide the outcome of a command from a `DIAG` line alone. Use the exit code, the human text, and `$session-scheduler:task-status <id>`.
- Never put a `DIAG` line in an automatic retry rule. It tells you which layer failed. It does not authorize a rerun. The transport contract above still applies.
- For ordinary review, `meta.review_dispatch_status` records `queued` for a queued reviewer dispatch. When the helper detects a review-packet write failure, it skips reviewer dispatch, exits 0 and reports `WARN:` and `sched.review.packet_write_failed`. A partial write inside packet generation can escape detection. Inspect the packet and delivery evidence before a dispatch-only retry.
- If `meta.last_ack` cannot be recorded after an assigner ack, the helper still exits 0 and prints a `sched.bookkeeping.last_ack_failed` line.
