---
description: "Dispatch an existing scheduler task or reassign a blocked task with a prompt or private draft."
argument-hint: <pane-name> <task-id> [--eta MINUTES] [--stage NAME] [--context NAME|auto] [--reviewer PANE] [--workflow ID] [--force] (<prompt> | --prompt-file PATH)
---

## Instructions

For an ordinary assignment, supply a literal prompt, `--prompt TEXT` or
`--prompt-file PATH` after the flags. A contract accepts a single literal prompt.
At stage `execute` with a reviewer, the executor submits for independent review.
Use `--context auto` only when a separate handoff helps.

For a long or multiline assignment, use `apply_patch` to prepare a private
session-chat draft in the sending pane's own drafts directory. Pass its absolute
path as the final `--prompt-file PATH` (UTF-8, up to 65,536 bytes). The draft
stays in place. Never build a shell command from its contents.

1. Resolve the absolute plugin root from the installed plugin source containing
   this command reference and substitute it literally for `<PLUGIN_ROOT>` below.
   Do not infer it from cwd or hardcode a cache version.

2. Parse `$ARGUMENTS`: first word is target pane, second word is task id, then optional flags, everything after is the prompt. Flags must come before the prompt.
3. `SESSION_SCHEDULER_HOME` (and `SESSION_CONTEXT_HOME` only for explicit `--context NAME`)
   must already be present in this pane's environment, inherited when the agent
   process started (the pane/session launcher sets them — never export or
   derive them here). Run exactly one Bash segment, with no `export`
   beforehand, no `env` or variable-assignment prefix, and no other command
   chained, piped, redirected, or substituted around it:

   ```bash
   bash "<PLUGIN_ROOT>/scripts/task-assign.sh" "<pane-name>" "<task-id>" [flags] "<prompt>"
   ```

   If the script reports either variable is not set — or the inherited values
   differ from the shared homes the panes were launched with — stop and request
   that this pane be relaunched with the correct environment instead of
   deriving another ledger or context store.

   **Transport contract:** `task-assign` performs nested session-chat/tmux
   dispatch. An assignment without a verification contract writes the transition after transport.
   Use existing grants. Request scoped access only if the provider requires it for this exact helper.
   Invoke the installed helper as one literal Bash segment. Never bypass the sandbox. Preserve the recorded role, recipient and authorization.
   Never use --force to repair transport.

   A contracted assignment accepts only the pane, task ID and one prompt. It reserves a generation before dispatch. Chat status 4 means the packet is queued and wake submission is uncertain. Check delivery with the user if blocked. Do not resend, edit input or press Enter. If transport reports an uncertain outcome, inspect the task and follow the assigner's reconciliation procedure before reassigning. Steps 4–7 describe tasks without a verification contract. [Task contracts](../skills/task-contract/SKILL.md)

4. Flags:
   - `--eta MINUTES` — stores `eta_at` as ISO-8601 in `AGENT_PLUGINS_TIME_ZONE` (default `Asia/Kolkata`, `+05:30`); tasks past it are flagged `OVERDUE` in `task-status`/`task-status --board`.
   - `--stage NAME` — set/overwrite the task's stage label (suggested: `plan`, `dispatch`, `execute`, `audit`, `push`).
   - `--context NAME` — attach an existing canonical knowledge snapshot (`^[a-z0-9]+(_[a-z0-9]+)*$`); record `meta.context` and `meta.context_home`, clearing prior handoff keys. The packet retains both context-load commands.
   - `--context auto` — write `$SESSION_SCHEDULER_HOME/handoffs/<task-id>/<nonce>.md`, where the nonce is exactly 32 lowercase hex characters from OS randomness. Each file is never overwritten; an existing path is refused. Directories use 0700 and files use 0600, with symlink and ownership checks. The handoff contains the approved prompt and ledger state, with no live-session summarization. Record its absolute path in `meta.handoff_file` and its absolute home in `meta.handoff_home`, clearing prior context keys. The packet tells the recipient to read that path directly; it is not a knowledge snapshot. Auto does not require, read, create, or resolve `SESSION_CONTEXT_HOME`.
   - `--reviewer PANE` — set or override automatic independent-review routing.
   - `--workflow ID` — set or override the workflow group; `--workflow-id` is an alias.
   - `--force` can override an ordinary status transition or an unmet ordinary prerequisite. Overriding an illegal transition records `forced` in history.
5. An ordinary prerequisite normally needs status `done`. A contracted prerequisite always needs valid admission, including when the dependent task uses `--force`. An ordinary illegal status transition is also refused unless explicitly forced.
6. On hard dispatch failure the ledger and the prompt file are NOT updated; the automatic handoff file is rolled back, along with its per-task handoff directory if empty. Fix the hard transport cause and retry the same legal assignment. A busy target is queued durably. If the chat transport returns 4, `task-assign` records the assignment, reports `Dispatch: unsubmitted`, and returns 0. The packet is queued and wake submission is uncertain. Check delivery with the user if blocked. Do not resend, edit input or press Enter. Successful dispatch records the absolute shared homes for the recipient.
7. Report the saved task ID and assignee, plus `handoff: <absolute path>` for auto or `context: NAME` for an explicit snapshot. First successful assignment stamps `started_at`. The helper records metadata, status, history and the prompt digest together under the task lock. It then replaces the prompt file. If publication fails or stops after dispatch, check `task-status` and Chat delivery. Never resend accepted work. Follow [ordinary assignment recovery](../skills/task-assign/references/ledger.md#ordinary-assignment-recovery). Value-taking flags require a value.
8. If the target pane is missing or duplicated, suggest checking `$session-chat:panes` and `$session-chat:whoami`.
9. Keep the delivery receipt separate from evidence that the assignee acted.

For a task without a verification contract, reassignment without `--context` clears all four attachment keys: `meta.context`, `meta.context_home`, `meta.handoff_file`, and `meta.handoff_home`. Locks cover ledger read-modify-write operations only, not transport. If two assignments of one task overlap, both recipients get their text and the last recorded assignment counts, so coordinate assignments to each task serially.
