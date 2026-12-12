## 8. Approve source deletion — a SEPARATE gate

Do not reach this step until one of these is true:

- The memory destination's `apply` exited `0`, and the exit gate in step 7 was
  clean (or acceptably unchanged).
- The docs destination patch was shown, and the user has told you they applied
  it.

Then, and only then, ask **specifically about deleting the source** — a
distinct question from step 6's destination approval. Ask the user, presenting **"No, keep the source (Recommended)" FIRST as the default**, then
"Yes, delete the source." Any answer other than an explicit "Yes" cancels
deletion — report that the source was left in place (not an error; the
promotion's destination write already succeeded and stands).

## 9. Delete the source (only after step 8's explicit "Yes")

**Context source** (handoff or plain snapshot): follow `$knowledge:context-remove`'s
own preview-then-delete shape. It is the existing surface, with its own approval,
for this deletion. Do not reinvent it:
1. Preview exactly what will be deleted:
   ```
   bash "<PLUGIN_ROOT>/scripts/remove-context.sh" "<name>" --dry-run
   ```
   Relay the listed files and total count, including any orphaned-history notice.
   If the helper fails, relay its error and stop. The real run re-checks under
   its writer lock, so concurrent changes can alter the set after this preview;
   the final removal count is authoritative.
2. Run the removal with the capability flag:
   ```
   bash "<PLUGIN_ROOT>/scripts/remove-context.sh" "<name>" --confirmed
   ```
   Relay the helper's final file count. In enforce mode, strict-v1 reserves removal for orchestrators and currently rejects the required `--dry-run` preview. If policy refuses the preview, report the refusal and stop before deletion.

**Memory source** (supersession retire) — `memory-write.sh retire`:
1. Compute fresh CAS hashes, each its own step: `--expect-target` = the
   source file's current sha256 (re-read now, not step 3's copy);
   `--expect-index` = the CURRENT `MEMORY.md`'s sha256 (it changed after
   step 7's apply — re-read it now).
2. **Write with the file-editing tool** the staged post-removal MEMORY.md content (the index with the
   source's membership row removed) to a scratch file.
3. Invoke exactly one literal Bash segment:
   ```
   bash "<PLUGIN_ROOT>/scripts/memory-write.sh" retire \
     --store <STORE_PATH> --slug <source-slug> \
     --staged-index <scratch-index-file> \
     --expect-target <sha256> --expect-index <sha256> \
     --confirm <STORE_PATH>
   ```
   (`--confirm` must byte-equal the literal `--store` value you used.)
4. Handle the exit code as in the step 7 table. `0` is success. For `2` and `3`,
   stop and report. For `4` (CAS mismatch), re-read the state and get fresh
   approval before you retry. For `5`, report and stop. For `6`, relay the
   stderr line verbatim and stop.
5. On success, re-run the exit gate once more and report the retirement.
