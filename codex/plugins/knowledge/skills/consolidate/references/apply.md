## 8. Apply — one item at a time, only after approval

Process the approved items **one at a time, in sequence**. Each item has its own hashes, because MEMORY.md changes after every successful apply. For each item:

1. Run `shasum -a 256` on the staged target and the staged index. Both must equal the approved staged hashes. If one differs, stop and present the item again.
2. Invoke exactly one literal Bash segment. Pass the approved hashes. Never hash the store files again for these flags. A new hash always matches the current file, so it hides a change made after approval and the write overwrites that change:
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
3. Handle the exit code. **Every** mutation goes through this one call. Report
   every exit. Never work around one. After any exit other than `0`, do not
   apply the later items. They build on this one.

   | Code | Meaning | Required action |
   |---|---|---|
   | `0` | Success. | Report the created or updated file. For a candidate item, report that it was consumed from the inbox. Continue to the next item (back to sub-step 1). |
   | `2` | Usage error in how this skill built the call. This is a bug in this workflow, not the user's data. | Stop and report. Do not guess at a different argv. |
   | `3` | Store resolution failed. This should not happen once step 2 succeeded. | Stop and report. |
   | `4` | A conflict, a store-integrity failure or an interrupted write. It does not prove that nothing was written. | Follow **Exit `4`** below. |
   | `5` | The store is locked by a concurrent writer. | **Report the message (it names the exact `unlock` recovery command) and stop.** Never retry in a loop. Never run `unlock` yourself. That is a human decision. |
   | `6` | Reviewer-role refusal, or an unresolved fleet identity inside tmux. This is expected, correct behavior in a `*-reviewer` pane or an unnamed fleet pane. | **Relay the single stderr line verbatim and stop.** Never retry. Never work around it (for example by unsetting `KNOWLEDGE_PANE_NAME` yourself). |

**Exit `4`.** Read the message and check whether `<STORE_PATH>/.journal` exists.

- **Conflict before the write.** The message says `index CAS mismatch`, `target CAS mismatch` or `candidate hash mismatch`, and no `.journal` exists. This item wrote nothing. **Do not retry with a new hash.** Hash and read the current files again. Build the step-6 diff again for this item and every later one. Present them to the user for a fresh approval. An approved dismissal can still run when it does not depend on this batch's unapplied items and its reason still holds.
- **Any other message, a `.journal`, or an unclear result.** The item may already be installed. Stop, and run no dismissal. Compare the current index, target and candidate with the approved before hashes and staged hashes. Report the message and what is installed. When a `.journal` exists, offer `memory-write.sh recover --store <STORE_PATH>` and run it only when the user agrees. Its output says whether the write was `completed` or `undone`, and whether the candidate is `consumed`, `pending`, `changed` or `missing`. If `recover` also returns `4`, relay its message and stop. The message says what remains to be done, and the user decides whether to do it. Do not run the item again until the user has seen that state and approved the next step.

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
   (re-read and re-present it), a pending interrupted write (relay it and
   stop) and the case where both a pending and a dismissed copy of the same
   id exist — relay it and stop; never delete either copy yourself. A re-run for an already-dismissed candidate with the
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
