## 0. Invocation discipline (read this first)

Every call into a plugin helper script below is **exactly one literal Bash
segment**: the literal word `bash`, then the plugin-relative script path
(`"<PLUGIN_ROOT>/scripts/<name>.sh"`), then flags. Add nothing else. No
`export`/`env`/inline-assignment prefix. No `&&`, `;`, `|`, `>`, `<`, backticks,
or `$(...)` inside that segment. Never combine two scripts on one line.
Never wrap a call as `bash -c "..."`. It is not a recognized helper invocation.

Compute each prerequisite in a separate step: resolved path, sha256 hash,
repository root, or current file content. Use read-only commands such as
`git rev-parse --show-toplevel`, `shasum -a 256 <file>`, or native file tools.
Substitute the returned literal value in the next helper call.
Never combine computation with the helper invocation.

Never construct a staged file with a Bash heredoc. Use the **file-editing tool** to
create every staged-target / staged-index file at a scratch location outside
the store. For example, create a directory once with a separate `mktemp -d`
call, under the OS temp directory. This keeps every helper invocation a single
literal segment. It also keeps the store itself untouched by anything but the
writer. Under strict-v1, use a permitted scratch directory inside this pane's
checkout instead. An arbitrary OS temp path can fail the harness's literal-file
containment check. Record the literal path of the directory. Put every staged
file of this run inside that directory. Step 9 removes it. If `distill`
composes this workflow, use Distill's scratch directory. Do not create another.

## 1. Resolve the store

If the user (or the user's arguments) gave an explicit `--store <path>`, that is your
`STORE_PATH` — skip to step 2.

Otherwise, derive a candidate path yourself, mirroring (not replacing) the
spec's canonical discovery algorithm, using only plain read-only commands, each
its own step:

1. `git rev-parse --show-toplevel` → `REPO_ROOT` (if this fails, you are not
   inside a git repository; stop and tell the user so — there is nothing to
   resolve).
2. Check `KNOWLEDGE_MEMORY_HOME` in the current environment (a plain
   `echo "${KNOWLEDGE_MEMORY_HOME:-}"`). If set and non-empty, that is your
   candidate `STORE_PATH`.
3. Otherwise check whether `<REPO_ROOT>/.agents/memory/MEMORY.md` exists (a
   plain `test -f` / file-search check). If it does, `STORE_PATH` =
   `<REPO_ROOT>/.agents/memory`.
4. Otherwise enumerate the immediate subdirectories of
   `<REPO_ROOT>/.agents/memory` (a plain `find <dir> -mindepth 1 -maxdepth 1
   -type d`) and check each for a `MEMORY.md`. If **exactly one** has one, that
   subdirectory is your candidate `STORE_PATH`. If zero or more than one do,
   you do not have a candidate — proceed to step 2 below anyway (omit
   `--store`) and let the real resolver's error message be authoritative.

This is a convenience derivation only, never the authority. The very next step
(baseline health) runs the real, single implementation of this algorithm
(`lib.sh`'s `km_resolve_store`, shared by every helper script) and its exit
code is what actually decides whether you have a usable store. If your
candidate and the real resolver ever disagree, the real resolver wins — stop
and ask, never guess further.

## 2. Baseline health gate

Run all three, each as its own single literal Bash segment, passing
`--store "<STORE_PATH>"` if you derived one in step 1 (omit it if you did not):

```
bash "<PLUGIN_ROOT>/scripts/memory-lint.sh" [--store <path>]
bash "<PLUGIN_ROOT>/scripts/memory-index.sh" [--store <path>]
bash "<PLUGIN_ROOT>/scripts/memory-backlinks.sh" [--store <path>] report
```

Gate results:

| Command and exit code | Meaning | Required action |
|---|---|---|
| Any of the three exits `3` | Store resolution failed (not found, or ambiguous; the message lists every candidate). | **Stop.** Relay the message verbatim. Ask the user for an explicit `--store <path>`, or point at `$knowledge:init` if no store exists at all. Do not guess. |
| `memory-lint.sh` exits `4` | At least one `ERROR`-level finding: a schema violation, unparseable frontmatter, or a slug collision. | **Stop the whole run.** Report every `ERROR` row. Do not propose any diffs against a store that already fails its own integrity checks. The user (or `$knowledge:lint` directly) must fix these first. |
| `memory-lint.sh` reports `ADVISORY` or `WARN` rows | Informational. | Carry them forward for the final report. |
| `memory-index.sh` exits `4` | Slug collision, or an ambiguous mixed index style that `memory-index.sh` cannot reconcile safely. | **Stop**, same as for `memory-lint.sh`. |
| `memory-index.sh` exits `0` with `DRIFT` lines | Informational. | Note the lines. |
| `memory-backlinks.sh report` exits `4` | Slug collision, or a filename stem outside the safe grammar. | **Stop**, same as above. |
| `memory-backlinks.sh report` exits `0` | It always exits `0` when it runs at all. Its stderr lines (`convention drift: [[x]] -> y` / `dangling: [[x]]`) are informational. | Keep the list of existing danglers. Then your own new diffs are not blamed for pre-existing ones later. |

If nothing stopped the run, the store is healthy enough to propose against.
Verify that you now have `STORE_PATH`.

## 3. Read MEMORY.md — index first

Before you look at anything else, **Read** `<STORE_PATH>/MEMORY.md` in full.
This human-curated overview of what already exists is your first and best dedup
signal. A name or topic that you recognize here, before you run a search, should
become an UPDATE, not a new file.

While you read, note the **detected index style**. You must preserve it when you
add rows later:

- **flat** — a plain list of membership rows: bullet, display name linked to
  the memory file basename, then hook text; no headings.
- **sectioned** — the same rows grouped under `#`/`##` headings (commonly by
  `metadata.type` or topic).
- **multi-link** — some rows carry more than one `](...)` link on the same
  line (the first is membership; any further links are cross-references) —
  this can coexist with either flat or sectioned.
- **degenerate** — free prose with no index rows at all, or index rows mixed
  with inline knowledge prose. `memory-lint.sh`/`memory-index.sh` already
  flagged this as ADVISORY in step 2; if so, propose a minimal index skeleton
  (or an extraction of the inline prose into its own file) as part of the same
  diff batch in step 6, using flat style unless the surrounding content
  clearly implies sections.
