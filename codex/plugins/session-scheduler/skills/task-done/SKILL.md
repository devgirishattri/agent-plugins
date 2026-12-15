---
name: task-done
description: "Mark a scheduler task done (records duration) and notify the assigner when possible."
---

# Task Done

Complete ordinary work from `assigned`. For stage `execute` with a reviewer, only the designated reviewer may close a task already in `review`. The helper records duration when known.
For reviewed Git, bind the verdict to the current request. Start the note with
`APPROVE <full-subject-digest> <request-id> <evidence>` only after independent verification.
Missing evidence or a changed subject requires fresh review. Completion grants no release permission.

Inspect the current task, role, subject and contract. Preserve a supplied note verbatim.
Resolve `<PLUGIN_ROOT>` two levels above this installed skill directory's `SKILL.md`.
Require the launch-inherited `SESSION_SCHEDULER_HOME` to match the assignment.
If missing or different, stop for a relaunch. Never derive or export it.

For a [verification contract](../task-contract/SKILL.md), use its current `--generation N` and role rules.
Only the bound reviewer can approve after the required checks pass. The assignee can block while assigned,
the reviewer while in review. Refresh stale evidence. Omit generation on ordinary tasks.

Run one literal Bash segment without wrappers, prefixes, substitutions, pipes, redirects or chaining.
Use existing grants. Request scoped access only if the provider requires it for this exact helper.
Approval covers transport only. Keep the assigned recipient and permissions.
Choose one inline note or one existing private draft in your pane's own drafts directory. Never mix them.

```bash
bash "<PLUGIN_ROOT>/scripts/task-done.sh" "<id>" [--generation N] "<note>"
bash "<PLUGIN_ROOT>/scripts/task-done.sh" "<id>" [--generation N] --note-file "<own-draft>"
```

Contracted inline notes update the ledger only. A file verdict also records an event and can notify.
Report task ID, state, reason and notification separately. Delivery does not prove recipient action.
After a warning or timeout, inspect `$session-scheduler:task-status <id>` first.
If committed, never rerun the transition or use --force to repair delivery.
Do not duplicate a file verdict with a separate reply.
For files, delivery failures or a refused transition, use [verdict details](../task-assign/references/verdicts.md).
