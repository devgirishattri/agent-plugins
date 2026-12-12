## 8. Apply — one item at a time, only after approval

Process the approved items **one at a time, in sequence** — never batch two
applies against the same pre-computed hashes, because MEMORY.md's content (and
hash) changes after every successful apply. For each item:

1. **Re-Read** `<STORE_PATH>/MEMORY.md` right now (fresh — not the copy from
   step 3, which can be stale after a prior item in this same loop) and build
   this item's final MEMORY.md content from the *current* bytes.
2. **Write with the file-editing tool** (not a heredoc) the final target content to a scratch
   file — the "staged target" — and the final MEMORY.md content to another
   scratch file — the "staged index." For a CREATE, still write the staged
   target file (it's the whole new file's content).
3. Compute the CAS hashes, each its own plain, separate Bash step:
   - `--expect-index`: `shasum -a 256 "<STORE_PATH>/MEMORY.md"` (the file you
     just re-read, taken **immediately** before this apply call — not an
     earlier snapshot).
   - `--expect-target`: literal `absent` for a CREATE; otherwise
     `shasum -a 256 "<STORE_PATH>/<target>.md"` on the current file.
   - If this item is an inbox candidate: `--expect-candidate` is the **raw**
     sha256 of the whole current `<STORE_PATH>/.inbox/<id>.md` file (not the
     semantic capture key) — `shasum -a 256 "<STORE_PATH>/.inbox/<id>.md"`.
4. Invoke exactly one literal Bash segment:
   ```
   bash "<PLUGIN_ROOT>/scripts/memory-write.sh" apply \
     --store <STORE_PATH> --target <basename>.md \
     --staged-target <scratch-target-file> --staged-index <scratch-index-file> \
     --expect-target <sha256|absent> --expect-index <sha256> \
     [--candidate <capture-id> --expect-candidate <raw-sha256>]
   ```
   Include `--candidate`/`--expect-candidate` **only** for inbox-candidate
   items; omit both for session-learning items (there is no stored candidate
   to consume).
5. Handle the exit code. **Every** mutation goes through this one call. Report
   every exit. Never work around one.

   | Code | Meaning | Required action |
   |---|---|---|
   | `0` | Success. | Report the created or updated file. For a candidate item, report that it was consumed from the inbox. Continue to the next item (back to sub-step 1). |
   | `2` | Usage error in how this skill built the call. This is a bug in this workflow, not the user's data. | Stop and report. Do not guess at a different argv. |
   | `3` | Store resolution failed. This should not happen once step 2 succeeded. | Stop and report. |
   | `4` | CAS mismatch or store-integrity failure. Something changed the store concurrently since your last read, or a candidate was tampered with. | **Do not retry blindly.** Re-read the current state. Re-run the step-6 diff for this item against the fresh content. Re-present it to the user for a fresh approval before you try again. |
   | `5` | The store is locked by a concurrent writer. | **Report the message (it names the exact `unlock` recovery command) and stop.** Never retry in a loop. Never run `unlock` yourself. That is a human decision. |
   | `6` | Reviewer-role refusal, or an unresolved fleet identity inside tmux. This is expected, correct behavior in a `*-reviewer` pane or an unnamed fleet pane. | **Relay the single stderr line verbatim and stop.** Never retry. Never work around it (for example by unsetting `KNOWLEDGE_PANE_NAME` yourself). |

**Approved dismissals** — one candidate at a time, after the approved
CREATE/UPDATE items:

1. Re-read the candidate and compute its raw sha256 immediately before the
   call: `shasum -a 256 "<STORE_PATH>/.inbox/<id>.md"`. It must match the hash
   shown in the approved disposition; otherwise stop and re-present the
   changed candidate. Use that approved hash as `--expect-candidate`.
2. Invoke exactly one literal Bash segment:
   ```
   bash "<PLUGIN_ROOT>/scripts/memory-write.sh" dismiss \
     --store <STORE_PATH> --candidate <capture-id> --expect-candidate <raw-sha256>
   ```
3. Exit codes mean the same as for `apply`. `4` covers a changed candidate
   (re-read and re-present it) and the case where both a pending and a
   dismissed copy of the same id exist — relay it and stop; never delete
   either copy yourself. A re-run for an already-dismissed candidate with the
   same bytes is a no-op success.

If the user later wants a dismissed candidate back, the reverse is
`memory-write.sh restore` with the same `--store --candidate
--expect-candidate` arguments. It only runs on an explicit user request that
names the candidate: show its id and the raw sha256 of
`.inbox/.dismissed/<id>.md`, and pass exactly that displayed hash.

If the batch is empty (nothing was approved), skip straight to step 9 having
made zero writes.

## 9. Exit gate

Re-run the same three baseline commands from step 2:

```
bash "<PLUGIN_ROOT>/scripts/memory-lint.sh" --store <STORE_PATH>
bash "<PLUGIN_ROOT>/scripts/memory-index.sh" --store <STORE_PATH>
bash "<PLUGIN_ROOT>/scripts/memory-backlinks.sh" --store <STORE_PATH> report
```

Report the results to the user:

1. Verify that no new `ERROR`, drift, or collision findings were introduced.
   Report the result.
2. Restate any dangling links (pre-existing or newly flagged in step 6).
3. Summarize what was created and what was updated.
4. Summarize which inbox candidates were promoted, which were dismissed, and
   which were left pending.
5. Report anything the user declined.

Remove the scratch directory before this final report. Do this also when the
user declines everything, or when you stop on an exit that you will not retry.
Keep it while a re-presented diff still waits for approval.
- Remove only the recorded literal path that this run created, in one separate
  Bash segment (`rm -rf "<scratch-dir>"`). Never use a glob, a parent
  directory, a store path, or a path that this run did not create.
- Never remove a file or directory that the user named or supplied.
- If `distill` composes this workflow, leave the directory. Distill removes its
  own scratch directory.
- If the harness or the role denies the removal, do not retry it and do not
  bypass the denial. If the removal fails for any reason, name the remaining
  path in the report.
- Scratch removal is not a store write and needs no separate approval.
