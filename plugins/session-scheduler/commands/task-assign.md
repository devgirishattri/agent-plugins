---
description: "Dispatch an existing scheduler task or reassign a blocked task with a prompt or private draft."
argument-hint: <pane> <id> [--eta MINUTES] [--stage NAME] [--context NAME|auto] [--reviewer PANE] [--workflow ID] [--force] (<prompt> | --prompt-file PATH)
allowed-tools: Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/task-assign.sh" *)
---

## Instructions

For an ordinary assignment, supply a literal prompt, `--prompt TEXT` or
`--prompt-file PATH` after the flags. A contract accepts a single literal prompt.
At stage `execute` with a reviewer, the executor submits for independent review.
Use `--context auto` only when a separate handoff helps.

For a long or multiline assignment, use the Write tool to prepare a private
session-chat draft in the sending pane's own drafts directory. Pass its absolute
path as the final `--prompt-file PATH` (UTF-8, up to 65,536 bytes). The draft
stays in place. Never build a shell command from its contents.

For lifecycle rules or recovery, see [the scheduler guide](../references/workflow.md).

Lead with the result. Add text only for errors or the follow-ups below. Parse `$ARGUMENTS` as: first word = pane, second = task id, then optional flags, rest = prompt. Put flags before the prompt text.

A task with a verification contract (see the `task-contract` skill) accepts only `<pane> <id> <prompt>`. Its options must already be task metadata. `--force` never bypasses the contract or an unadmitted contracted dependency. Contract assignment reserves a generation before dispatch. Chat status 4 means the packet is queued and wake submission is uncertain. Check delivery with the user if blocked. Do not resend, edit input or press Enter. If transport reports an uncertain outcome, inspect the task and follow the assigner's reconciliation procedure. [Task contracts](../skills/task-contract/SKILL.md)

`SESSION_SCHEDULER_HOME` must already be present in this session's environment. `SESSION_CONTEXT_HOME` must also be present when you use `--context NAME`. `--context auto` does not need it. Each required variable is inherited when the agent process started. The pane/session launcher sets it. Never export or derive it here.

Run the helper as exactly one Bash segment. Use no `export` beforehand and no `env` or variable-assignment prefix. Chain, pipe, redirect, or substitute no other command around it:

```
bash "${CLAUDE_PLUGIN_ROOT}/scripts/task-assign.sh" "<pane>" "<id>" [flags] "<prompt>"
```

If the script reports that a required variable is not set, stop. Stop also if your inherited values differ from the shared homes your panes were launched with. Resume in a correctly launched pane. Do not derive another ledger or context store.

Flags for tasks without a verification contract:
- `--eta MINUTES` — expected completion window. It stores `eta_at` as ISO-8601 in `AGENT_PLUGINS_TIME_ZONE` (default `Asia/Kolkata`, `+05:30`). Tasks past their ETA show an `OVERDUE` flag in `/task-status` and `/task-status --board`.
- `--stage NAME` — set or overwrite the task's stage label. Suggested labels: `plan`, `dispatch`, `execute`, `audit`, `push`.
- `--context NAME` — attach a knowledge context snapshot (`$SESSION_CONTEXT_HOME/NAME.md`). `NAME` must be canonical `snake_case` (`^[a-z0-9]+(_[a-z0-9]+)*$`). Hyphens, uppercase, leading or trailing underscores, and doubled underscores are invalid. The script rejects a non-canonical name before any side effect. It errors if the snapshot is missing. The generated prompt tells the executor to run `/knowledge:context-load NAME` first, with the absolute context home embedded as provenance. The script records `meta.context` and `meta.context_home` on the task. This is the only form that needs `SESSION_CONTEXT_HOME`.
- `--context auto` — generate a **scheduler-owned** handoff and attach it. The handoff derives from the approved prompt and ledger state. It does not summarize the live session. The script writes it to `handoffs/<task-id>/<nonce>.md` under the shared scheduler home, with mode 0600. The nonce is 32 lowercase hex digits from OS randomness, never the task id or a timestamp. The file is never overwritten: every assignment adds a new file. This form does not touch the knowledge context store. The packet carries the absolute handoff path under a `## Handoff` heading ("read it first"). The ledger records `meta.handoff_file` and `meta.handoff_home` and clears any `meta.context`. The script removes the handoff automatically if the dispatch rolls back. `/tasks-clean` sweeps it together with the task.
- A reassignment with neither form clears all four attachment keys (`meta.context`, `meta.context_home`, `meta.handoff_file`, `meta.handoff_home`). Earlier handoff files stay on disk until `/tasks-clean`.
- `--reviewer PANE` — record a reviewer pane as `.reviewer` on the task. When the executor runs `/task-review`, the audit request is auto-dispatched to this pane. The dispatch is durable. A busy reviewer recovers it on its next turn.
- `--workflow ID` — group this assignment under a workflow id (`meta.workflow_id`). List the group with `/task-status --workflow ID`.
- `--force` can override an ordinary status transition or an unmet ordinary prerequisite. Overriding an illegal transition records `forced` in history.

