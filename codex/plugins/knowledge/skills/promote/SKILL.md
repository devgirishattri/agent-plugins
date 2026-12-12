---
name: promote
description: Promote stable context or memory into a durable destination, with separate approval before deleting the source. User-run only; nothing is written without explicit approval.
---

# Promote

`promote` moves a stable context fact to durable memory, or supersedes an existing memory.
It uses two separate approval gates. Approval of the destination never authorizes source deletion.
Verify that the destination write is installed before offering source deletion.
Delete the source only after its separate user approval.

For memory destinations, stage scratch content and use `memory-write.sh`.
Never write a memory store file directly.
For **docs** destinations, show a complete proposed patch. Never apply that patch
within this skill. See "Non-goals."

Resolve `PLUGIN_ROOT` from this selected skill's installed absolute source path: it is the directory two levels above this `SKILL.md`. Substitute that absolute path literally in every helper invocation below; never infer it from the project working directory or hardcode a marketplace cache version.

## Choose the current stage

- [Verify the source and stores](references/source.md) before proposing changes. Stop on
  an unauthorized role, missing provenance or unhealthy store.
- [Propose the destination](references/destination.md). Check source evidence and ticket citations.
  Obtain approval for the full destination diff. Use the prescribed writer for memory.
  A changed target or index requires a fresh diff and approval. Documentation stays proposal-only.
- Only after verifying the installed destination, [offer separate source retirement](references/retire.md).
  Keep the source unless the user explicitly approves the current deletion. Stop on a conflict.
  A failed source removal leaves the destination intact.

## 10. Final report

State: what was promoted (source → destination), whether it was memory or
docs, every ticket citation and its outcome, whether the destination write
succeeded and revalidated clean, and whether the source was deleted, left in
place, or the whole run stopped partway (and why — CAS mismatch, lock,
reviewer refusal, or user decline). Never report "promoted" if the source
deletion step was declined or not reached — say "destination written, source
retained" instead.

Remove the scratch directory before this final report. Do this for every end
state, including `stopped`. Keep it while an approval gate still waits for a
reply.
- Remove only the recorded literal path that this run created, in one separate
  Bash segment (`rm -rf "<scratch-dir>"`). Never use a glob, a parent
  directory, a store path, or a path that this run did not create.
- Scratch removal is not source deletion. It never touches the promotion source,
  and step 8's approval does not apply to it.
- Never remove a file or directory that the user named or supplied.
- If the harness or the role denies the removal, do not retry it and do not
  bypass the denial. If the removal fails for any reason, name the remaining
  path in the report.

## Non-goals (always, every run)

- **Never write a docs file.** Every docs destination is a proposed patch the
  user applies — no exceptions, no "just this once," no invoking
  `docs-write.sh` (that preflight belongs to the separate, explicitly
  user-invoked docs-authoring workflow, not to promotion).
- Never delete the source before the destination write is verified installed
  (memory) or the user has said they applied the patch (docs). The sequencing
  rule is: copy/write the destination BEFORE any source is moved or stubbed.
  Never create a transient "original vanished" state.
- Never treat step 6's destination approval as source-deletion approval —
  they are two separate gates, always.
- Never touch `TODO.md`/`ISSUES.md`/any tracker file — ticket citations are
  read-only substring checks, never edits.
- Never fetch, resolve, or otherwise reach an `ext:` ticket — always report it
  unverifiable.
- Never auto-delete an expired handoff. `expires` means "stale, eligible for
  approved cleanup". `doctor` and `context-list` surface it. Act on it only
  through this skill's own explicit flow, with its separate approval.
- Never call an external service, vector DB, or embeddings API.
- Never run `unlock` yourself, and never retry a `4`/`5`/`6` in a loop without
  the user.
