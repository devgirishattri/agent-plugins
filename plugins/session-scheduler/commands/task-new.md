---
description: "Create a scheduler task and optionally assign it to a named executor in one request."
argument-hint: <name> [--meta key=value ...] [--stage NAME] [--workflow ID] [--reviewer PANE] [--depends-on id1,id2] [--assign PANE [--eta MIN] [--context NAME|auto] (--prompt TEXT | --prompt-file PATH)]
allowed-tools: Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/task-new.sh" *)
---

## Instructions

Create only when the task needs a durable record. For authorized work ready
to start, put `--assign PANE [--eta MIN] [--context NAME|auto]` last with
one final `--prompt TEXT` or `--prompt-file PATH`. For an explicit verification
contract, create first, attach the contract, then assign separately.

For a long or multiline assignment, use the Write tool to prepare a private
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

Lead with the result. Add text only for errors or the follow-ups below. Run the script and relay its output.

`SESSION_SCHEDULER_HOME` must already be present in this session's environment. It is inherited when the agent process started. The pane/session launcher sets it. Never export or derive it here.

Run the helper as exactly one Bash segment. Use no `export` beforehand and no `env` or variable-assignment prefix. Chain, pipe, redirect, or substitute no other command around it. Parse `$ARGUMENTS` as: task name, then options. Pass the name and each option value as one quoted argument with its text unchanged. Inside the double quotes escape only `"`, `$`, backticks and backslashes. Leave apostrophes as they are.

```
bash "${CLAUDE_PLUGIN_ROOT}/scripts/task-new.sh" "<name>" [options]
```

If the script reports that `SESSION_SCHEDULER_HOME` is not set, stop. Resume in a correctly launched pane. Do not derive another ledger.

Options:
- `--meta key=value` — free-form metadata (repeatable).
- `--stage NAME` — optional pipeline stage label. Suggested labels: `plan`, `dispatch`, `execute`, `audit`, `push`. Any alphanumeric/`_`/`-` label works.
- `--workflow ID` — group related tasks under a workflow id (stored as `meta.workflow_id`); list them together with `/task-status --workflow ID`.
- `--reviewer PANE` — record a reviewer pane on the task (stored as `.reviewer`). When the executor runs `/task-review`, the audit request is auto-dispatched to this pane.
- `--depends-on id1,id2` records comma-separated existing task IDs. Ordinary prerequisites must be `done` unless `--force` overrides their status. A contracted prerequisite always requires valid admission.

The new task id has the form `task-<epoch>-<8 hex>`. The hex comes from `/dev/urandom` only; with no usable `od`/`/dev/urandom` the command stops with an error and creates nothing. The ledger file is created exclusively, so a colliding id is refused and the existing task stays unchanged. Older bare 8-hex ids remain valid everywhere.

For creation alone, report the task ID and name.
