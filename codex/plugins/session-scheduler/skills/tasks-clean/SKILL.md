---
name: tasks-clean
description: "Dry-run or delete old scheduler task records."
---

# Tasks Clean

Resolve the absolute plugin root from this selected skill's installed source
path: it is the directory two levels above this `SKILL.md`. Substitute that
absolute path literally for `<PLUGIN_ROOT>` below; never infer it from the
working directory or hardcode a marketplace cache version.

`SESSION_SCHEDULER_HOME` must already be present in this pane's environment,
inherited when the agent process started (the pane/session launcher sets it —
never export or derive it here). Every invocation below must be exactly one
Bash segment, with no `export` beforehand, no `env` or variable-assignment
prefix, and no other command chained, piped, redirected, or substituted around
it. If the script reports the variable is not set, stop and request a pane
relaunch with the correct environment instead of deriving another ledger.

Use explicit positive durations such as `7d`, `12h`, `30m` or `60s`. The default is `7d`.
Never drop a filter or unit. If the user supplied a bare number, clarify the intended unit
before applying. A bare chat value previews seconds. A bare scheduler value previews days.

Preview first. Omit `--apply` and any prior digest. Show the normalized age, filters and
the exact task candidates and separate `Orphans:` list. If both lists are empty,
report that and stop.

```bash
bash "<PLUGIN_ROOT>/scripts/tasks-clean.sh" <preview filters>
```

If (and only if) `--apply` was in the user's original arguments, ask for
explicit confirmation. Use structured `request_user_input` when available in
the current mode; otherwise ask a direct blocking Yes/No question. Put
cancellation first and mark it recommended. Default, missing, or ambiguous
answers cancel deletion.

When the original arguments did not contain `--apply`, stop after the preview
and tell the user to invoke the skill again with `--apply` if they want to
delete. Do not prompt and never add `--apply` yourself.

After confirmation use the exact preview filters and the printed digest.

```bash
bash "<PLUGIN_ROOT>/scripts/tasks-clean.sh" <preview filters> --apply --preview-sha256 "<printed digest>"
```

If the digest is missing or the selection changes, stop. Preview again and get fresh confirmation.
The helper checks the selection under the affected task locks before deletion. A failure during
removal can leave partial progress. Inspect the remaining records before proposing a new preview.
Never honor `--apply` without confirmation.
Report cancellation or the deleted count. A preview reports candidates, not deletions.
Include retained tasks and orphan cleanup outcomes when the helper reports them.

`--older-than N` means days for a bare integer; `d`, `h`, `m`, and `s` suffixes specify units explicitly. All value-taking flags require a value. Selection includes all statuses unless narrowed by `--status`.

Keep any task referenced in `depends_on` by a task outside the deletion set, reporting `kept <id> (referenced by <ids>)`. Each deleted task removes exactly `tasks/<id>.json`, `prompts/<id>.md`, `prompts/<id>-review.md`, `prompts/<id>-ack-done.md`, `prompts/<id>-ack-blocked.md`, `prompts/<id>-ack-review.md`, `handoffs/<id>/`, `locks/<id>.lock/`, and a leftover assignment draft `locks/<id>.prompt.XXXXXX`. Never use task-prefix globs that could consume another task's artifacts.

Cleanup preserves a surviving task’s base prompt when its name coincides with a review or acknowledgement file.

The same age threshold selects orphan `handoffs/<id>/` directories and known-suffix prompt files whose task JSON is absent, using their mtime. Preview these under `Orphans:` and delete only with confirmed `--apply`. Cleanup is explicit, not automatic.

Cleanup always retains contracted tasks and their evidence in v1.
Cleanup retains tasks that hold or await a resource and all their direct and indirect prerequisites.
If it cannot verify a reservation or its dependencies, cleanup stops.

Recorded verdict events also own `prompts/<id>-verdict-<event>.md` and the
corresponding `-notice.md` file. Cleanup preserves another surviving task
whose base prompt has the same name. The orphan sweep recognizes these names
and retains them while their task exists.
