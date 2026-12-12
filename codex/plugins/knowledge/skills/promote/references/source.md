## 0. Invocation discipline (read this first)

Every call into a plugin helper script below is **exactly one literal Bash
segment**: the literal word `bash`, then the plugin-relative script path
(`"<PLUGIN_ROOT>/scripts/<name>.sh"`), then flags. Add nothing else. No
`export`/`env`/inline-assignment prefix. No `&&`, `;`, `|`, `>`, `<`, backticks,
or `$(...)` inside that segment. Never combine two scripts on one line. Never
wrap a call as `bash -c "..."`.

Compute prerequisite paths, hashes, repository roots, and current content in separate steps.
Use read-only Bash commands or native file tools.
Substitute returned literal values in the next helper call.
Never combine computation with a helper invocation.

Never construct a staged file with a Bash heredoc. Use the **file-editing tool** to
create every staged-target / staged-index file at a scratch location outside
both stores. Create that directory once with a separate `mktemp -d` call, under
the OS temp directory. Under strict-v1, use a permitted scratch directory inside
this pane's checkout instead. An arbitrary OS temp path can fail the harness's
literal-file containment check. Record the literal path of the directory. Put
every staged file of this run inside that directory. Step 10 removes it.

`SESSION_CONTEXT_HOME` must already be present in this session's environment,
inherited when the agent process started. Never export or derive it here.
Every `$knowledge:context-*` command follows this rule.
If a step needs it and it is unset, stop. Request a relaunch with the correct environment.

**Docs destinations are never written by this skill, in any step, under any
circumstance.** Every docs "write" below means: compose the complete proposed
file content (or a unified diff against an existing file) and show it to the
user as text. Do not use the file-editing tool, do not invoke `docs-write.sh` (that
gate exists for the separate, explicitly user-invoked docs-authoring
workflow — this skill never authors docs), and do not ask the user for
permission to write it yourself — the user applies it, or asks you to in a
separate, later request outside this skill's scope.

## 1. Identify the source

Ask the user (or read the user's arguments) which of these this run promotes:

- **A context-store item** — a handoff (`kind: handoff` frontmatter) or a
  plain snapshot, named by its snapshot name. Handoffs are the common case:
  they are promoted and then deleted at the end of their arc. A plain
  snapshot with a durable fact worth keeping is equally valid input.
- **An existing memory file** — a supersession source: a stabilized new memory
  file replaces an existing one (destination gets `supersedes: <old-slug>`;
  source is retired after).

If the user didn't say which, ask before doing anything else — this decision
shapes every later step.

## 1.5. Forward-looking lifecycle gate

Before proposing a destination, decide whether the source still has durable
future value:

- Promote only stabilized knowledge: current decisions, reusable learnings,
  active constraints, migration rationale, or provenance that future sessions
  must preserve.
- If a context/handoff is only stale operational residue, do not create memory
  or docs from it. Tell the user that the next step is the separately approved
  `context-remove` flow.
- If a memory source is being superseded, carry forward only the still-relevant
  rule/rationale and mark the destination with `supersedes: <old-slug>` when
  applicable. Do not keep obsolete chronology unless it explains the current
  state.
- Deletion remains a separate gate. This classification is not approval to
  delete the source.

## 2. Resolve the relevant store(s)

**Context-store source**: run
```
bash "<PLUGIN_ROOT>/scripts/list-contexts.sh"
```
If it reports `SESSION_CONTEXT_HOME` is not set, stop and request a relaunch —
never derive another context store. If the named snapshot isn't listed, say so
and stop. Otherwise, **Read** `"$SESSION_CONTEXT_HOME/<name>.md"` directly (a
plain read — no helper needed for a single known file, same convention
`$knowledge:context-remove` uses).

**Memory-store destination (and, for a memory-source case, the source too)**:
resolve `STORE_PATH` exactly as `skills/consolidate/references/prepare.md` step 1 documents
(explicit `--store`, else derive candidate via `git rev-parse --show-toplevel`
→ `KNOWLEDGE_MEMORY_HOME` → `.agents/memory/MEMORY.md` → single nested
subdirectory — a convenience derivation only). Then run the same baseline
health gate as consolidate step 2, each its own single literal Bash segment:
```
bash "<PLUGIN_ROOT>/scripts/memory-lint.sh" [--store <path>]
bash "<PLUGIN_ROOT>/scripts/memory-index.sh" [--store <path>]
bash "<PLUGIN_ROOT>/scripts/memory-backlinks.sh" [--store <path>] report
```
Gate results:

| Result | Meaning | Required action |
|---|---|---|
| Any exit `3` | Store resolution failed. | Stop. Relay the message verbatim. Ask for an explicit `--store`. |
| `memory-lint.sh` or `memory-index.sh` exits `4` | ERROR-level finding or slug collision. | **Stop the whole run.** Never propose a write against a store that already fails its own integrity checks. |
| `ADVISORY`, `WARN`, or `DRIFT` rows | Informational. | Carry them into your final report. |

If the destination is docs, there is no store to resolve for the destination
leg — just the repo root (`git rev-parse --show-toplevel`), read-only, to know
where `docs/decisions/` lives.

## 3. Read the source in full

- **Context item**: you already Read it in step 2. Note whether it carries
  `kind: handoff` frontmatter. If it does, note `created`/`updated`/`expires`
  and any `tickets:` list. These feed step 5. An `expires` date in the past
  is informational only ("stale, eligible for cleanup"). It never blocks or
  forces this promotion. This skill never auto-deletes anything on expiry.
  For `handoff_version: 2`, also read `scope` and `items` under the
  [handoff evidence contract](../../knowledge/references/handoffs.md). Use the
  recorded repository scope, stable item IDs, statuses, and evidence to judge
  what is ready to promote and preserve relevant provenance in the proposal.
  Treat these as fallible claims, not verified facts or authoritative ticket
  status. Never execute or fetch a recorded evidence reference. These fields
  do not replace the destination-write gate or the source-deletion gate.
- **Memory-file source**: **Read** the existing file in full (its current
  frontmatter and body) — this is what the destination's `supersedes:` will
  point at, and you need its exact current bytes for the retire step's CAS
  later.
