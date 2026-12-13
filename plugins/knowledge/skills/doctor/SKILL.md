---
name: doctor
description: "Diagnose project knowledge stores or check the local file and commit evidence in one saved handoff. Read only."
when_to_use: "Check store health, diagnose recall or capture problems, or verify a named handoff against a specified checkout."
argument-hint: "[--store <path>] | --verify <name> --repository-id <id> [--repo <path>] [--json]"
allowed-tools: Bash(bash:*)
---

# Doctor

## Verify a handoff

Use this mode only when the user asks to verify a named v2 handoff.
Require the caller's repository ID. Ask if missing. Never infer it from the
handoff or the directory. Both names use canonical `snake_case`.
Use the inherited `SESSION_CONTEXT_HOME`. If absent, stop and request a
relaunch. In strict Workspace mode use the pane's Git root and authorized
store. A different checkout requires a different pane.

Run one literal Bash segment without environment assignments, chaining,
pipes or redirection. Omit optional flags unless requested.

```bash
bash "${CLAUDE_PLUGIN_ROOT}/scripts/doctor.sh" --verify "<name>" --repository-id "<id>" [--repo "<path>"] [--json]
```

This mode excludes `--store` and the general health scan. Report the repository,
scope and verified, missing, mismatched or unverified items. Exit 0 means
all local checks passed, 1 indicates outstanding evidence, and 2 means
input, binding or store failure. Stop on error. A local file or commit
cannot establish task completion. Never execute recorded commands or fetch
evidence. See the [handoff checks](../knowledge/references/handoffs.md#verifying-recorded-evidence).

## Check store health

`doctor.sh` is STRICTLY read-only. It never writes to docs, the memory store, MEMORY.md, any memory file, the capture inbox, the context store, or `AGENTS.md`. Every check reads, stats, or invokes another read-only helper. It never invokes `memory-write.sh`, not even its `unlock` subcommand, because `unlock` removes a dead lock.

Run exactly **one** literal Bash segment (no `export`/`env`/assignment prefix, no chaining/piping/redirection):

```
bash "${CLAUDE_PLUGIN_ROOT}/scripts/doctor.sh" [--store <path>]
```

Pass `--store <path>` only if the user supplied one in `$ARGUMENTS`.

What `--store <path>` governs (same precedence as every other memory command: explicit target > `KNOWLEDGE_MEMORY_HOME` > canonical discovery under `.agents/memory/`):

- It governs ONLY the memory-module section and the lock-diagnostics section.
- It also governs the explicit memory-link checks inside the context-handoff findings. There it only changes which store a `memory:<slug>` reference resolves against.

What `--store <path>` does not govern:

- The docs and AGENTS.md sections always target the repository root. They never take `--store`.
- The capability-matrix section reads only repository-rooted and HOME-rooted provider files. Several of its findings compare against the already-resolved store.
- The context section reads the handoff files from `SESSION_CONTEXT_HOME` regardless of `--store`. When that variable is unset, it reads the repository's own `.tmp/contexts`.

Exit codes:

| Code | Meaning | Required action |
|---|---|---|
| `0` | Clean: no `WARN` or `ERROR` finding. `INFO` findings can still be present. | Report the store as clean. Relay worthwhile `INFO` findings, such as the review queue or capability-matrix rows. |
| `1` | At least one `WARN` or `ERROR` finding is present. Doctor is a reporter, not a mutating helper. This code means "there is something to look at", not "the command failed". | Report the findings by section. |
| `2` | Usage error. | Relay the usage message. |
| `3` | Hard failure: the current directory is not inside a git repository, so no section had anywhere to look. | Tell the user to run it from inside a repository. |

## Output

Each finding is one tab-separated line: `<LEVEL>\t<section>\t<message>`.

| `LEVEL` | Meaning |
|---|---|
| `INFO` | Informational: review-queue entries, capability-matrix rows, confirmations. |
| `WARN` | An actionable defect: stale snapshot, dangling/convention-drift link, index drift, misconfiguration, orphaned lock/claim/journal/staged file, stale doc, provider capability mismatch. |
| `ERROR` | A store-integrity violation: slug collision, unsafe permissions, a store that isn't gitignored, unparseable frontmatter. |

`section` is a short identifier. Examples:
- docs: `docs-taxonomy`, `docs-todos`, `docs-links`, `docs-freshness`
- memory: `memory-resolve`, `memory-lint`, `memory-index`, `memory-backlinks`, `memory-inbox`, `memory-review-queue`, `memory-hardening`, `memory-lock`
- context: `context`, `context-handoff`
- recall bridge: `agents-md`
- capability: `capability-matrix`, `capability-claude`, `capability-codex`, `capability-recall`

The `memory-backlinks` check ignores links inside fenced code blocks and single-backtick inline code spans.

Report the findings in this order:

1. Lead with the state: `clean`, or the count of `ERROR` and `WARN` findings. Use only the words `ERROR`, `WARN`, and `INFO` for severity.
2. Group the findings by section.
3. List any `ERROR` rows first, then `WARN` rows.
4. Summarize `INFO` rows briefly. Do not repeat every line verbatim.

When `agents-md` reports a missing, duplicated, or divergent recall snippet, it also prints the exact bytes to paste. These are a run of `INFO\tagents-md\tsnippet> <line>` rows. Relay those rows verbatim as a fenced block. The user pastes them into `AGENTS.md` themselves. This command never edits `AGENTS.md`, or anything else.

If the store is clean, say so plainly. Still mention any `INFO`-level review-queue or capability-matrix items that deserve the user's attention.

### Context-handoff findings

Version 1 handoffs remain supported. For version 2, doctor validates scope and items structurally with `handoff-data.py`. Malformed data produces a WARN. Valid work items are reported with evidence counts labelled `recorded, not verified`. The freshness and consistency assessment follows (`validate --assess`, one call per handoff, with the current UTC time and `SESSION_CONTEXT_STALE_DAYS`). A `SESSION_CONTEXT_STALE_DAYS` value outside 0-999999 produces one `WARN context` finding. Then both the file-age check and the evidence-age check fall back to 7 days.

`WARN` is for internal inconsistencies:

- Evidence `observed_at` is more than 300 seconds in the future.
- Evidence is observed more than 300 seconds after the handoff's `updated`.
- `created` is later than `updated`.
- `updated` is more than 300 seconds in the future.
- An expired handoff still has `pending`, `in_progress`, or `blocked` items.

`INFO` is for age and queue facts:

- An `in_progress` or `blocked` item whose newest evidence is N days old or more at the stale threshold. The age is measured on `observed_at`, not file mtime. It is reported separately from the mtime tier.
- A `done` item whose evidence is only `test` or `reference`. This is unverifiable by design, not a defect.
- A handoff whose items are all `done` or `cancelled`. Assess whether any work remains before acting.

These checks are pure functions of the file and the clock. Doctor does not match any item to a memory entry or tracker line by name. It does not treat any completion claim as true.

The one filesystem check is explicit. A `reference` evidence written as `memory:<slug>` names a memory entry. Doctor reads that entry's top-level `status` from the memory store it resolved for this run. Therefore `--store` redirects the memory-link checks. The context store is still `SESSION_CONTEXT_HOME`.

- `INFO`: the entry is active, or the entry has no explicit status. Also `INFO` when doctor resolved no store at all. In that case it reports one line per handoff and never uses a fallback store.
- `WARN`: the entry is missing, stale, superseded, or archived. Also `WARN` in these cases:
  - doctor cannot assess the frontmatter (symlink, unreadable, duplicate or unrecognised status)
  - the link is malformed
  - a resolved store fails its own safety validation

The health report does not verify evidence. Use `--verify` only for explicit, local handoff checks. Neither mode executes recorded commands or fetches external evidence.

Do not fix anything based on these findings yourself. This command is report-only. Point the user to the right path:

- `/knowledge:lint` inspects the memory store. Direct the user to `/knowledge:consolidate` for reviewed memory edits.
- Docs findings: the user fixes them by editing the doc directly.
- For lock, journal and staged-file findings, relay the diagnosis and any recovery guidance the check provides.

$ARGUMENTS
