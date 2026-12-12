---
name: remember
description: "Queue an explicitly stated preference or a verified reusable fact in the memory inbox. Skip guesses and progress updates."
---

# Remember

The agent can select capture implicitly during work. Listing and cleanup follow
the user's request. Automatic selection never authorizes promotion, dismissal,
restoration, or purge. Run only the helper workflows below.

## Implicit capture

When a verified reusable lesson or explicit user preference emerges, stage a
candidate in the same turn. This includes a fact you verified while answering a
short question. Do not wait for a wrap-up, and do not ask the user to invoke
this skill. Use only verified, durable facts.
Skip task status,
speculation, secrets, transcript summaries, and facts already captured. Read
plausible existing matches before adding a duplicate; use `recall` if needed.
Respect an explicit user instruction not to remember something.
Stage at most a few candidates per pass.

Stage with the native file-editing tool outside the memory store. Under
strict-v1, use a permitted scratch file within this pane's checkout.
An arbitrary OS temporary path can fail the harness's literal-file containment check.
Use the candidate envelope below with `source: auto_capture` and a non-empty
top-level `evidence:` scalar (one line, at most 300 bytes): an observed file/function,
commit, tool result, or short user quote. Evidence is a provenance claim, not
independent verification. The writer checks its shape, not the truth of its claim.
Do not stage `origin_session` or `origin_pane`.
The writer supplies these from inherited runtime identity. Unknown identity stays
unknown. Never set environment variables to manufacture attribution.

Call only the capture wrapper, as one literal Bash segment:

```
bash "<PLUGIN_ROOT>/scripts/memory-auto-capture.sh" [--store <path>] --staged <staged-file> [--staged <staged-file> ...]
```

Use one `--staged` argument per candidate. Never use `--batch-dir` from this skill.
After the wrapper returns, remove each staged file. Follow step 3 of "Capturing a candidate" below.

The wrapper screens known secret patterns and duplicates. It caps candidate bytes
(`KNOWLEDGE_AUTO_CAPTURE_MAX_BYTES`, default 4096) and per-pass count
(`KNOWLEDGE_AUTO_CAPTURE_LIMIT`, default 3). The writer enforces pending inbox
capacity (`KNOWLEDGE_AUTO_CAPTURE_MAX_PENDING`, default 20) and pending candidates
per originating session (`KNOWLEDGE_AUTO_CAPTURE_SESSION_LIMIT`, default 5).
These are pending limits, not a lifetime budget. Consolidation frees capacity.
Capture tunables accept one to six decimal digits (0–999999).
Leading zeros are decimal. Other values fall back to their defaults.
The unknown-session bucket shares its limit. Never switch source/session to bypass rejection.
Never fall back to manual capture to bypass rejection.
The wrapper accepts capture arguments only. It cannot purge or promote.
Report an accepted candidate briefly. On rejection, report the reason without retry loops.
A zero-exit skip is not a
successful capture. Selection is best effort, not a guaranteed background hook.

## Instructions

Resolve `PLUGIN_ROOT` from this selected skill's installed absolute source path: it is the directory two levels above this `SKILL.md`. Substitute that absolute path literally in every helper invocation below; never infer it from the project working directory or hardcode a marketplace cache version.

`remember` captures a CANDIDATE learning into the memory store's inbox (`<store>/.inbox/`) for later `$knowledge:consolidate` review. It never writes MEMORY.md or a memory file directly. A captured candidate is never indexed, recalled, or graphed until consolidation promotes it.

Determine which mode `the user's arguments` calls for:

