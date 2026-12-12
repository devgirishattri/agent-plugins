## 4. Gather inputs

Two sources, both in scope for this run:

1. **Session learnings** — anything the user's arguments supplied, plus anything from
   this conversation that reads as a durable learning, decision, or
   how-to-work feedback worth persisting. Use judgment: don't invent a
   learning that didn't happen, and don't propose a diff for ephemeral
   chatter that isn't durable knowledge. A learning that traces back to a
   closed TODO/ISSUES/ticket item is treated exactly like any other learning
   — see "Non-goals" below for the hard rule about never touching the
   tracker file itself.
2. **Inbox candidates** — run:
   ```
   bash "<PLUGIN_ROOT>/scripts/memory-remember.sh" --store <STORE_PATH> --list
   ```
   (always pass the resolved `--store` explicitly here, since you need the
   exact rows this store holds). Zero rows, exit `0`: no pending candidates —
   that's fine, not an error. Each row is
   `<id>\t<created>\t<age-days>\t<expired|active>\t<sensitivity>`. Both
   `active` and `expired` rows are in scope for consolidation — expiry only
   ever governs `purge` eligibility, never whether a candidate can still be
   promoted. Mention any `expired` rows you did *not* end up promoting in your
   final report so the user can decide separately whether to purge them (see
   `$knowledge:remember`'s purge workflow — that is a distinct, explicit,
   destructive action this skill never performs on its own).

   `--list` shows only pending candidates; candidates a user already
   dismissed live in `<STORE_PATH>/.inbox/.dismissed/` and are out of scope
   (audit them read-only with `--list --dismissed`).

   For each candidate you intend to consider, **Read**
   `<STORE_PATH>/.inbox/<id>.md` to see its full proposed frontmatter and body
   (the `--list` row alone is not enough to judge duplication).

You now have one flat worklist of **items**, each either a *session learning*
(no stored candidate backing it) or an *inbox candidate* (backed by
`<STORE_PATH>/.inbox/<id>.md`) — this distinction only matters at apply time
(step 8): candidates get `--candidate`/`--expect-candidate`, session learnings
do not.

If the worklist is empty, say so plainly and stop — there is nothing to
consolidate this run.

## 4.5. Forward-looking retention gate, per item

Before deduping or proposing a file, classify the item:

- **Reusable going forward** — keep it in scope for CREATE/UPDATE.
- **Only session residue** — do not promote it to durable memory. For an inbox
  candidate, propose the **DISMISS** disposition (step 7) so it stops being
  counted as pending; dismissal archives it, never deletes it.
- **Historical but still explanatory** — summarize it as rationale,
  migration/provenance, or "why this rule exists"; do not store raw chronology
  or obsolete step-by-step state.
- **Superseded or obsolete** — prefer an UPDATE to the current memory with
  `status: superseded|archived|stale`, `supersedes`, and/or `review_after`
  where appropriate. An inbox candidate that is obsolete and not promoted gets
  the **DISMISS** disposition. Do not delete here; `retire` and `purge` are
  separate explicit actions.

## 5. Dedup pass, per item

For each item, gather three converging signals before judging:

1. **The MEMORY.md index** you already read in step 3.
2. **`memory-search.sh`** — the deterministic candidate set:
   ```
   bash "<PLUGIN_ROOT>/scripts/memory-search.sh" --store <STORE_PATH> <query terms>
   ```
   Use a few keywords drawn from the item's name/description/topic. Rows are
   `<score>\t<slug>\t<type>\t<status>\t<description>`, ranked `score desc, slug
   asc`. Zero hits is a normal, valid result (exit `0`, empty stdout) — not an
   error.
3. **The `name:`/`description:` grep backstop** — a plain, read-only grep over
   the store's authoritative files (never `.inbox/`, which a bare `*.md` glob
   in the store root never reaches anyway):
   ```
   grep -n -i -E -- "name:.*<term>|description:.*<term>" "<STORE_PATH>"/*.md
   ```
   Run this as its own plain Bash step (not a plugin helper — no
   trusted-helper-grammar constraint applies to a bare `grep`). Use it to catch
   phrasing `memory-search.sh`'s tokenizer might rank low.

**Favor UPDATE over CREATE.** Treat these three signals as converging evidence,
then decide.

- If an existing file plausibly covers the same fact, decision, or how-to-work
  guidance, propose an **UPDATE** to that file. This applies even when the
  wording or scope differs, or the overlap is only partial. Extend its body, bump
  `updated:`, and adjust `tags`/`description` as needed.
- Propose **CREATE** only when no existing file is a plausible match.

