---
description: Create or update project documentation and verify it against the source
argument-hint: "[topic or file to document]"
---

## Instructions

1. Resolve `PLUGIN_ROOT` from this command resource's absolute source path: its parent is `<plugin-root>/commands`, so go up one directory. Never derive it from the project working directory or embed a cache version.

2. Resolve the repository root in a separate read-only step with
   `git rev-parse --show-toplevel`. If this is not a Git repository, resolve
   the current working directory instead. Substitute that absolute path
   literally for `<REPO_ROOT>` below; do not run discovery inside the helper
   invocation.

3. **Reviewer-role preflight — MANDATORY, run FIRST, before any other step, and stop on non-zero.** Invoke as one literal Bash segment (no `export`/`env`/assignment prefix, command substitution, chaining, piping, or redirection):

   ```bash
   bash "<PLUGIN_ROOT>/scripts/docs-write.sh" --repo "<REPO_ROOT>"
   ```

   Exit `0` means proceed to step 4. Any non-zero exit — including `6` with stderr `reviewer role: docs writes refused`, or an unresolved fleet identity asking to set `KNOWLEDGE_PANE_NAME` — means **stop immediately**: do not read the skill, do not write or edit any file. Relay the script's stderr line to the user as the reason no docs were written.

4. Read `<PLUGIN_ROOT>/skills/docs-create/SKILL.md` in full. Step 3 is its
   required preflight. If `$ARGUMENTS` has no topic, ask the user what to document.
5. Follow the skill for the requested edits, validation and independent review.
   For this command, include the skill's freshness check with the marker and
   link checks after every write or edit. Run each check once per distinct
   parent directory. Report the validation results and review verdict.

## User Request

Topic/context: `$ARGUMENTS`