- For `--list` or `--expired-only`, use [listing candidates](references/inbox-maintenance.md#listing-candidates). For `--dismissed` or an explicit request to restore a candidate, use [dismissed candidates](references/inbox-maintenance.md#dismissed-candidates).
- For an explicit request to purge pending candidates, read the [purge procedure](references/inbox-maintenance.md#purging-candidates). Show the exact plan and obtain separate approval before applying it. An implicit capture never authorizes cleanup.
- Anything else: **capture** the content described in `the user's arguments` (minus any `--store <path>` prefix) as a new candidate. See "Capturing a candidate" below.

Pass `--store <path>` to every Bash call below only if the user supplied one in `the user's arguments`; otherwise omit it and let the script resolve the store itself (explicit target > `KNOWLEDGE_MEMORY_HOME` > canonical discovery under `.agents/memory/`, the same resolver used by `$knowledge:lint`).

### Capturing a candidate

1. Compose the staged candidate file yourself. Do not ask the user to hand-write YAML.
   Use a strict envelope: YAML frontmatter with source, sensitivity, proposed, and optional evidence, then a markdown body.
   Use the file-editing tool to create it at a scratch path. Never construct it via a Bash heredoc.
   The grammar is closed. The script accepts only this shape and exits `2` on any violation:
   ```
   ---
   source: <this session/context id — any short non-empty label, e.g. the session name>
   sensitivity: normal
   evidence: <optional for manual capture; required when source is auto_capture>
   proposed:
     schema_version: "1"
     name: <display name>
     description: <one line>
     metadata:
       type: <user|feedback|project|reference>
     tags:
       - <kebab-case-tag>
   ---
   **Why:** <for feedback/project types>

   **How to apply:** <for feedback/project types>
   ```
   - `source` is required and non-empty. It records provenance for the candidate envelope.
     The optional `proposed.source` belongs to the proposed memory. Do not conflate them.
   - `sensitivity` is `normal` or `sensitive` — use `sensitive` for anything containing credentials, tokens, or other data the user would not want surfaced casually in recall output.
   - Under `proposed:`, only the v1 memory schema's own fields are accepted as scalars (`schema_version`, `name`, `description`, `created`, `updated`, `last_verified`, `review_after`, `status`, `confidence`, `source`, `supersedes`, `migrated`), the list field `tags`, and the one-level mapping `metadata:` (with its own scalar `type`). Omit any field you are not proposing a value for — in particular, do not include `created`/`updated` unless you have a real reason to backdate them; consolidation stamps these at promotion time.
   - Never include `capture_id`, `created`, `origin_session`, or `origin_pane` at the top level.
     The writer assigns these fields. The script rejects them in staged input.
   - Optional `evidence` is a non-empty single-line scalar, at most 300 bytes.
     It is required for `source: auto_capture`.
   - The body (after the closing `---`) becomes the candidate's proposed memory body; include `**Why:**` / `**How to apply:**` when `metadata.type` is `feedback` or `project`.

2. Run exactly one literal Bash segment (no `export`/`env`/assignment prefix, no chaining/piping/redirection):
   ```
   bash "<PLUGIN_ROOT>/scripts/memory-remember.sh" [--store <path>] --staged <staged-file>
   ```
   Never invoke `memory-write.sh capture` directly — always go through `memory-remember.sh`, which derives the idempotency key the writer requires.

   Exit codes:

   | Code | Meaning | Required action |
   |---|---|---|
   | `0` with `capture_id: <id>` and `created: <timestamp>` | Captured. | Report the id to the user. `--list` and purge reference it later. |
   | `0` with `capture_id: <id>` and `status: no-op (existing candidate unchanged)` | An identical candidate already exists (same source/sensitivity/proposed content). This is expected on a retry, not an error. | Report the existing id. |
   | `2` | The staged file violated the closed envelope grammar, or duplicated a writer-assigned field. | Relay the stderr message, fix the staged file, and retry. |
   | `3` | The store could not be resolved. | Relay the message verbatim. It suggests `$knowledge:init` when no store exists yet. |
   | `4` | Store-integrity problem (for example `.inbox` pre-exists as something unsafe, or a colliding candidate with different content already exists under the same id). | Relay the message verbatim and stop. Do not fix the store yourself. |
   | `5` | The store is locked by a concurrent writer. | Relay the message (it names the exact `unlock` recovery command) and stop. Do not retry in a loop. |
   | `6` | Reviewer-role refusal, or an unresolved fleet identity inside tmux. | Relay the single stderr line verbatim and stop. This is expected behavior in a `*-reviewer` pane, not a bug. |
   | `7` | Capture-policy refusal: an `auto_capture` candidate without `evidence:`, or the pending-inbox or per-session pending cap is reached. | Relay the message and write nothing else. Do not change source/identity or use a less restricted path. Do not retry in a loop. `$knowledge:consolidate` frees capacity. |

3. Remove the staged file when the capture ends: after exit `0`, or when you stop without another attempt. Keep it while you fix it for a retry after exit `2`.
   - Remove only the staged file that you created in this run. Use one separate Bash segment for its literal path (`rm -f "<staged-file>"`). Never use a glob or a directory.
   - Never remove a file that the user named or supplied. Never remove anything inside the store. The captured candidate in `.inbox/` is the record, and it stays.
   - If `distill` composes this workflow, leave the file. Distill removes its own scratch directory.
   - If the harness or the role denies the removal, do not retry it and do not bypass the denial. If the removal fails for any reason, name the remaining path in the report.
