---
name: docs-create
description: "Create or update a project document when explicitly selected."
---

# Creating Documentation

Distill can use this workflow once the user approves the exact document patches
in a combined batch. Include any tracker edits in that approval. No additional
skill invocation is needed. Keep the preflight, validation and independent review.

## Reviewer-role preflight (MANDATORY)

Run this check first. It covers all writes, including trackers.
Resolve `PLUGIN_ROOT` two directories above this installed `SKILL.md` using the
absolute source path Codex supplied. Never infer it from the working directory
or hardcode a cache version.

Resolve the repository root separately with `git rev-parse --show-toplevel`.
Outside Git, use the current directory. Substitute both absolute paths literally.
Run one literal Bash segment. Do not use an `export`, `env` or assignment
prefix, command substitution, chaining, piping or redirection.

```bash
bash "<PLUGIN_ROOT>/scripts/docs-write.sh" --repo "<REPO_ROOT>"
```

Proceed only on exit `0`. On any other exit, stop immediately and relay stderr.
Do not create, edit or delete any file. This includes exit `6` with
`reviewer role: docs writes refused` and unresolved identity errors that
ask for `KNOWLEDGE_PANE_NAME`.

## Write for the reader

Follow the project's documentation conventions. Check the relevant source
and existing docs before writing. Choose a structure that helps readers act.
For example, an API reference might group endpoints by resource, while a
migration guide might explain how to recognize a failed upgrade.
See [document types](references/DOCUMENT_TYPES.md) for more examples.

Describe current behavior. Keep history that explains a decision, constraint,
migration or source the reader still needs. Read an existing document in full
before editing. Change only affected sections, update its metadata date and
correct stale references. Link related docs and update them when affected.

Use stable paths and names such as `src/auth.ts`, `verifyToken()`,
`users.id`, `GET /users` or `AUTH_MODE` instead of line numbers. A table can
help readers find important definitions across files. Use a short
[code example](references/CODE_PATTERNS.md) to show how an interface works
or a [Mermaid diagram](references/DIAGRAMS_GUIDE.md) to clarify a relationship.
If separate documents would serve readers better, [suggest a split](references/SPLITTING_GUIDE.md)
and let the user decide.

Record planned work, incomplete features and bugs in `docs/TODO.md` or
`docs/ISSUES.md` using the [tracker format](references/TODO_TRACKING.md).
Create the files when needed. Keep these entries out of the document itself.

## Names and locations

Use descriptive `snake_case.md` names such as `auth_overview.md` unless the
project specifies another convention. Preserve standard names such as
`README.md`, `CONTRIBUTING.md`, `SECURITY.md`, `CHANGELOG.md`, `TODO.md` and
`ISSUES.md`. Keep dates out of filenames. A metadata header with the date,
status and related links can help readers find current material.

Use the project's docs directory, the relevant module or the repository root
as appropriate. Ask the user if the destination is unclear.

## Validate the changed documents

Set `DOCS_DIR` to the actual parent directory of each changed document.
Substitute the absolute `PLUGIN_ROOT` and `DOCS_DIR` paths literally.
After every creation or update, run the marker and link checks once per
distinct parent. They flag embedded TODO, FIXME and HACK markers and broken
Markdown references.

```bash
bash "<PLUGIN_ROOT>/scripts/check-todos.sh" "<DOCS_DIR>"
bash "<PLUGIN_ROOT>/scripts/validate-links.sh" "<DOCS_DIR>"
```

For periodic checks and requested documentation audits, also check freshness.
The script compares Git dates for docs and referenced code. Its arguments
are the directory and an optional age threshold in days, which defaults to 30.

```bash
bash "<PLUGIN_ROOT>/scripts/check-freshness.sh" "<DOCS_DIR>" 30
```

## Run an independent accuracy review

After validation passes, delegate the changed docs to a fresh read-only
subagent. Isolate it from the conversation when supported. Supply only
the target paths, the absolute `PLUGIN_ROOT` and the
[docs-review procedure](../docs-review/SKILL.md). Tell it not to delegate again or
edit any file. Withhold prior conclusions and the expected verdict.
Wait for the report and relay `ACCURATE`, `ISSUES FOUND` or `INCOMPLETE`.

Perform the same report-only review directly only if the runtime has no
delegation capability. Disclose that this review was not independent.

Allow at most one fix round. After a complete review finds issues, the writer
may make authorized corrections, rerun validation and request one fresh
independent review. Distill changes outside the approved patch need a new
reviewed batch. Stop after the recheck.

Report `complete` only after validation and a full independent review pass.
If validation fails, independence is unavailable, coverage is incomplete or
issues remain, report `blocked` with remaining issues, unchecked files and
the next action.
