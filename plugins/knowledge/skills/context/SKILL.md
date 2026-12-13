---
name: context
description: Explain how Claude snapshots, version history and shared handoff stores work. Consult this reference for questions about their lifecycle or prerequisites.
---

# Context snapshots: knowledge shared store

A snapshot is a markdown summary of a working session. It records what you worked on, the decisions you made, and where you left off. A future session or a peer session can resume from it without re-deriving the state.

## Store location

Snapshots live in `SESSION_CONTEXT_HOME`. This variable must already be present in each pane's environment, **inherited when the agent process started**.

- The launcher or parent shell sets it before the agent starts.
- Every pane that shares snapshots must start with the same absolute value.
- The `/knowledge:context-*` commands never export or derive it.
- Snapshot helpers **fail closed** when it is unset. They do not guess a location. To fix this, relaunch the pane or session with the correct environment.
- A human may export `SESSION_CONTEXT_HOME=<dir>` in the parent shell before running a script directly.
- Agent-facing instructions never combine environment setup with helper execution. Invoke each helper as exactly one literal Bash segment that uses the inherited value.

Each snapshot is the file `$SESSION_CONTEXT_HOME/<name>.md`. `<name>` must be canonical `snake_case` (`^[a-z0-9]+(_[a-z0-9]+)*$`). The store hardening scanner applies the same rule to existing snapshot files and to `.history/<name>.<timestamp>.md` archives. Legacy hyphenated or uppercase context filenames fail closed until someone migrates them explicitly.

When every pane launches with the same shared store, every Claude or Codex pane in the same project sees the same snapshots.

A SessionStart hook lists existing snapshots automatically. It uses the inherited store. It uses a git-root default only for its own detection banner. A resuming session therefore learns that it can run `/knowledge:context-load` instead of starting cold.

## When to use snapshots

Save a checkpoint when authorized and useful for resuming substantial work.
Load a known snapshot directly. List snapshots when the name is unclear.
Routine status updates can stay in the conversation.

Use `find` for local lookup. Saving a snapshot never authorizes sending
it or assigning work. Verify trusted repository identity independently
before checking a named handoff with `doctor --verify`.

## Generate runs in the working session

`/knowledge:context-generate` summarizes the current conversation. It must run in the session that did the work. A fresh subagent has none of that context and cannot produce the summary. Never delegate generation to a separate agent.

## Commands

| Command | Purpose |
|---|---|
| `/knowledge:context-generate [name] [--handoff] [--expires <UTC-ISO>]` | Summarize the current session and save it (overwrites a same-named snapshot; the previous version is archived). Omit the name to derive one from the session/directory name. `--handoff` writes a structured handoff whose scope, work items, statuses, and evidence follow the [handoff evidence contract](../knowledge/references/handoffs.md). |
| `/knowledge:context-list` | List snapshots for this project (name, line count, last modified, history version count). |
| `/knowledge:context-load <name>` | Load a snapshot's contents into the current session. Warns if the snapshot is 7 or more days old (override with `SESSION_CONTEXT_STALE_DAYS`). |
| `/knowledge:doctor --verify <name> --repository-id <id> [--repo <path>] [--json]` | Read-only verification of a v2 handoff's `file`/`commit` evidence and `scope.paths` against the bound repository (existence and type, commit presence and `HEAD` ancestry) using fixed read-only Git queries; `test`/`reference` evidence and symlinks stay unverified. `--repository-id` must match the saved `scope.repository`. Exit 1 when anything is missing, mismatched, or left unverified. See the [handoff evidence contract](../knowledge/references/handoffs.md). |
| `/knowledge:context-remove <name>` | Preview a snapshot and its history. Delete only after confirmation. |

Snapshot and handoff names are canonical knowledge item names: lowercase `snake_case` slugs that match `^[a-z0-9]+(_[a-z0-9]+)*$`. When you derive a default from a session or directory name, normalize it to that form. Do not put dates or datetimes in the name.

## History

For a requested comparison, `scripts/diff-context.sh <name>` compares the
newest archived version with the current snapshot. Use `--versions` to
list timestamps or pass a listed timestamp to select an older version.
Use the inherited store. Merely changing directories does not switch stores.

## Conventions

- **Snapshots are store-local, not global.** The launcher-selected `SESSION_CONTEXT_HOME` determines the snapshot set. Every pane that inherits the same absolute store sees the snapshot, regardless of cwd.
- Keep the snapshot focused on the next session. Transferring a fact into durable memory requires explicit consolidation. Deleting the source requires separate confirmation.
- Regenerating a snapshot archives the previous version under `$SESSION_CONTEXT_HOME/.history/<name>.<timestamp>.md`. The timestamp uses `YYYYMMDD-HHMMSS+HHMM` in `AGENT_PLUGINS_TIME_ZONE` (default `Asia/Kolkata`). Only the ten most recent archived versions remain.
- Check stale claims against current evidence before relying on them. Regenerate only from the working session.
- Staleness alone never authorizes removal. Under strict-v1, only the orchestrator can preview and remove a snapshot. Stop if preview fails. Confirm the target before deletion.

## Failure modes

| Message or symptom | Cause | Next action |
|---|---|---|
| "No snapshots found" | No snapshot exists for this project. | Run `/knowledge:context-generate`. |