For tasks without a verification contract:
- Ordinary prerequisites must be `done` unless `--force` overrides their status. A contracted prerequisite always requires valid admission.
- A task that you assign to your own pane sends no message. The prompt file keeps its text.
- If the script reports that session-chat dispatch failed, the ledger and the prompt file were NOT updated. This happens only on a **hard failure**. Examples: no `/whoami`, an unknown or ambiguous target, a durable-queue failure, or unavailable or incompatible session-chat. A **busy** recipient is *not* a failure. The dispatch is durably queued and the ledger still flips to `assigned`. Do not treat busy as a rollback cause. An **unsubmitted** dispatch (session-chat status 4, wake submission uncertain) is not a rollback cause either: the prompt stays, the ledger flips to `assigned`, the output says `dispatch: unsubmitted`, and a WARN names the pane. Check delivery with the user if blocked. Do not resend, edit input or press Enter. Never re-run `/task-assign`. On a hard failure, fix the cause and retry.
- The first successful assignment stamps `started_at` on the task.
- Report the task state (`assigned`) and the dispatch delivery (Dispatched, Queued, or failed) as separate facts. Delivery alone is not evidence that the executor has acted. Report the executor's action as unverified unless separate evidence from the executor exists. Valid evidence is a correlated reply from the executor pane, a receipt the executor authored, or a ledger transition the executor made (such as `/task-review`, `/task-done`, or `/task-block`).
- Both providers publish assignment metadata, status, history and the prompt digest together under `locks/<id>.lock/`. They then replace the prompt file. Transport runs outside the lock. If assignments overlap, the last recorded one counts. Coordinate them serially.
- If publication fails or stops after dispatch, check `/task-status` and Chat delivery. Never resend accepted work. Follow [ordinary assignment recovery](../references/workflow.md#ordinary-assignment-recovery).
- The dispatched prompt always embeds the **absolute** shared ledger home as provenance. The executor verifies that its inherited `SESSION_SCHEDULER_HOME` matches this ledger. With `--context NAME` only, the prompt also embeds the context home. The executor then also verifies that its inherited `SESSION_CONTEXT_HOME` matches. `--context auto` never requires, reads, or resolves `SESSION_CONTEXT_HOME`. If a checked variable is absent or differs, the executor stops and requests a relaunch. The script also records the absolute home as `meta.scheduler_home`.
- The script refuses dispatch if the installed session-chat is below the required floor (durable inbox). Update session-chat, or override with `SESSION_SCHEDULER_SKIP_VERSION_CHECK=1`.
- Transport: dispatch itself is nested session-chat/tmux transport. Use existing grants. Request scoped access only if the provider requires it for this exact helper. Use one literal Bash segment. Never bypass the sandbox or change the authorized actor, route or scope. Never use --force to repair transport.
