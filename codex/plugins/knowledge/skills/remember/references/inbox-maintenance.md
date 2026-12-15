# Inbox maintenance

Resolve `<PLUGIN_ROOT>` from the installed [remember skill](../SKILL.md). Use the same store for every step of the requested operation.

## Listing candidates

Run exactly one literal Bash segment:
```
bash "<PLUGIN_ROOT>/scripts/memory-remember.sh" [--store <path>] --list [--expired-only]
```
Output is zero or more tab-separated rows, `<id>\t<created>\t<age-days>\t<expired|active>\t<sensitivity>`, in id order. No rows (exit `0`, empty output) means no pending candidates. Report that plainly. It is not an error. Exit `3` means the store could not be resolved. Exit `4` signals an integrity failure. Present the candidates as a readable table. Never fabricate a row that the script did not print.

## Dismissed candidates

`$knowledge:consolidate` can **dismiss** a reviewed candidate (obsolete,
duplicate, or session residue) after the user approves that disposition: the
file moves to `.inbox/.dismissed/<id>.md`, keeps its content, and no longer
counts as pending, so the consolidation nudge stops reporting it. Recapturing
identical content is a no-op; different content gets a new id and is pending
again. List dismissed candidates read-only with:

```
bash "<PLUGIN_ROOT>/scripts/memory-remember.sh" [--store <path>] --list --dismissed [--expired-only]
```

To undo a dismissal, run `memory-write.sh restore
--store <resolved-store-path> --candidate <id> --expect-candidate <sha256 of
.inbox/.dismissed/<id>.md>`. Do this only on explicit user request. Dismissal
never deletes. Purge (below) is the only deletion path, and it does not touch the
dismissed archive.

**Downgrade.** Before you install an older knowledge release, consolidate,
dismiss, or back up the pending inbox. Restore dismissed candidates you want
pending only on explicit user request. Older releases cannot read new-format
candidates or the dismissed archive. [Compatibility guidance](../../knowledge/references/compatibility.md)

## Purging candidates

Run purge only when the user explicitly asks to delete pending or expired candidates.
Never run purge on your own initiative or from implicit selection.

Purge is destructive. It is separate from `$knowledge:consolidate`, the normal
way candidates leave the inbox. Purge uses a two-call PLAN/APPLY protocol on
`memory-write.sh` directly. There is no purge planner script.

1. **Plan** — run exactly one literal Bash segment, choosing either `--expired` or a specific `--ids <id,...>` (comma-separated ids from the `--list` output above):
   ```
   bash "<PLUGIN_ROOT>/scripts/memory-write.sh" purge --store <resolved-store-path> (--expired | --ids <id,...>)
   ```
   `--store` here must be the actual resolved absolute store path — `memory-write.sh` itself never falls back to a default. Use the explicit path the user gave, `$KNOWLEDGE_MEMORY_HOME` if set, or the absolute store selected by canonical discovery for the preceding listing. Discovery uses `<repo-root>/.agents/memory` when it contains `MEMORY.md`, otherwise its single eligible direct child containing that index. Save the plan's stdout (one `<id> <sha256> <created> <expired|active>` line per candidate) to a file. Show it to the user verbatim. If the plan is empty, stop here: there is nothing to purge.
2. **Get user approval** for exactly which candidates to delete. Never apply without an explicit go-ahead.
3. **Apply** — run exactly one literal Bash segment with the SAME selector and the saved plan file as the manifest:
   ```
   bash "<PLUGIN_ROOT>/scripts/memory-write.sh" purge --store <same-resolved-path> (--expired | --ids <id,...>) --manifest <saved-plan-file> --confirm <same-resolved-path>
   ```
   `--confirm` must byte-equal `--store`. This restated store path IS the confirmation token.

Purge exit codes:

| Code | Meaning | Required action |
|---|---|---|
| `0` | Purged. One `purged: <id>` line per deleted candidate. | Report the lines. |
| `4` | The manifest no longer matches the live inbox (a candidate changed, or an `--expired` one is no longer expired). | Relay the message and re-plan. Never retry blindly with the same manifest. |
| `4` with `pending memory journal` | An earlier write was interrupted, and its journal can still need the candidate. Nothing was deleted. | Relay the message. Do not delete the journal. Offer the `memory-write.sh recover` command that the message names, and run it only when the user agrees. It prints whether the interrupted write was completed or undone. If `recover` also returns `4`, relay its message and stop. The message says what remains to be done, and the user decides whether to do it. After recovery, make a new plan. |
| `2`, `5`, `6` | The same usage, lock, and reviewer-refusal conditions as in capture. | Follow the [capture exit table](../SKILL.md#capturing-a-candidate). |
