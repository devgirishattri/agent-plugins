---
name: docs-review
description: "Check project documentation against its sources. Use an independent reviewer when requested or required."
---

# Documentation review

Keep the target read-only. For a factual question, check the disputed claims directly.
Choose the smallest decisive evidence and report any limits. For a document audit, cover
the requested scope and run the validators below.

## Independent review

When the caller, release policy or creation workflow requires independence, use a fresh subagent
with the configured read-only `doc_reviewer` role when available. The [role template](assets/doc-reviewer.toml)
is optional. Give only the scope, installed plugin root and checks. Tell the worker
`Review independently, do not delegate again and do not edit files.`
If already assigned as that reviewer, perform the checks directly.
If delegation is unavailable, label local checks non-independent. Leave the independence requirement open.
Never represent incomplete or budget-limited verification as a pass.

## Inputs

The target is a single doc path (e.g. `docs/AUTH_FLOW.md`) or a directory (e.g. `docs/`). If none is given, default to `docs/`.

## Audit checks

1. **Read the target docs.** Read every `.md` file in scope. Build a list of the
   concrete claims they make about the code: file paths, function/class/method
   names, table/collection names, API endpoints, env vars, CLI commands, and
   markdown cross-links to other docs.

2. **Verify each reference against the real codebase** using file search, grep,
   and reads:
   - **File paths** — confirm the file exists. Flag any that don't.
   - **Symbols** (functions, classes, tables, endpoints, env vars) — grep the
     codebase for a definition. Flag references with no match (possible rename or
     hallucination) and note the file:line where the real definition lives when
     found.
   - **Cross-links** — confirm linked `.md` files exist at the resolved path.
   - **Copied code / line numbers** — flag any embedded code block or `file:line`
     citation that no longer matches the source (these rot fast; reference-based
     notation is preferred).

3. **Run the plugin's validation scripts.** Use the absolute `PLUGIN_ROOT` of this installed skill. Resolve it from this selected skill's source path by going up two directories from `<plugin-root>/skills/docs-review/SKILL.md`; never derive it from the project working directory or a versioned cache path. For a file target, set `DOCS_DIR` to its parent; for a directory target, use that directory. With multiple files, run once per unique parent. Never silently substitute a hard-coded `docs/` directory.

   Replace `<PLUGIN_ROOT>` and `<DOCS_DIR>` with the resolved literal paths before each separate invocation. Strict-v1 requires the target directory to be inside the pane's working directory.

   ```bash
   bash "<PLUGIN_ROOT>/scripts/check-todos.sh" "<DOCS_DIR>"
   bash "<PLUGIN_ROOT>/scripts/validate-links.sh" "<DOCS_DIR>"
   bash "<PLUGIN_ROOT>/scripts/check-freshness.sh" "<DOCS_DIR>" 30
   ```

   Relay each script's findings. If the scripts aren't found, do the equivalent
   checks manually and say so.

4. **Check doc hygiene** briefly: every doc has a clear purpose/title, sections
   serve the reader, and reference-based notation is used instead of copied code
   where practical.

## Output

Return a concise, structured report:

- **Verdict:** ACCURATE / ISSUES FOUND / INCOMPLETE
- **Broken references:** bullet list of `doc → reference (why)`, with the correct
  location if found. Empty list if none.
- **Stale / risky:** copied code, line-number citations, or freshness-flagged docs.
- **Validation script output:** pass/fail per script with the relevant lines.
- **Suggested fixes:** specific, file-scoped edits the user (or a follow-up task)
  should make. Do not apply them as part of this review.

Be precise and cite `file:line` for every claim. Do not speculate — if a
reference cannot be verified, say "unverified" rather than guessing. Never
modify files during this review.
