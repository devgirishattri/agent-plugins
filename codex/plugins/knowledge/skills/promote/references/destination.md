## 4. Propose the destination

Work out the complete destination content before showing anything to the
user — same discipline as `consolidate` step 6.

**Memory destination** (CREATE or UPDATE, exactly like `consolidate` steps 3–6):
- Read `<STORE_PATH>/MEMORY.md` first (index-first, same dedup discipline as
  consolidate) and use `memory-search.sh` / the `name:`/`description:` grep
  backstop to check whether an UPDATE to an existing file is the better fit
  than a CREATE — favor UPDATE over CREATE exactly as consolidate step 5
  documents.
- Canonical v1 frontmatter for a CREATE (`schema_version: 1`, `name`,
  `description`, `metadata.type`, `created`/`updated`, plus `tags`/`status` as
  applicable); for an UPDATE, a plain-markdown before/after of the real file.
- If this run's source is a memory-file supersession (step 1), the
  destination's frontmatter carries `supersedes: <old-slug>` — the old file's
  stem, exact.
- Build the MEMORY.md index diff preserving the detected style (flat /
  sectioned / multi-link), exactly as consolidate step 6 documents — ask the
  user rather than guess a section when ambiguous.
- Validate every `[[backlink]]` in the proposed body against existing stems
  plus this batch, flagging dangling links honestly (legal, but disclosed).
- Fold in ticket citations from step 5 into the proposed body (a short "Cited
  tracking items" note), never into MEMORY.md's index row.

**Docs destination** (decision record: `docs/decisions/<snake_case>.md`,
matching the naming doctor checks for, with decision dates in frontmatter
`decided: YYYY-MM-DD`; or another `docs/` reference file when that fits better):
compose the **complete** proposed file content (new file) or a **complete unified
diff** (existing file) as a fenced code block in your response. This is the
entire destination write. Docs have no `apply` step. Step 6 below shows this to
the user as the final artifact. For this leg, step 7 (write + revalidate) only
restates that nothing was written.

## 5. Ticket citations — carry through, surface honestly

If the context source carries `tickets:` (step 3), carry each citation into
the destination proposal (step 4) using the tracking-boundary grammar. For
each entry:

- `ext:<ID>` (`<ID>` matches `[A-Z][A-Z0-9]+-[0-9]+`): always report as
  **"external ticket `<ID>` — unverifiable, never fetched"**. Never attempt to
  reach it (zero network egress). A malformed `ext:` value (ID doesn't match
  the regex) is a citation error — report it, do not silently drop it.
- `local:<tracker-path>:<prefix>` (split on exactly the *second* colon —
  everything after it, verbatim, is the prefix): validate, as plain read-only
  Bash steps (no helper needed):
  1. `<tracker-path>` must not contain `..`, must not be absolute, and must
     normalize to inside the repo (`git rev-parse --show-toplevel` first,
     then check the resolved path is a descendant).
  2. `<tracker-path>`'s basename must be exactly `TODO.md` or `ISSUES.md`,
     located at the repo root or under `docs/` — any other path is a
     malformed citation, report as an error, do not check it further.
  3. The file must exist, be a regular non-symlink file (`test -f` and
     `[ ! -L ... ]`).
  4. `<prefix>` must be non-empty and single-line — an empty prefix is
     malformed (it would trivially match anything).
  5. Verify: `grep -F -q -- "<prefix>" "<tracker-path>"` (literal substring
     presence, not a regex). Report **verified** on a hit, **stale pointer**
     (WARN, not blocking) on a miss or absent file, **malformed** (error) if
     any of 1–4 failed.

Report every citation's outcome in your final proposal, even the unverifiable
and stale ones — never omit a citation because it didn't check out.

## 6. Present for approval — write nothing yet

Show the user the complete proposal from step 4: the destination's full
before/after (memory) or full content/diff (docs), the MEMORY.md index diff
(memory only), every ticket citation from step 5 with its verification
outcome, and which source this promotes. **This is destination-write approval
only — it is not source-deletion approval; do not conflate the two, and do
not mention deleting the source as though it were already decided.**

If the user declines, stop here — nothing was written, nothing was deleted.

## 7. Write the destination + revalidate

**Memory destination**: apply through the writer, one item (there is only
ever one destination per promote run):
1. **Re-read with the file-reading tool** `<STORE_PATH>/MEMORY.md` right now (fresh, not the step-4 copy).
2. **Write with the file-editing tool** the final target content and the final MEMORY.md content to two
   scratch files (the "staged target" / "staged index").
3. Compute CAS hashes, each its own plain step: `--expect-index` = current
   `MEMORY.md`'s sha256; `--expect-target` = `absent` for a CREATE, else the
   current target file's sha256.
4. Invoke exactly one literal Bash segment:
   ```
   bash "<PLUGIN_ROOT>/scripts/memory-write.sh" apply \
     --store <STORE_PATH> --target <basename>.md \
     --staged-target <scratch-target-file> --staged-index <scratch-index-file> \
     --expect-target <sha256|absent> --expect-index <sha256>
   ```
   (No `--candidate`/`--expect-candidate` here — promote's memory destination
   is never an inbox candidate; that path belongs to `consolidate`.)
5. Handle the exit code exactly as consolidate step 8 documents:

   | Code | Meaning | Required action |
   |---|---|---|
   | `0` | Success. | Continue. |
   | `2`, `3` | A bug in this run. | Stop and report. |
   | `4` | CAS mismatch. | Re-read fresh state, rebuild the diff, and re-present it for a fresh approval. |
   | `5` | Store locked. | Report the message (it names the exact `unlock` command) and stop. Never retry. Never run `unlock` yourself. |
   | `6` | Reviewer refusal, or unresolved fleet identity. | Relay the single stderr line verbatim and stop. This is correct behavior in a `*-reviewer` pane. Never work around it. |

6. On success, **re-run the exit gate** (the same three baseline commands
   from step 2). Verify that no new `ERROR`, drift, or collision findings
   appear. "Revalidate destination + backlinks" is not optional.

**Docs destination**: nothing to write. State plainly: "This patch has not
been written — apply it yourself, then come back and tell me, so I can offer
source deletion." Do not proceed to step 8 until the user has told you they
applied it (or declined to).
