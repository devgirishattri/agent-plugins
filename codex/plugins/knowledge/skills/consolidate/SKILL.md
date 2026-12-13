---
name: consolidate
description: Review captured learnings and memory inbox items, propose durable create/update diffs, and apply approved changes. User-run only; nothing is written without explicit approval.
---

# Consolidate

Use the [transfer reference](references/transfer.md) only for a named
snapshot or memory the user explicitly wants to preserve or supersede,
or for a separate request to retire that source after transfer. Keep the
source by default. For an ordinary inbox review, skip that reference.

`consolidate` turns inbox captures and session learnings into reviewed markdown diffs.
Apply them only through `memory-write.sh apply`, after the user approves every diff.
Propose an **UPDATE** whenever an existing file plausibly covers the learning.
This judgment is yours; no script makes it for you.
The writer handles locking, CAS, reviewer refusal, and candidate consumption.
This skill stages scratch content and drives the writer. Never write store files directly.

Resolve `PLUGIN_ROOT` from this selected skill's installed absolute source path: it is the directory two levels above this `SKILL.md`. Substitute that absolute path literally in every helper invocation below; never infer it from the project working directory or hardcode a marketplace cache version.

Before applying anything, show the complete diff set and obtain user approval (step 7).
Never propose fixes outside `.agents/memory/`.
Docs, TODO/ISSUES trackers, and context snapshots have separate workflows (see "Non-goals").

`distill` can compose this workflow for a user-directed session wrap-up.
The user approves the same complete target/index diffs and candidate dispositions
within Distill's batch. That approval is sufficient.
No second invocation or duplicate approval is needed.
All baseline, role, CAS and exit gates still apply.
When selecting candidates for Distill, match writer-assigned `origin_session`
against the inherited runtime session ID. Missing/unknown or foreign origins
stay pending by default. Ordinary explicit consolidation retains its full-inbox
scope. Show evidence and origin when reviewing candidates; attribution is not
authorization and does not establish truth.

**Downgrade.** Before you install an older knowledge release, consolidate,
dismiss, or back up the pending inbox. Older releases cannot read new-format
candidates. Details: `../knowledge/references/compatibility.md`.

## Choose the current stage

- Before planning, [resolve the store and verify the baseline](references/prepare.md).
  Stop on a wrong role, missing store, unhealthy index or unreadable evidence.
- For a healthy store, [evaluate candidates and present the complete diff](references/proposals.md).
  Choose the evidence and deduplication checks relevant to each item. Keep uncertain candidates pending.
- Only for approved items, [apply and verify](references/apply.md). Compare current target and
  index hashes against the approved versions. Refresh the diff and approval after conflicts.
  Run the exit checks and report each unapplied item. Never infer consent to dismiss or restore.

## Boundaries

- Never touch `TODO.md`/`ISSUES.md`/any tracker file, in any store or
  location. A learning that came from a closed tracked item is promoted like
  any other learning through the normal capture/consolidate path — the tracker
  entry itself is never read, edited, or referenced as anything more than a
  citation inside the memory file's own body if the user wants that.
- Never write to `docs/`, `docs/decisions/`, `AGENTS.md`, or `CLAUDE.md` — that
  is the docs surface's job (`$knowledge:docs-create`), not this skill's.
- Never dismiss or restore a candidate without the user's explicit approval
  of that disposition, and never delete a dismissed candidate — dismissal is
  an archive, not a purge.
- Never retire, purge, or bootstrap as a side effect of consolidation.
  Use separate explicit requests for those actions.
- Never call an external service, vector DB, or embeddings API — every dedup
  signal above is local and lexical.
- Never mark this run "done" while any diff is still unapplied because of a
  `4`/`5`/`6` you haven't resolved with the user — say so explicitly instead.