This judgment call is the core value of this skill. No script can make it. A
`memory-search.sh` hit alone is never proof of duplication *or* proof of
non-duplication. **Read the candidate file's actual body** before you decide
either way. Never decide from the search row alone.

## 6. Build the full proposed diff set (before showing anything to the user)

For **every** item, before presenting anything, work out:

- **Target diff.** For CREATE: the full new file content (canonical v1
  frontmatter — `schema_version: 1`, `name`, `description`, `metadata.type`,
  `created`/`updated` as today's date, plus `tags`/`status`/etc. as
  applicable; body with `**Why:**`/`**How to apply:**` for `feedback`/
  `project` types). For UPDATE: the file's current content (its "before") and
  your proposed new content (its "after") — a plain-markdown before/after,
  never a fabricated summary.
- **Legacy upgrade, only when already updating that file.** If the UPDATE
  target is a legacy file (no `schema_version`), upgrade it to canonical v1
  **in the same diff** — never as a separate, otherwise-unmotivated edit.
  Derive `metadata.type` from its existing top-level `type:` if unambiguous;
  derive `created` from a date in the filename if one exists; otherwise stamp
  `created: unknown` **together with** `migrated: <today's ISO date>` (a
  canonical file can never carry `created: unknown` without a `migrated:`
  date — that combination is a lint ERROR). Fill `name`/`description` from the
  legacy values where present, or ask the user for a value where there is no
  deterministic source. Never upgrade a file you are not otherwise touching
  this run.
- **MEMORY.md index diff**, preserving the detected style from step 3:
  - *flat*: append the new row (or insert alphabetically if the existing rows
    are clearly alphabetically ordered; append at the end otherwise — never
    guess a fancier order).
  - *sectioned*: place the new row under the section matching the item's
    `metadata.type` or clear topical fit. If no section is an obvious fit,
    **stop and ask the user which section to use** — never invent a new
    section silently.
  - *multi-link*: when updating a row that carries cross-reference links after
    the first, only touch the first link/hook text; leave every subsequent
    `](...)` on that row untouched. A brand-new file always gets its **own**
    new row — never append it as a second link on an unrelated row.
  - Every authoritative file (old and new) must end up with **exactly one**
    first-link membership row across the whole file — never zero, never more
    than one.
- **`[[backlink]]` validation.** For every `[[slug]]` reference inside a
  proposed body (new or updated), check it against the existing authoritative
  stems plus every other slug in this same batch, using the shared resolution
  order (exact stem, then normalized fallback only when it resolves to exactly
  one real stem). An unresolved link is legal (forward-pointing links are
  allowed) but must be flagged to the user as a dangling link in the diff
  summary — never silently dropped, never silently "fixed" by guessing a
  target.
- **Sequencing rule for any proposed move/relocation/supersession.** If a diff
  would make an existing file obsolete (e.g. two items are being merged into
  one), propose the CREATE/UPDATE of the destination — including a
  `supersedes: <old-slug>` field where applicable — and stop there. **Never**
  stub, empty, or delete the old source file as part of this same run: that
  is a separate, separately-approved `retire` step (the `$knowledge:promote`
  surface, or a manual `memory-write.sh retire`, both out of this skill's
  scope) that must only run **after** the destination's `apply` has verified
  installed. Copy/write the destination before any source is ever touched —
  never a transient "original vanished" state.

## 7. Present for approval — apply nothing yet

Show the user the **complete** diff set built in step 6: every target file's
before/after (or full new content), the MEMORY.md index diff, every flagged
dangling link, every legacy upgrade you're folding in, and which items are
inbox candidates vs. session learnings. State plainly which items you judged
as UPDATE-over-CREATE and why.

Give **every inbox candidate exactly one disposition** in this same
presentation — no separate follow-up question:

- **CREATE/UPDATE** — promoted through the diff above (consumed on apply).
- **DISMISS** — reviewed and judged obsolete, duplicate, or session residue;
  it moves to `.inbox/.dismissed/` (content preserved, reversible with
  `restore`) and stops counting as pending.
- **LEAVE PENDING** — not decided this round; stays in the inbox.

For each proposed dismissal, show the candidate id, its reviewed content,
reason for dismissal, and raw SHA256. Approval binds those exact bytes.

**Apply nothing until the user has approved.** Approval covers the diffs and
the dispositions together. If the user declines some or all items, drop
exactly those from the batch — apply or dismiss only what was approved (or
nothing, if everything was declined) in step 8. A candidate that isn't
approved this round stays in the inbox untouched; mention it in the final
report as "not promoted this round," not as an error. Never dismiss a
candidate the user did not review and approve for dismissal.
