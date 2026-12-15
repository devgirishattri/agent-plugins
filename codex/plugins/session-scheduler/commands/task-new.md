---
description: "Create a scheduler task and optionally assign it to a named executor in one request."
argument-hint: <name> [--meta k=v] [--stage NAME] [--depends-on id1,id2] [--reviewer PANE] [--workflow ID] [--assign PANE [--eta MIN] [--context NAME|auto] (--prompt TEXT | --prompt-file PATH)]
---

## Instructions

Create only when the task needs a durable record. For authorized work ready
to start, put `--assign PANE [--eta MIN] [--context NAME|auto]` last with
one final `--prompt TEXT` or `--prompt-file PATH`. For an explicit verification
contract, create first, attach the contract, then assign separately.

For a long or multiline assignment, use `apply_patch` to prepare a private
session-chat draft in the sending pane's own drafts directory. Pass its absolute
path as the final `--prompt-file PATH` (UTF-8, up to 65,536 bytes). The draft
stays in place. Never build a shell command from its contents.

Use existing grants. Request scoped access only if the provider requires it for this exact helper.
Use one literal Bash segment. Report the ID and delivery result. If creation
succeeded but delivery is uncertain, check that ID and the recipient before
retrying. Never recreate the task, duplicate a queued dispatch or use --force to repair delivery.

For reviewed Git use `--stage execute --workflow ID --reviewer PANE --meta approval_mode=git`.
Use distinct owner, executor and reviewer panes. For a separate correction, keep
the original workflow and add `--meta fix_of=ORIGINAL_ID`.

1. Resolve the absolute plugin root from the installed plugin source containing
   this command reference and substitute it literally for `<PLUGIN_ROOT>` below.
   Do not infer it from cwd or hardcode a cache version.

2. `SESSION_SCHEDULER_HOME` must already be present in this pane's environment,
   inherited when the agent process started (the pane/session launcher sets it —
   never export or derive it here). Run exactly one Bash segment, with no
   `export` beforehand, no `env` or variable-assignment prefix, and no other
   command chained, piped, redirected, or substituted around it:

   ```bash
   bash "<PLUGIN_ROOT>/scripts/task-new.sh" $ARGUMENTS
   ```

   If the script reports `SESSION_SCHEDULER_HOME` is not set, stop and request
   that this pane be relaunched with the correct environment instead of
   deriving another ledger.

3. Options:
   - `--meta k=v` — free-form metadata (repeatable).
   - `--stage NAME` — optional pipeline stage label (suggested: `plan`, `dispatch`, `execute`, `audit`, `push`).
   - `--depends-on id1,id2` records comma-separated existing task IDs. Ordinary prerequisites must be `done` unless `--force` overrides their status. A contracted prerequisite always requires valid admission.
   - `--reviewer PANE` — independent reviewer automatically dispatched by `task-review`.
   - `--workflow ID` — workflow group; `--workflow-id` is an alias.
4. Report the created task id, name, and stage/dependencies if set.
