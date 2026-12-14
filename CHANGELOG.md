# Changelog

## 2026-12-14 — Cleanup preview digests on Claude and macOS verification fixes

- Scheduler 0.8.3 and Chat 0.19.4 add a preview digest to Claude task and
  message cleanup. A preview prints `Preview SHA256` and the commands apply
  with `--apply --preview-sha256 <digest>`. The digest covers the store, the
  filters and the content of every file that the apply removes. The helper
  refuses a changed selection before it removes a file. Task cleanup first
  takes the lock of every selected task, then selects and compares a second
  time. If it cannot take a lock, it removes nothing. A direct `--apply`
  without a digest still selects at apply time.
- Claude cleanup now reads `--older-than` as a decimal number. `010` means
  10 days. Earlier releases read it as octal 8 and stopped on `08` and `09`.
- Chat 0.19.4 stops Claude message cleanup with an error when `--older-than`,
  `--from` or `--to` has no value. Earlier releases did not return. It also
  stops when the messages directory is a symlink or otherwise unsafe.
  Earlier releases ignored that check and continued.
- Claude task cleanup stops before any removal when it cannot list the files
  that a task owns. Both Claude cleanup helpers refuse a store path that
  contains a line break.
- Scheduler 0.8.3 handles a denied stop signal during contract verification
  on both providers. macOS can deny the signal while the last process in a
  check's group exits. Verification continues only when the check process
  has been reaped and its group is gone. Otherwise it reports when the
  reservation expires and review stays blocked until the owner reconciles.
- Workspace 0.27.2 removes the minimum Claude Code version from the Claude
  manifest. Only a hook that 0.27.0 removed needed it. Older Claude Code
  versions are untested.
- The provider parity test now passes with the default macOS `TMPDIR`, which
  ends with a slash.

## 2026-12-14 — Documentation corrections after the Workspace 0.27.0 release

- Scheduler 0.8.2 fixes Claude cleanup, the task board and `task-status
  --board` on an empty task ledger. Under the bash 3.2 that macOS ships they
  stopped with `files[@]: unbound variable`. Codex was not affected.
- Workspace 0.27.1 corrects guidance that still named retired `strict-v1`
  rules. Only schema 6 with `peers` refuses an orchestrator's own session
  stop. The guides now list schema 6, give the full `--checkout` error and
  the `--browser` option, and link the permission and GitHub access
  references again.
- Knowledge 0.9.2 repairs pointers to the main Knowledge skill, removes the
  retired `promote` name and gives the Codex documentation reviewer the
  `INCOMPLETE` verdict.
- Scheduler 0.8.2 and Chat 0.19.3 remove the remaining strict-mode
  statements from the Codex guides. The Codex task and message cleanup
  commands now agree with their skills. They apply a deletion with the
  digest that the preview prints, so a changed selection is refused.
  Task cleanup keeps a surviving task's base prompt.
- Three Scheduler evaluation graders now use `flags: i` in place of an
  inline flag that the grader cannot compile. The root guides list the
  `codex-catalog` CI job and the current Workspace version.

## 2026-12-14 — Workspace 0.27.0 and companion updates

- Knowledge 0.9.1 limits documentation review to an independent pass, one
  authorized correction round and one fresh recheck. Partial coverage leaves
  review open. Claude’s reviewer now sees its 40-turn budget.
- Workspace 0.27.0 retires `strict-v1` for both providers. All projects use
  advisory roles. The provider handles read, write and command decisions.
  Remove obsolete `harness.profile`, `harness.mode` and `read_paths` entries.
  Keep role maps, reviewed Git settings and optional reminders. Restart all
  panes after upgrading. The two harness commands and tool gates are gone.
- Workspace skips redundant working directory grants and passes external
  Claude stores through per-launch settings to avoid repeated trust prompts.
  Versioned Claude roles and panes accept `agent.permission_mode: "auto"`.
  The verification guide explains which outcomes require independent evidence.
- Scheduler 0.8.1 keeps contract checks independent of Workspace. Restart
  panes carrying old enforcement state before verifying. Chat 0.19.2,
  Manager 2.0.1 and Knowledge 0.9.1 drop obsolete role and staging advice.
- The source checkout keeps offline scenario validation and deterministic
  tests. The custom paid runner, the 30-day usage trial and the alternate
  Codex catalog profile are retired. Native Claude comparisons remain optional.

## 2026-12-14 — Workspace 0.26.1

- Check shell commands that run while Claude loads a skill or slash command.
  An active strict-v1 harness applies the existing role policy. The default
  project layout keeps advisory roles. Codex behavior is unchanged.
- Allow the strict orchestrator to preview a Session Manager deletion.
  Block both deletion helpers during expansion. A separate action still
  requires explicit confirmation.
- Upgrade Claude Code to 2.1.332 or later before updating Workspace.
  Reload plugins and check both hooks for that release.

## 2026-12-13 — Workspace, Chronos, Walkthrough and Knowledge

### session-workspace 0.26.0

- Start with `{"project":"x"}`. The orchestrator and checkout `main` default
  to the project root. An explicit `repos` map replaces the default. Existing
  directory maps and versioned projects keep their behavior. Omit `mode`.
- Add optional `services`, `browser` and `browsers` to the project layout.
  Start only development by default, select a service pane or repository
  on demand, and preview MCP entries. Each browser session has a stable
  profile. Workers retain advisory roles.
- Configure optional `reviewed_git` targets by repository ID. The plan shows
  the checkout, release branches and approval windows. Roles remain advisory.
- **Policy change.** Retire audit mode. An enabled harness enforces by
  default. Existing audit files [migrate to enforcement on load](plugins/session-workspace/README.md#migrating-a-project).
  Restart old panes. Approval records, expiry checks and worker notices remain.

### chronos 0.2.0

- Format Claude timestamps in one clock read. Use the event registration
  and session ID to avoid parsing tool results when available. Preserve the
  fallback for older clients and keep Codex stateless on every prompt.
- Handle decimal intervals, clock rollback and invalid time zones without
  sharing anonymous session state or echoing the supplied zone.

### session-walkthrough 0.4.0

- Ask for an interactive tour of a running app. Code explanations, status
  questions and verification stay separate. One authorized agent drives the
  tour in a fresh tab and stops on a sign-in or system prompt.
- Keep navigation accessible on small screens. Preserve the reader’s scroll
  position when the page updates or the card moves. Closing or replacing a
  tour releases pending navigation and form listeners. Late callbacks can
  no longer change controls through expired step helpers.
- Reload recovery now stores IDs and a format version only. Ignore old
  records. To resume, supply the reviewed definition again with
  `{ resume: true }`. Start at the first step if no saved step matches.

### knowledge 0.9.0

- Retire the standalone `explain` and `catch-up` skills on both providers.
  Ask in chat for a code trace or a progress report. The optional briefing
  guide covers sources, uncertainty and reported versus verified results.
  Existing handoffs, written docs and `search --explain` remain available.

## 2026-12-13

Upgrade both providers together. The [usage guide](USAGE.md) covers all seven
plugins and the [Knowledge migration table](README.md#knowledge) lists the
replacement operations.

### session-workspace 0.25.0

- Define a compact project with `project`, `repos` and an optional
  `orchestrator` directory. Choose per-role providers with `runtimes` and
  model and effort with `defaults`. Existing versioned projects keep their
  configured controls.
- Start any number of compact workers. Override `--runtime`, `--model` and
  `--effort` per launch. New workers get random six-letter suffixes unless
  labeled. A conflicting retry leaves the original worker running.
- Compact roles are advisory. `stop --worker NAME` can interrupt a busy
  worker and leaves the scheduler record intact. Session stops still need
  confirmation. Check the effective stop scope before restarting.
- Benchmarking and behavioral evaluation moved into `verification-recipe`.
  Structured pane reads work in headless shells. A window resize no longer
  mixes two observations in the output watcher.

### knowledge 0.8.0

- Use `find` for project search, `doctor --verify` for handoff evidence
  and explicit `consolidate` for reviewed transfers. Compare named snapshot
  versions on request. Send notifications through Chat and tracked handoffs
  through Scheduler. Existing snapshots and memory remain in place.
- Request the Knowledge overview, `catch-up` or `explain` explicitly.
  Detailed procedures load on demand. Automatic recall skips the helper
  when disabled.

### session-scheduler 0.8.0

- Both providers support `task-new … --assign PANE --prompt TEXT` and private,
  sender-owned `--prompt-file PATH` assignments. A dispatch error retains the
  created ID for recovery. Workflow status shows totals and linked corrections.
- On an execution task with a reviewer, only the executor submits work and
  only that reviewer can approve. Reviewed Git workflows bind the verdict to
  the exact change and request. Upgrade all participants together.
- Use `task-status --board` and `task-status --doctor` in place of the former
  standalone skills. The scheduler overview moved to reference material.
  Explicitly select `task-contract` for pinned verification.

### Codex guidance and hooks

- Chronos 0.1.6 obtains local time and its UTC offset in one date call.
- Session Walkthrough 0.3.2 shortens tour instructions and clarifies routing.

### session-chat 0.19.1

- Kept `pane-health` in `session-chat` for explicit checks and delivery
  troubleshooting. Routine messages skip diagnostics on both providers.
- Removed the standalone `session-chat` guide and `broadcast` on both providers,
  including the group messaging helper. The ten remaining operations carry
  their own guidance. Use `send` for one named recipient.
- Named agents can send, reply and dispatch across roles and projects
  on the same tmux server. Strict workspaces still scope saved contexts, file
  access, task assignments, verdicts and lifecycle operations.
- Retired `incoming-mode` on both providers. Remove old receiver settings from
  launchers. Even a previous `off` setting no longer suppresses delivery.
  Upgrade both ends together and enable their hooks. If overriding the mailbox,
  configure the same private directory for each participant. Use distinct pane
  names because stored deliveries follow the name across changes of owner.
- The receiving hook checks generated filenames against delivery metadata.
  Codex message listing now accepts `--from` and `--to` as aliases. Cleanup
  flags and confirmation requirements are unchanged.

### session-manager 2.0.0

- Both providers now expose only `session-list` and `session-delete`. Remove
  references to `session-search` and `session-stats` from saved prompts.
  To identify a deletion target, pass the name or ID to `session-delete`
  and check the preview. Selection alone does not authorize deletion.
- Claude treats leading dashes in a session title as literal text. Selecting from
  the list or using `--all` skips the cross-project name lookup.
- The Codex plugin no longer offers `session-archive` or `session-unarchive`.
  Existing archives remain accessible through `session-list --archived-only`.
  Upgrading leaves stored conversations unchanged.

### Session management in versioned workspaces

- Strict mode limits direct session management to listing and the deletion
  workflow. Codex previews can resolve a single target or plan a project batch.
  Only the orchestrator can request deletion. A confirmed batch is limited to
  the current project.

## session-workspace 0.18.1 — 2026-11-22

- Strict-v1 requires a literal installed helper invocation, including when a
  command names the helper through an inline shell, a variable, or a group.
  Every role protects the project root, its ancestors, and the home directory
  from `rm`, `mv`, `rmdir`, and `find -delete`.
  A destructive `find` starting at a protected directory can be refused even
  when its name predicates narrow the matches.
- The orchestrator checks the destination of ordinary copies and redirects.
  Reading child files into an external output and looping over them with read
  commands are allowed. A mutating command that uses the loop variable is a
  child write, including after the loop. Child Git configuration and fetches
  also trigger the child-write floor. The policy applies these checks to shell
  code in a visible here-document, here-string, or literal pipe into a shell.
  Child paths supplied by other variable assignments or generated pipelines
  have limited coverage.
- The orchestrator refuses direct writes to its configured scheduler ledger
  and a ledger path in an operand feeder
  (`xargs` or `parallel`), inline interpreter code, or a heredoc feeding it.
  The check uses the workspace's configured store. It inspects the command
  submitted to the hook. A program saved to a separate file and then run,
  or a path computed inside a program, is outside this inspection.

## session-chat 0.17.24 — 2026-11-22

- Senders and receivers resolve their pane from the calling process's tmux
  ancestry. The outgoing envelope carries the resolved name and pane ID.
  A matching launcher-supplied `SESSION_CHAT_PANE_NAME` works as before.
  A mismatch refuses the operation before mailbox or reply-correlation writes.
  Read-only name lookup can use the supplied name when tmux is unreachable.
  Attribution trusts the tmux server. A process with administrative access to
  that server can rename or drive a pane, including in a non-peer workspace.

## session-scheduler 0.7.13 — 2026-11-22

- Ordinary and contracted review, done and block transitions require the
  calling pane's verified actor before the scheduler writes a record or a
  verdict artifact. An unavailable tmux socket or process table refuses the
  transition. Scheduler notifications require session-chat 0.17.24 or later.
  Both providers also verify that version before reading a `--note-file` draft.
  If the installed version becomes too old or unknown after commit, cleanup
  keeps the draft.
  Existing tasks and verdicts need no data migration.

### Verify the upgrade

Upgrade all three plugins together. Reload Claude plugins with `/reload-plugins`.
Restart affected Codex panes and accept plugin trust. Run
`/session-workspace:harness-status --probe --json` in each affected Claude pane
or `$session-workspace:harness-status --probe --json` in each affected Codex pane.
The probe evaluates synthetic commands without executing them.

From a shell with the pane's inherited environment, this assertion checks the
same report for the new rule, enforce mode, and a passing result for every case.

```sh
workspace harness-status --probe --json | jq -e '
  .active and .mode == "enforce" and .probe.ran
  and any(.probe.cases[]; .rule == "shell.project_root")
  and all(.probe.cases[]; .ok)'
```

For the full regression checks, use a terminal with tmux and process-table
access and a checkout of the matching marketplace revision. Run from its root.
The harness suite passes the reported command strings to `--decision-json`.
The actor and mismatch checks use disposable task stores and private tmux servers.
The standalone dispatch test runs the sender and receiver inside their own panes.

```sh
(
set -e
scratch=$(mktemp -d /tmp/strict.XXXXXX)
trap 'rm -rf "$scratch"' EXIT
mkdir "$scratch/home" "$scratch/tmp"
env -i PATH="$PATH" HOME="$scratch/home" TMPDIR="$scratch/tmp" TMUX_TMPDIR="$scratch/tmp" LANG="${LANG:-en_US.UTF-8}" bash -e <<'VERIFY'
for provider in plugins codex/plugins; do
  bash "$provider/session-workspace/scripts/test-harness-policy.sh"
  python3 -B "$provider/session-chat/scripts/test-dispatch-read.py"
  bash "$provider/session-chat/scripts/test-session-chat.sh"
  bash "$provider/session-scheduler/scripts/test-session-scheduler.sh"
done
bash scripts/test-provider-parity.sh
VERIFY
)
```

If rollback is necessary, finish pending tasks, restore the previous three
plugin versions together, and reload or restart the affected panes. Rollback
also restores the earlier policy and actor behavior.

## session-workspace 0.17.0 — 2026-11-19

- Schema 6 adds optional peer orchestrators. Declare one root orchestrator and
  the checkouts it can use. A user can start another instance by session ID,
  such as `workspace start development-2`. Each orchestrator starts and owns
  its executor and reviewer workers. A config without `peers` follows schema 5.
- Workers start in their own tmux windows. `workspace show NAME` and
  `workspace hide NAME` move a running worker. `workspace stop --worker NAME --confirmed`
  checks for unfinished work. A held name or checkout reports its owner and exits 3.
- `workspace plan --json` lists workers by name, role, checkout, and owner.
  `--running` adds liveness, and `workspace status --json` reports live
  visibility. The engine records peer instances under `XDG_STATE_HOME` and
  pins that location for each launched pane. `SESSION_WORKSPACE_HIDDEN_SIZE`
  sets the hidden window size (default `160x48`, minimum `40x10`).
- Strict-v1 checks peer ownership on routing, scheduler transitions and
  lifecycle operations. In schema 5, workers in an environment managed by the
  unbound root orchestrator now accept its `environment=root` task tag.
- Workspace operations and their child processes send tmux commands to one
  socket path. Bound clients use `-N` to prevent automatic server startup.
  Only `workspace start` can create a server with `new-session`. It can do so
  at most once and only if tmux reports no server at the selected socket when
  the command begins. The engine rejects a missing `TMUX_TMPDIR`. Idle watchers verify
  both the project and pane markers before claiming a pane.
- The workspace, Codex chat and Codex scheduler tests use private `-S`
  sockets and disposable home and XDG directories. They start tmux with an
  empty or fixture-specific config and check ownership before teardown.
- Upgrade both providers before using schema 6. See the
  [peer configuration and rollback procedure](codex/plugins/session-workspace/skills/session-workspace/references/environments.md#peer-orchestrators-schema-6).

## session-workspace 0.16.2 — 2026-11-19

- `workspace start SESSION --pane NAME` now waits for a worker's input line to
  stay on screen before reporting `[ready]`. A Codex worker can briefly show
  `›` before opening a hook-review or folder-trust menu. Each check that sees
  a menu or a missing input line restarts the wait for a stable prompt.
- `SESSION_WORKSPACE_AGENT_READY_SETTLE_MS` defaults to `1500` milliseconds.
  Set it to `0` to accept the first input line. The window counts toward
  `SESSION_WORKSPACE_AGENT_READY_TIMEOUT` and runs outside the project lock.
  A timeout reports whether the agent showed a choice, had no input line, or
  showed one too briefly.
- Both provider suites exercise prompt, menu and blank screens, pane closure,
  and timeout behavior. A tmux test starts a worker that replaces its prompt
  with a choice. Clearing the choice lets the same pane become ready.

## Plugin instruction updates — 2026-11-18

- Knowledge 0.5.14 clarifies how to review documents and run validators. Session Chat 0.17.23 documents pane discovery, draft ownership and delivery results.
- Session Manager 1.8.1 documents Codex archive filters. Session Scheduler 0.7.11 explains when a review can be retried and how to check its delivery.
- Session Walkthrough 0.3.1 explains what closing a live tour removes. Session Workspace 0.16.1 documents which commands each workspace role can run.

## session-manager 1.8.0 — 2026-11-16

- **Codex can archive and unarchive a session.** New `session-archive` and
  `session-unarchive` skills and commands, on Codex only, run the native
  `codex archive` and `codex unarchive`. Archiving is the reversible step
  before a delete: the session moves to `archived_sessions/` and leaves the
  active list until it is unarchived. Claude Code has no local session
  archive, so the Claude side is unchanged apart from the version.
- `prepare-archive.sh archive|unarchive [target]` resolves the target without
  changing anything, among active sessions for archive and archived ones for
  unarchive, so the native command is only asked to do something it can. It
  prints the same `STATUS` lines as `prepare-delete.sh`. `archive-session.sh`
  takes only a full UUID and refuses any other verb.
- `list-sessions.sh` accepts `--archived-only`, and `search-sessions.sh` takes
  an optional `--archived` or `--archived-only` after the query.
- Release checks: the provider parity check lists the two capabilities and
  their scripts as Codex-only, and fails if either goes missing on Codex or
  appears on Claude.
- Tests: `test-session-manager.sh` (Codex) covers state-scoped resolution, a
  refused name and verb, and the native invocations through the mock CLI.
  New `scripts/test-session-archive-live.py` runs a real archive, a refused
  second archive and an unarchive on Codex 0.169.0 without a daemon, and CI
  runs it next to the live deletion test.

## session-workspace 0.16.0 — 2026-11-16

- **Coordinators name their workers with a label.** An executor or reviewer
  pane in a schema-v5 environment's development session may now leave out
  `name`. The config loader names it `<project.id>-<environment>-executor`
  or `-reviewer`, plus `-<label>` once the environment has a label, so every
  script, the plan and the hook see the same concrete names. A name written
  in the config is never changed.
- **New verb `workspace label ENVIRONMENT [LABEL | --clear] [--json]`**
  (`workspace-label.sh`). Without a label it shows the label and the worker
  names. A label starts with a lowercase letter or digit and contains 1–24 characters
  from `a-z`, `0-9` and `-`. It is kept in the
  project state file `labels.json` so the names survive restarts. The engine
  sets it under the project lock, refuses while a worker whose name would change
  is running, and refuses a label whose names the config would not accept
  (they must stay unique). It refuses an environment whose workers are all
  named in the config.
- **Policy.** The reviewed helper and every free-shell route admit `label` for
  orchestrators: an environment coordinator only for its own environment
  (`routing.scope`), the root coordinator for any. Workers are refused it by
  any route (`coordination.write`). Coordinators still find their workers by
  environment and role, never by name, so a label grants nothing.
- Run records, session-chat queues, scheduler assignments and per-pane memory
  stay keyed by pane name: relabel between tasks.
- Tests: `test-environments.py` adds derived names in the plan, show/set/clear,
  four invalid labels, an environment with configured names, a label whose
  names collide with a configured pane (refused, stored label kept), a
  running worker (refused), the policy's helper and free-shell routes for an
  environment coordinator, the root and a worker, and a labeled worker's own
  identity.

## session-workspace 0.15.1 — 2026-11-16

- **The policy hook now runs for the newer tools.** On Claude Code the
  `PreToolUse` matcher adds `REPL`, `Workflow`, `EnterWorktree` and
  `SubagentHandback`. On Codex it becomes the anchored regex
  `^(Edit|Write|NotebookEdit|apply_patch|Bash|spawn_agent|mcp__.+)$`, which
  adds `spawn_agent` and every MCP tool. Before, these ran with no policy
  check.
- `REPL`, `Workflow` and `SubagentHandback` are allowed for every role
  (`tool.delegating`), because the Bash and edit calls they make reach the
  hook on their own.
- **Audit-only rules for worker panes.** In an executor or reviewer pane,
  `EnterWorktree` (`worker.enter_worktree`), Codex `spawn_agent`
  (`worker.spawn_agent`) and Codex MCP calls (`worker.mcp`) are reported and
  never blocked, in `audit` and `enforce` mode alike: the hook prints
  `AUDIT … (audit-only rule; not blocked)` and exits 0. A later release can
  deny them in enforce mode once the record shows it is safe. The
  orchestrator is allowed all three (`tool.worktree`, `tool.spawn_agent`,
  `tool.mcp`).
- Because the hook now runs for these tools, an integrity failure (identity,
  config or mode drift, no `python3`) refuses them too, as it already did
  Bash and edits.
- On Codex the audit line is a `systemMessage` the user sees, so a worker
  pane that drives the browser over MCP shows one line per call. The changed
  hook entry also has a new hash, so Codex asks to trust it again.
- Not covered: `UserPromptExpansion`, which is a prompt event, not a tool.
- Tests: `test-harness-policy.sh` covers each new tool for every role, the
  audit-only rules in both modes, the Claude stderr and Codex
  `systemMessage` rendering of an audit-only rule in enforce mode, and a
  silent delegating allow. `test-session-workspace.sh` checks both matchers,
  and on Codex that the regex sends `spawn_agent` and `mcp__*` to the policy
  and nothing outside the list.

## session-workspace 0.15.0 — 2026-11-16

- **Lanes can no longer change each other's branches.** Environments on
  linked worktrees of one repository share every ref, so until now an
  executor could move, delete or push another lane's branch, and a root
  orchestrator whose cwd is the main checkout could write lane branches
  there. Each such environment now declares `environments[].branch`, the
  one local branch its executor works on, and the new hook rule
  `git.lane_ref` (registered in both diagnostics registries) holds it there.
- **Config.** `branch` is required when an environment's checkout shares its
  git repository with another checkout (a linked worktree, or a main
  checkout that another environment is a worktree of), and must be unique
  and a safe literal branch name. An orchestration target in that
  environment must use it as `work_branch`. It is part of the pinned
  environment entry, so adding it restarts only that environment's panes.
  **Migration:** a config with environments on shared worktrees fails
  validation with `environments that share a git repository must each
  declare branch` until each declares the branch its worktree is on.
- **Lane executor.** It may create, reset or set the upstream of only its
  branch, deletes no branch, switches only to it or to a detached HEAD, and
  pushes only `REMOTE BRANCH`, `HEAD` or `HEAD:BRANCH`, with no force, `+`,
  delete, `--all`, `--mirror`, `--tags`, URL or bare push. Fetch and pull
  refspecs may write only remote-tracking refs or its branch. Commands that
  write the current branch (commit, merge, rebase, reset, pull, cherry-pick,
  revert, am, bisect) need its branch or a detached HEAD checked out. Tags,
  the shared stash, worktrees, notes, replace and reflog writes, config and
  remote writes, `symbolic-ref` writes, `gc`, `prune`, `filter-branch`,
  `rebase --update-refs`, `-c`, `--git-dir`, `--work-tree` and `GIT_*`
  variables are refused, and so is any subcommand outside the reviewed list
  (aliases included). A git argv behind `timeout`, `nice`, `find -exec` and
  similar runners is judged the same way. Restoring files and every read are
  unchanged.
- **Orchestrators** are refused Git commands that would write a declared lane
  branch (`branch -D|-f|-m`, `checkout`, `switch`, `update-ref`, a fetch or
  pull refspec, rebasing it). Reading and merging lane branches stay allowed.
- These rules read argv: Git run by a script or build tool, and a
  `rebase.updateRefs` config, are not seen. Keep release branches protected
  on the remote. Lanes do not deploy; merge them into the release branch in
  the main checkout.
- Tests: `test-environments.py` adds lane branch validation (missing,
  duplicate, unsafe names, target mismatch, plain checkouts need none), 45
  allowed and 68 refused executor commands, the HEAD check on another branch
  and on a detached HEAD, a second lane's executor, and the root
  orchestrator's allowed and refused commands in its own checkout.

## session-manager 1.7.12 — 2026-11-16

- **Deleting a Claude session now removes everything Claude Code keeps for
  it.** The delete missed five kinds of per-session data that current Claude
  Code writes: set-aside transcripts (`<session>.orphaned-*.jsonl` and
  `<session>.jsonl.superseded-*`, which hold the same content as the live
  transcript), `image-cache/<session>/`, `uploads/<session>/`,
  `dev-mods/<session>/`, and the session's temp directory
  (`claude-<uid>/<project>/<session>/` under `CLAUDE_CODE_TMPDIR`, `TMPDIR`
  or `/tmp`, holding the scratchpad, images and task output). It now removes
  those, the session's `tasks/<session>/` list and its temp-root
  `cache-break-state-<session>.json` too. The bulk delete inherits this.
- The same guards apply: a target reached through a symlinked directory is
  refused and reported, and a temp root that is itself a symlink or owned by
  another user is refused, since it sits in a shared location.
- Tests: four new cases in `test-session-manager.sh` cover the removals with
  another session's copies kept, and refusals for a symlinked temp project
  directory, a symlinked temp root and a symlinked set-aside parent. All four
  fail on 1.7.11.

## session-workspace 0.14.1 — 2026-11-16

- **An active harness turns off Claude Code `@file` mentions.** A mention
  inserts a file's contents while the prompt is built, without a tool call,
  so no PreToolUse hook sees it, and a dispatched message carrying `@<path>`
  could pull a file from outside the pane's checkout into its context
  (checked live on Claude Code 2.1.325: a mention got past a hook that denied
  `Read` of that file, and the variable closed it). With mentions off, Claude
  gets only the path and has to use its file tools, where Claude Code's
  permission checks and PreToolUse hooks apply. A pane launched while the
  harness is `audit` or `enforce` now gets
  `CLAUDE_CODE_DISABLE_FILE_MENTIONS=1`, set after `env.groups` so a
  configured value cannot turn mentions back on, and
  `workspace-plan` lists it in each pane's `env_names`. An inactive harness
  leaves mentions alone.
- **Codex panes turn the paste burst off.** Codex's paste burst turns an Enter
  that arrives inside fast input into a newline, so a session-chat message
  typed into a Codex pane could stay unsubmitted (8 of 8 early Enters were
  swallowed on Codex 0.169.0 with the burst on, 0 of 8 with it off). Every
  Codex pane now launches with `-c tui.disable_paste_burst=true`, unless
  `runtimes.<name>.args` already mentions `disable_paste_burst`.
- **Forked sessions get the session reminder.** The `SessionStart` hook now
  matches `fork` as well as `startup`, `resume`, `clear` and `compact`, in
  both trees.
- Tests: exact Codex argv expectations include the new flag; new cases cover
  the runtime.args escape hatch, Claude panes never getting the flag, the
  `@file` setting under an active and an inactive harness, an `env.groups`
  value that tries to turn mentions back on, and the plan's `env_names`.

## chronos 0.1.5 — 2026-11-16

- **The Claude mid-turn time refresh runs once per tool batch.** The Claude
  hook was registered on `PreToolUse` with matcher `*`, so it started a shell
  and `jq` before every tool call, including each call of a parallel batch,
  and only the throttle kept it quiet. It is now registered on
  `PostToolBatch`, which Claude Code runs once after a whole batch of tool
  calls resolves and before the next model request. The throttle
  (`CHRONOS_INTERVAL_MIN`, default 5 minutes) and the per-session state are
  unchanged, and a `PreToolUse` call from an older configuration is still
  throttled the same way. Checked live on Claude Code 2.1.325: the hook ran
  once for a one-tool turn and the model received its `additionalContext`.
- The Codex build is unchanged (per-prompt `UserPromptSubmit` only).
- Tests: `test-chronos.sh` (Claude) runs the throttle cases on
  `PostToolBatch`, checks the hook wiring, a 300 KB `PostToolBatch` payload,
  and legacy `PreToolUse` throttling.

## knowledge 0.5.13 — 2026-11-16

- **The consolidation nudge no longer continues the turn.** The Claude Stop
  hook printed the reminder as `hookSpecificOutput.additionalContext`, which
  Claude Code now treats as model input that continues the turn (checked live
  on Claude Code 2.1.325). The Codex copy printed `{"decision":"block"}`, which
  also continues the turn. Both now print `{"systemMessage": "..."}`, which
  Claude Code shows to the user and Codex 0.169.0 shows as a warning line, and
  the turn ends normally. The reminder is for the user, since only the user
  runs consolidate. `nudge-consolidate.sh` is now byte-identical in both
  trees and names both command forms.
- **Hook paths are quoted.** Every `${CLAUDE_PLUGIN_ROOT}` path in the Claude
  `hooks/hooks.json` is quoted, so a plugin root with a space in it still
  runs, and `claude plugin validate --strict` passes.
- Tests: both `test-auto.sh` suites and `scripts/test-memory-dismissal.py`
  require a `systemMessage`-only Stop output with no `additionalContext` or
  `decision`.

## session-scheduler 0.7.10 — 2026-11-16

- **An unsubmitted dispatch is durable, not a failure.** session-chat 0.17.21
  returns status 4 when a dispatch is staged in the recipient's input line but
  was not submitted; its durable copy stays queued and one Enter in that pane
  submits it. The scheduler accepted only 0 and 3, so `task-assign` rolled
  back the prompt the staged line pointed to and left the task unassigned, the
  assigner ack and verdict notification sent a second inline copy, and
  `task-review` recorded the reviewer dispatch as failed, which allowed a
  duplicating retry. Status 4 is now recorded as queued on every path
  (`task-assign`, the `task-review` reviewer dispatch, the assigner ack
  ladder, verdict notification, and the contract engine's assign and review
  dispatches): nothing is rolled back or resent, and a WARN names the pane to
  press Enter in. The outcome words in the ledger and in `diag/1` records are
  unchanged. `task-assign` also prints `dispatch: unsubmitted`.
- Docs: the scheduler skill, `task-assign` and `task-review` (both trees)
  describe the unsubmitted case.
- Tests: an `unsubmitted4` dispatch stub. The Claude suite checks assign,
  review, rerun, verdict, block ack and contract assign against it, with a
  hard-failure control; the Codex suite checks assign, review, the ack and a
  review rerun. Both new cases fail on 0.7.9.

## session-chat 0.17.22 — 2026-11-16

- **Queued messages reach Claude again.** The Claude `UserPromptSubmit` hook
  printed `{"decision":"approve","systemMessage":...}`. Claude Code shows a
  top-level `systemMessage` only to the user, and `block` is the only
  top-level decision it accepts, so a message queued for a busy Claude Code
  pane was announced on screen but never entered the model's context. Checked
  live on Claude Code 2.1.325: a `systemMessage` did not reach the model and
  `hookSpecificOutput.additionalContext` did. The hook now prints
  `{"hookSpecificOutput":{"hookEventName":"UserPromptSubmit","additionalContext":...}}`.
  The `Stop` hook output (`decision: block` with a reason) is unchanged, and
  so is the Codex copy.
- **Pane names come from `session_title` first.** Claude Code sends the
  session's custom title as `session_title` on `SessionStart` when one is set.
  `auto-name-pane.sh` now uses it before reading the transcript, which Claude
  Code treats as an internal format. The transcript scan stays as the
  fallback, with the same session binding as before, and the same sanitizing
  and "never overwrite an existing name" rules apply to both sources.
- **Hook paths are quoted.** Every `${CLAUDE_PLUGIN_ROOT}` path in
  `hooks/hooks.json` is quoted, so a plugin root with a space in it still
  runs, and `claude plugin validate --strict` passes.
- **Codex recipients: guidance for `tui.disable_paste_burst`.** The skill
  recommends starting Codex agent panes with `tui.disable_paste_burst = true`.
  On Codex 0.169.0 in tmux, an Enter sent right after the paste was swallowed
  8 times out of 8 by default and submitted 8 times out of 8 with the setting.
  The 0.17.21 submit check stays as the fallback. Leave the setting off in
  panes a person types into.
- Tests: `test-session-chat.sh` checks that the prompt hook prints only
  `hookSpecificOutput` with `additionalContext`; `test-auto-name-pane.sh` adds
  cases for `session_title` with no transcript, `session_title` over a
  transcript title, an existing name kept, and a non-string `session_title`
  falling back to the transcript.

## session-workspace 0.14.0 — 2026-11-16

Phase 1 of several orchestrators ("lanes") in one project: shared services.

- **`environments[].shared_sessions`.** An environment with an orchestrator
  may list unbound sessions of service shells (a database, cache, mail
  catcher, plain shell) that it shares with other environments. Validation
  (`workspace-v5.py`, `workspace.schema.json`): unique ids of configured
  sessions that no environment owns, holding only service shell panes (no
  harness role, shell runtime); several environments may list the same
  session; `shared_sessions requires an environment orchestrator`.
- **Start-only sharing.** That environment's orchestrator may run `start
  SESSION --pane NAME [--pane NAME]` on a listed session, through the
  reviewed helper, `workspace` on PATH, `workspace.sh` or the script by
  name; a running pane is kept. `stop`, `restart` and `reconcile` of a
  shared session are refused under the new rule `routing.shared_stop`
  (registered in both trees' `diagnostics/registry.json`), and a
  whole-session `start` under `routing.scope`, so no environment can take a
  service down under another. The root coordinator, the user and the pane's
  idle watcher stop shared services as before. Workers never get the shared
  set, and an environment that does not list the session still gets
  `routing.scope`. The shared list is part of the environment entry each
  pane pins, so changing it restarts only that environment's panes.
- **`started_by`.** A pane launched by a `start` or `reconcile` that runs in
  a harness pane records that pane's name in the pane option
  `@session_workspace_started_by` (a name outside the pane-name charset is
  dropped; a launch from outside a harness pane clears it). `workspace
  status` prints `started by: NAME` and its JSON has `started_by` (null when
  unknown or not running). It is informational; nothing authorizes on it.
- Tests: `test-environments.py` validates `shared_sessions` (owned, unknown,
  orchestrator, duplicate, non-list, agent pane, missing orchestrator, shared
  by two environments) and decides start, stop, restart and reconcile of a
  shared session for the listing orchestrator, another environment's
  orchestrator, a worker and the root, on the helper and free-shell routes.
  `test-session-workspace.sh` checks `started_by` in status text and JSON.

## session-workspace 0.13.2 — 2026-11-16

Groundwork for several orchestrators ("lanes") in one project, each on its
own git worktree with its own on-demand executor and reviewer.

- **The policy gates Claude Code's `Monitor` and `PowerShell` tools.** The
  Claude hook was registered for `Bash` only, so a `Monitor` command (which
  runs in the same shell as `Bash`) reached no policy on Claude Code before
  2.1.314, and a `PowerShell` command reached none on any version. The
  `PreToolUse` matcher now names both. A `Monitor` command is judged as a
  shell command by the same role floor; a `Monitor` call with no command
  fails closed (`bash.command`); a WebSocket watch (`ws`, no `command`) runs
  nothing and stays `tool.unclassified`. `PowerShell` is refused for every
  role in an active harness (`bash.parse`), since the floor cannot parse it.
  The Codex registration is unchanged.
- **A hook that cannot run blocks the call.** The Claude `PreToolUse`
  handler sets `"onFailure": "block"` (Claude Code 2.1.295 and later), so a
  hook that cannot start, times out or exits unexpectedly refuses the call
  instead of letting it through. `scripts/hook_contracts.py` accepts
  `onFailure` (`continue` or `block`) on command and http handlers only.
- **`start` releases the project lock before its readiness waits.** A
  `start --pane` held the lock through the browser and agent readiness waits
  (up to 120 s), so another orchestrator's `start` or `stop` timed out after
  30 s. The lock now covers the tmux changes only; a pane stopped during the
  wait is reported as not ready.
- **A running pane pins only its own scope.** `SESSION_WORKSPACE_SCOPE_JSON`
  held the whole `environments` list, so adding any environment failed every
  running harness pane closed (`identity.scope`) until it restarted. The plan
  now carries `scope_identity` for each scoped pane: its environment, the
  root orchestrator's name and its own environment entry (`own`), or for the
  unbound root orchestrator the environments it coordinates directly
  (`direct`). The launcher exports it, and the policy and `harness-status`
  accept it or the 0.13.1 full scope. Another environment can be added,
  changed or removed while panes run; a change to a pane's own entry still
  fails it closed. Route peers and owned sessions are read from the
  validated config on each call, so the root orchestrator reaches a new
  lane's orchestrator without a restart.
- **An environment orchestrator's shell gets the same session scope as its
  helper calls.** The scope check (only its own sessions, named explicitly;
  no `install` or `browser-config`) ran on the reviewed helper route only. In
  its free shell, `workspace stop OTHER-SESSION --confirmed` (the dispatcher
  on PATH), `workspace.sh ...`, a lifecycle script run by name, or
  `--environment OTHER` was checked for self-stop alone, so one environment's
  orchestrator could stop, restart or reconcile another environment's
  sessions, or the shared services. `orchestrator_lifecycle_routes` now
  applies `environment_lifecycle_scope` and `environment_selector_scope`, the
  same checks `validate_helper` uses (`routing.scope`). The root orchestrator
  is not narrowed.
- **Orchestrators cannot write the main checkout or git common dir of lanes
  on linked worktrees.** When an executor or reviewer cwd is a linked
  worktree (a `.git` file whose `gitdir` has a `commondir`), the policy adds
  the common dir, and for a non-bare repository the main checkout above it,
  to the child roots. An orchestrator can no longer edit `.git/hooks`,
  `.git/config` or refs that every lane runs, or the main checkout's files
  (`orchestrator.child_write`). A main checkout that holds the project root
  or the orchestrator's own cwd stays writable for it; its `.git` does not.
  Submodules (no `commondir`) are unchanged. A per-lane ref floor is not
  part of this release.
- Tests: `test-harness-policy.sh` decides `Monitor` (command, outside cwd,
  tmux routing, `ws`, empty, both) and `PowerShell` payloads;
  `test-session-workspace.sh` checks the Claude matcher and `onFailure`, and
  that a `stop` succeeds with a 1 s lock timeout while a `start --pane` waits
  3 s for its agent; `test-environments.py` adds a lane with and without an
  orchestrator beside running panes, decides free-shell lifecycle routes for
  an environment orchestrator and the root, changes a pane's own entry, keeps the
  0.13.1 pin working until the environments change, and builds real linked
  worktrees outside and inside the project root; `test-hook-contracts.py`
  covers `onFailure`.

## session-workspace 0.13.1 — 2026-11-12

- **Executors may write the `find -exec` placeholder as a bare `{}`.** The
  executor floor refused `find src -type f -exec shasum -a 256 {} +` with
  `path.dynamic`: `has_unquoted_glob` counted the word `{}` as a brace
  expansion, although bash, dash and zsh (also with `braceccl` or
  `ignorebraces`) pass it through unchanged. The same command with `'{}'`,
  `"{}"` or `\{\}` was allowed. `has_unquoted_glob(command, bare_pair=True)`
  now exempts an unquoted word that is exactly `{}` when all of these hold:
  - it is a whole word: unquoted whitespace before it, and unquoted
    whitespace, `;`, `&`, `|` or the end after it. `{}.bak`, `x{}`, `{}{}`,
    `src/{}`, `{a,b}`, `>{}` and `{}>file` stay refused, as do a lone `{`
    or `}`;
  - an earlier word of the same simple command is its program word: the
    first word that is not an assignment, with no redirection before it;
  - that program word is not a reserved word or zsh precommand keyword
    (`BARE_PAIR_BLOCKERS`: `then`, `else`, `do`, `if`, `while`, `time`,
    `!`, `nocorrect`, ...).

  The last two rules exist because zsh reads a `{}` that can start a command
  as an empty `{ }` group: `if false; then {} else python3 -c CODE; fi` runs
  `python3` in zsh, while the floor would see it as operands of `{}`. Those
  positions keep `path.dynamic`, so an executor that writes `time find ...
  {} +` still needs `'{}'`.

  With the exemption the argv is the one `'{}'` gives, so the per-segment
  path, containment, inline-code and xargs checks see the same `{}` token as
  before (the H1 premise). Both `has_unquoted_glob` call sites that serve the
  executor use it: the executor floor (also run by a confined orchestrator)
  and the read path in `validate_reviewer_read`, which `validate_bash` calls
  only for executors. Reviewer panes keep the exact word form, which refuses
  `{` outside single quotes, and the orchestrator `gh` path is unchanged.
  Without `bare_pair` the scanner returns what it returned before for every
  input.
- Tests (`test-harness-policy.sh`, 0.13.1 section): every command is decided
  with `--decision-json --as-role executor --as-cwd CHECKOUT`. A bare `{}`
  command and its `'{}'` spelling get the same decision and rule, for allowed
  forms and for forms another rule refuses (containment through `../`, a
  symlink, a later segment or a file named `{}`; inline code). Words that are
  not exactly `{}`, and `{}` in a command position, stay `path.dynamic`. Set
  `HARNESS_TEST_BASELINE_POLICY_0130` to the 0.13.0 `harness-policy.py` to
  assert that 0.13.0 refused each newly allowed form. `test-environments.py`
  covers the same split for a confined orchestrator.
- **Docs.** The plugin README (executor containment) and the session-workspace
  skill (quoted literal paths) describe the exemption and the positions it
  leaves refused.
- **Upgrading.** No config migration.

## session-workspace 0.13.0 — 2026-11-12

- **On-demand workers.** In an active strict-v1 harness (schema 2-5), an
  executor or reviewer pane can set `"launch": "on_demand"`. A full
  `workspace start` or `reconcile --apply` then leaves it down, reported as
  `[on-demand] ... start it with: workspace start SESSION --pane NAME`, and
  keeps it when it is already running. A session that holds only on-demand
  workers is not created by a full start. Validation refuses `launch` on any
  other role, without an active harness, and in a `split_tree` session.
  `plan` marks the pane `(on demand: ...)` and its `--json` pane carries
  `launch`; `status` adds a `launch: on demand` line with the start command
  while it is down; the Stop health check no longer counts a down worker as
  missing.
- **`start --pane` for a worker waits until it is ready.** `--pane` now
  selects on-demand workers as well as service panes. For a worker it returns
  once the agent draws its input line (Codex `›`, Claude Code `❯`), so a
  message sent right after it is not typed into a booting agent; a numbered
  choice on that line, such as a folder trust question, is not ready. After
  `SESSION_WORKSPACE_AGENT_READY_TIMEOUT` seconds (default 120) it reports
  `[not ready] ... the pane is left running` and exits non-zero. The check is
  `scripts/agent-pane.py ready`.
- **`stop --pane` leaves a busy worker running.** Before it closes a worker,
  `stop --pane` checks for a scheduler task assigned to it that is still
  `assigned`, a task it reviews that is in `review`, unread rows in its
  session-chat inbox queue (the plan's messages store and both providers'
  default inboxes), and a running turn on its screen (`esc to interrupt`).
  Any of them reports `[busy] ... left running: <reasons>` and exits 1; the
  summary gains `busy: N`. `--force` (with `--pane` only) stops it anyway.
  After a pane stops, the session's standard layout is applied again.
- **strict-v1: the orchestrator starts and stops its workers, never its own
  session.** The orchestrator may run `start --pane` and `stop --pane` for
  the on-demand workers it coordinates (environment-scoped orchestrators: the
  workers of their own environment), never with `--force`, and executors and
  reviewers stay refused. It may no longer stop or restart the session that
  holds its own pane, by any route: `stop`/`restart` of that session or
  `all`, `--all`, an environment stop or restart that covers it, or any
  session stop while `behavior.stop_scope` is `all` (rule
  `orchestrator.self_stop`, in the floor, `harness-status --probe` and the
  probe cases). Stops of other sessions and `--pane` stops stay allowed.
- **Safe project lock.** The project lock that `start`, `reconcile --apply`,
  `stop` and the idle watcher's stops share now uses the claim protocol of
  the other plugins' locks: ownership is an `O_EXCL` create of its `pid`
  file, not a successful `mkdir` (uutils `mkdir` can report success to the
  process that lost a create race), a stale lock is taken over in place under
  a `reclaim` marker only while it still names the dead pid, and a release
  renames the directory aside before removing it. The wait polls every 0.1 s.
  On-demand workers make an orchestrator take this lock far more often.
- **workspace-orchestrator skill.** The lifecycle reference gains an
  "On-demand workers" section: start a worker with `--pane` just before its
  first packet and wait for `[ready]`, write packets that stand alone, close
  it once its part is done, leave a `[busy]` worker running, never pass
  `--force`, and never stop the session holding the orchestrator's own pane.
- Tests: `scripts/test-session-workspace-locks.py` (new, run in the
  release-checks job) covers lock contention with system and uutils-style
  `mkdir`, a race-losing `mkdir`, in-place stale takeover, a reclaim that
  must not take a newer holder's lock, and release by the holder only.
  `test-session-workspace.sh` adds the `launch` fixtures and a lifecycle
  section with a stand-in agent (full start, ready wait, kept worker, each
  busy reason, `--force`, not-ready timeout, refusals, a workers-only
  session). `test-harness-policy.sh` adds the on-demand and self-stop cases.
- **Upgrading.** No config migration; every pane defaults to
  `"launch": "always"`. An orchestrator that stopped or restarted its own
  session (for example `workspace restart development` from the master pane)
  now gets `orchestrator.self_stop`; run that from a terminal outside the
  workspace, or stop the other sessions by name.

## session-workspace 0.12.13 — 2026-11-12

- **Schema-v5 Stop health warnings run.** `guard-health.sh` continued only for
  `schema_version` 3 or 4, so a v5 config with `harness.guards.workspace_health`
  launched its panes with the guard identity but never reached
  `guard-health.py`, and no dirty-root, missing-pane or branch-ahead warning
  appeared. The wrapper now accepts 3 to 5, like `guard-lifecycle.sh`.
  `guard-health.py` already handled v5 scope: an orchestrator whose cwd is the
  project root, or the unbound root orchestrator, reports; a coordinator
  confined to a control directory does not. New tests in both
  `test-session-workspace.sh` copies cover an unscoped v5 config and a
  shared-root v5 config with one root-scoped and one confined coordinator; both
  failed before the fix.
- **README.** The orchestration section and the harness known gaps now say that
  the reviewed-git-v1 Git floor is the workflow's contract and the hook does not
  refuse an executor's `git push --force`, `git reset --hard` or
  `git checkout -B`. The engine identity section lists
  `SESSION_WORKSPACE_READ_PATHS_JSON` and `SESSION_WORKSPACE_SCOPE_JSON`, the
  `--decision-json` key list includes `diagnostic`, and the adoption steps and
  configuration reference list schema 5. The `workspace-orchestrator` lifecycle
  reference says the same about the Git floor.

## session-workspace 0.12.12 — 2026-11-04

- **Reviewer `git remote` reads only as bare `git remote`.** `git remote -v`,
  `git remote --verbose`, `git remote get-url [--all|--push] NAME` and
  `git remote show -n NAME` print the remote URL, which can hold a
  credential, and a reviewer does not need it. 0.12.11 allowed all of them.
  `EXACT_GIT_REMOTE_FORMS` now holds only the empty word list, the `remote`
  entry in `EXACT_GIT` lists no flags, and the refusal (`reviewer.git`) says
  `git remote reads only as bare git remote`. Bare `git remote`, which prints
  only remote names, is still allowed, also with `git -P` and in a pipeline.
  Executor and orchestrator Git checks are unchanged.
- Tests (`test-harness-policy.sh`, 0.12.12 section): each URL-printing form
  is denied through `--decision-json --as-role reviewer --as-cwd CHECKOUT`,
  next to allowed bare `git remote` controls. Set
  `HARNESS_TEST_BASELINE_POLICY_01211` to the 0.12.11 `harness-policy.py` to
  assert that 0.12.11 allowed each denied form.
- **Upgrading.** No config migration. A reviewer that read the URL with these
  forms now gets a refusal; list remote names with bare `git remote`.

## session-workspace 0.12.11 — 2026-11-04

- **Reviewer panes run only exact read forms.** strict-v1 is the only
  read-only guard for a Claude reviewer, and per-tool option parsing kept
  producing new bypasses. Every reviewer shell command now passes one
  exact-form grammar, built into the immutable floor (`EXACT_FORMS`,
  `EXACT_GIT`); `workspace.json` still cannot add commands or exceptions.
  - Words are plain (letters, digits, `_ . / : , + = @ % -`) or one
    single-quoted run with nothing attached (runs may join only by the POSIX
    `'it'\''s'` idiom, which session-chat prints for a path holding an
    apostrophe), never empty or made only of `; & | ( ) < >`. Segments join
    only with `|`, `||`, `&&` and `;`. No redirection, grouping,
    substitution, comments, control characters, double quotes, backslashes
    or `==` (`reviewer.shell`).
  - The program is a bare listed name. Assignments only to `LC_*`, `LANG`,
    `LANGUAGE`, `TZ`, `NO_COLOR`, `FORCE_COLOR`, `TERM`, `COLUMNS` and
    `LINES`. Options are whole listed words before the operands; a value
    option takes the next word, which never starts with `-`; `--` only right
    after the options; a bare `-` is refused. Git's listed `OPTION=` forms
    (`--format=`, `--pretty=`, `--max-count=`, `--since=`, `--until=`,
    `--author=`, `--grep=`, `tag --sort=`, `reflog --date=`) are the only
    attached values. An unlisted form is refused
    (`reviewer.form`), and known write, follow and file-list forms keep their
    old rules.
  - Every operand, path option value (`git config --file FILE`) and git
    revision word is checked with symlinks resolved. `git -C` is refused:
    git would read the repository config found there, where
    `core.fsmonitor` or a pager runs a command. `grep -f`/`--file`,
    `rg -f`/`--file` and `jq` are not listed. `diff` and
    `git diff --no-index` compare regular files only. Git revision parts
    never start with `.` or `/`, hold `//` or have a dot-led component.
    `git blame` runs only as `git blame [REV] -- PATH`, and `git config`
    reads need `--file PATH`, except exactly `--get core.hooksPath` and
    `--get-all remote.origin.fetch`.
  - Closed bypasses: `sed -n r/etc/passwd x`, `sed -n wout x`,
    `sed -n -e '{ r /etc/passwd' -e '}' x`, `ls -L`, `ls -RL`,
    `sort -o out x`, `sort -m /etc/passwd x`, `uniq in out`,
    `git diff --output x`, `git diff /etc/passwd /dev/null`,
    `git diff a/../../etc/passwd x`, `git blame` through an outward symlink,
    `git ls-files -X/etc/passwd`, `git grep -f -q -- x`, `git config --list`
    and `--get-regexp` without `--file`, `git reflog expire`,
    `jq 'include "x" {search:"/tmp"}; .' x`, `python3 -m json.tool x`,
    `/tmp/cat x`, `PATH=/tmp cat x`, `LD_PRELOAD=`, `DYLD_*=` and `BASH_ENV=`
    prefixes, `'LANG=./cat' cat x`, zsh `cat ^x` and `a~b`, BSD `cat x --`,
    `ls -- -` (a symlink named `-`), `diff dirA dirB` with outward leaf
    symlinks, `find -L`, `-E`, `-f`, `-Bnewer` and `-samefile`, and
    `grep --context name /etc/passwd`. Of these, 0.12.10 allowed `cat ^x`,
    `a~b`, `cat x --`, `ls -- -`, BSD `find -E`, `-f`, `-Bnewer` and
    `-samefile`, `git grep -f -q -- x` and the `jq include` search path.
  - Now allowed: pipelines and lists of listed forms,
    `sed -n 'N[,M]p' FILE`, `grep -C N`, `grep --context` (a flag; the next
    word is the pattern), `grep --include/--exclude/--exclude-dir GLOB`,
    `nl -ba`, `sha256sum`, `git -P`, `git status --porcelain=v1
    --untracked-files=all --no-renames`, `git tag --list --sort=KEY
    --format FORMAT -- PATTERN`, `git remote get-url --all|--push NAME` and
    `git remote show -n NAME`. A message file is still read by one command
    on its own (`coordination.message_read`).
  - Now refused: forms outside the listed spelling, for example `head -5`,
    `head -n5`, `sort -k2`, `uniq -cf1`, `date -d`, unquoted `HEAD~1`,
    double-quoted paths and backslash escapes, plus `git -C DIR`,
    `grep -f FILE` and `jq`. Rewrite them as `head -n 5`, `sort -k 2`,
    `git diff 'HEAD~1' -- FILE`, `grep -e PATTERN` and single quotes, and
    run git from the pane checkout.
- **Claimed reviewers fail closed.** Without `SESSION_WORKSPACE_CONFIG` the
  hook stays a no-op, except when `SESSION_WORKSPACE_ROLE`,
  `SESSION_WORKSPACE_PANE_NAME` or the tmux pane `@name` holds `reviewer` as
  a word: then every gated call is refused (`identity.reviewer`) until a
  readable config of a known schema backs the pane. The wrapper checks the
  claim without Python.
- **Read-only test mode.** `harness-policy.py --decision-json --as-role
  reviewer|executor --as-cwd DIR` judges one stdin payload as that role in
  `DIR`, under enforce, with no grants or workspace identity, and prints the
  normal decision object. It reads no `SESSION_WORKSPACE_*` variable and
  never changes a live decision. `--help` and `harness-status.sh --help`
  document it. The hook wrapper now refuses any argument except
  `--codex-hook-output` (`runtime.args`), so the hook cannot reach it.
- New diag/1 codes: `hook.identity.reviewer`, `hook.reviewer.form` and
  `hook.runtime.args`. Executor, orchestrator and coordinator floors and
  their probe cases are unchanged, and both provider trees decide
  identically.
- Tests: every bypass class above with a working control, symlink cases on
  temporary fixtures, claimed-reviewer and test-mode cases. Set
  `HARNESS_TEST_BASELINE_POLICY_01210` to a 0.12.10 `harness-policy.py` to
  check which cases 0.12.10 allowed.
- No config migration. Update the plugin and restart reviewer panes.

## session-workspace 0.12.10 — 2026-11-04

- **A manual stop's record is no longer lost to the idle watcher.** The
  watcher kept the pane's run record in memory and wrote it at every sample.
  `workspace stop --pane` records the stop first, then sends `Ctrl-C` and
  waits for the pane to exit, so a sample in that wait overwrote the stop.
  `workspace status` then showed no last stop, and once the pane was gone the
  watcher recorded it as `pane closed by something other than its idle
  watcher`. This turned the CI case "stop --pane web: only the dev server
  stops (full pane name accepted); status records when and why" red at
  random on main (0.12.7 and 0.12.9).
  - The watcher and the stop now read, change and write the record under one
    exclusive `flock` on `<pane>.json.lock` next to the record. The watcher
    exits instead of writing over a stop recorded for its pane. The stop's
    write goes through `idle-watch.py record-stop`. Without `python3` no
    watcher can run, and the stop keeps its plain `jq` merge.
  - Affected since 0.12.6: panes with `idle_stop_minutes` stopped by
    `workspace stop --pane` while their watcher was armed. The watcher's own
    idle stop was not affected.
- Test (on-demand block): a pane that takes 3 s to exit on `Ctrl-C`, a
  watcher sampling every 0.05 s, and a manual stop. The stop record, the
  status line and the watcher's exit are checked. 0.12.9 loses the stop
  record every time: no last stop, or the wrong reason once the pane is gone.
- No config migration.

## session-workspace 0.12.9 — 2026-11-04

- **Pane output as an idle-stop signal.** New optional pane field
  `idle_activity`: unique values from `"connections"` and `"output"`, default
  `["connections"]` (the behavior so far). It is allowed only on a service
  pane that sets `idle_stop_minutes` and `port`, never on the browser pane,
  where Chrome writes to its pane on its own. With `"output"` selected, the
  watcher fingerprints the pane at each sample (tmux `#{history_size}` plus a
  hash of the joined screen and the last 50 lines of history), and any change
  since the previous sample counts as use. The fingerprint taken when the
  watcher arms is the baseline. A sample at which the pane's size changed (a
  resize, a sibling pane started or closed, a client attaching at another
  size) only takes a new baseline, since rewrapped text is not output. Use is
  either selected signal; `["output"]` alone ignores connections.
  - This is for dev servers that close every connection after the response,
    such as Laravel's `php artisan serve` with `Connection: close`. A
    30-second sample almost never found a connection open, so a pane in
    steady use was stopped as idle. Such a server logs each request to its
    pane, which `"output"` sees.
  - Any periodic output keeps the pane up too, such as a watcher's rebuild
    line or a health-check log, which is why the signal is opt-in.
  - `workspace status` shows `observing connections+output`, the plan and
    status JSON carry `idle_activity`, and the stop reason names both
    signals: `idle: no inbound connections to port 8000 and no new pane
    output for 30 minutes`.
- **Linux: recently closed connections count as use.** On Linux the
  `connections` signal also counts server-side `TIME_WAIT` sockets on the
  port, read from `/proc/net/tcp{,6}`. The kernel keeps one for 60 seconds
  after the server closes a connection, so the same servers stay up there
  without opting in. `status` adds `(+N closed in the last 60s)` to
  `clients=`. **Behavior change:** on Linux a default dev-server pane stays up
  for up to 60 seconds after its last request, and any short-lived
  connection that repeats at least once a minute keeps it up for good, such
  as a sibling polling a health URL. In 0.12.8 such a pane was usually
  stopped. `["output"]` alone opts out of connection counting. On macOS the
  watcher reads sockets through `lsof`, which never lists `TIME_WAIT`, so use
  `"output"` there.
- The validator refuses an unknown, repeated or empty signal,
  `idle_activity` without `idle_stop_minutes`, on a non-service pane and on
  the browser pane, with a fixture for each. The schema documents the field.
- Tests (on-demand block): a pane that selects output and prints a line
  every second stays up past the window and is stopped once it goes quiet;
  the same pane without the field is stopped (negative control); an
  output-only pane is stopped despite a held connection and window resizes;
  on Linux a default dev server answering HTTP/1.0 requests stays up through
  `TIME_WAIT`; the plan reports the signals in canonical order;
  `idle-watch.py` refuses bad `--activity` values.
- No config migration. To roll back, install 0.12.8 and remove any
  `idle_activity` keys, which older releases reject.

## session-workspace 0.12.8 — 2026-11-03

Security fix for the strict-v1 executor inline-code floor (executors and
confined orchestrators). Update both providers together and restart agents.

- Executors could run inline code by giving an interpreter or shell its
  program on stdin, because `executor.inline_code` read only argv:
  `echo 'import os' | python3`, `python3 - <<EOF`, `python3 <<EOF`,
  `node <<<'...'`, `python3 < tool.py`, `echo ls | bash`, `bash <<EOF`,
  `sh -s`. An interpreter or shell with no script operand, or with `-` as
  the script, now counts as reading its program from stdin and is refused.
  Version, help and info runs with no other option (`python3 --version`,
  `node -v`, `perl -v`, `ruby -v`, `php -m`, `bash --version`; `ruby -v -w`
  reads stdin), `python3 -m MODULE`, `node --test`/`--run`, `php -S`,
  `php -f FILE` and every script run, with or without piped input, stay
  allowed. Shell `-o`/`-O` take the next word wherever they sit in a
  cluster, so `bash -ox pipefail` has no script. Bare `python3` or `bash`
  with nothing piped in is refused too; it would only read the pane's
  stdin.
- Executors could hide inline code behind a launch prefix that the policy
  did not unwrap: `timeout 5 python3 -c ...`, `nice`, `stdbuf`, `ionice`,
  `setsid`, `taskset` and `chrt`, a shell keyword before the command
  (`then`, `do`, `else`, `!`), and `find -exec`/`-execdir`/`-ok`/`-okdir`.
  The inline-code check now unwraps each of these with its own option
  grammar, nested and combined with `env`, `command`, `exec`, `nohup` and
  `time` (which were already unwrapped), then applies the same checks. An
  option outside a prefix's reviewed grammar falls back to the first later
  shell or interpreter token. `timeout 5 python3 tool.py` and
  `nice -n 5 make` stay allowed. This unwrapping is used for the
  inline-code check only.
- A newline in a command was folded into whitespace, so a command on a later
  line was read as arguments of the first: `ls` then `python3 -c ...` on the
  next line passed every per-command floor check, and `ls` then `sudo ls`
  passed `shell.privilege`. The floor now also reads the command split into
  lines the way the shell runs it, with backslash-newline joins, unquoted
  `#` comments and heredoc bodies (`<<` and `<<-`) dropped. Both readings
  must pass, so the line-split reading can only narrow what is allowed. A
  heredoc body written to a file (`cat > notes.md <<EOF`) is data, as
  before.
- fish `--command`, `--init-command` and `-C` count as inline shell code.
- `harness-status --probe` decides five new executor and confined
  orchestrator cases: a pipe into `python3`, a heredoc into `bash`,
  `timeout 5 python3 -c ...`, `python3 -c` on a second line, and a script
  run behind `timeout`. `--floor-json` lists the launch prefixes.
- Still not covered: task-runner launchers (`uv run`, `poetry run`, `npx`,
  `bundle exec`, `npm exec`), `flock`, `watch`, `strace` and `script`, and
  languages outside the floor's tables (`awk`, `deno`, `bun`, `lua`,
  `Rscript`).
- Tests: one case per gap with an allowed control next to it. With
  `HARNESS_TEST_BASELINE_POLICY_0127` pointing at the 0.12.7
  `harness-policy.py`, each gap case also asserts that 0.12.7 allowed it.
  `HARNESS_TEST_BASELINE_POLICY` stays the baseline for the 0.12.7 cases.
- No config migration.

## session-workspace 0.12.7 — 2026-11-03

Security fix for the strict-v1 reviewer read-only floor, the orchestrator
child-write floor and the executor inline-code floor. Update both providers
together and restart agents.

- Reviewers could create or overwrite a file in their checkout with `uniq`.
  POSIX `uniq [input [output]]` writes its second operand, and nothing checked
  it, so `uniq package.json src/b.txt` or `uniq README.md notes.txt` passed.
  A `uniq` with a second operand is now refused as `reviewer.uniq`. Operands
  are counted the way BSD getopt reads them, so the macOS form
  `uniq README.md -c`, which writes a file named `-c`, is refused too.
  `uniq FILE` with options and stdin forms stay allowed.
- Every other `READ_COMMANDS` entry was audited for an operand or option that
  writes, executes or loads hidden operands, for GNU and BSD variants. The
  result is recorded next to the table in `harness-policy.py`. Gaps closed:
  `file -C`/`--compile` (writes `NAME.mgc`, `reviewer.file`); `date -s`,
  `--set` and a non-`+FORMAT` operand (set the clock, `reviewer.date`);
  `file -f`/`--files-from` and `shasum`/`cksum -c`/`--check` (read the files
  a list names, `reviewer.file_list`). No write or exec form was found in
  `cut`, `diff` (GNU diffutils has no `--output`), `du`, `jq`, `nl`, `stat`,
  `tr`, `realpath`, `printf` or the rest of the table.
- Reviewers could destroy reflog history: `git reflog` was allowed with any
  subcommand. Only bare `git reflog [options]`, `show`, `list` and `exists`
  are allowed now. `expire`, `delete`, `drop` (Git 2.50) and any other word
  after `reflog` are refused as `reviewer.git`; name a ref with
  `git reflog show REF`.
- The orchestrator's child-write floor treated every allowlisted read command
  as a read. `uniq a child/out`, `find child -delete`/`-exec`,
  `rg --pre PROG ... child`, `file -C` inside a child and
  `git -C child reflog expire` now count as child mutations
  (`orchestrator.child_write`); a confined orchestrator's
  `git reflog expire` is `orchestrator.git`.
- Executors could pass `executor.inline_code` with attached or clustered
  interpreter options, because only the exact tokens `-c`, `-e`, `--eval` and
  `-r` were matched: `python3 -c"..."`, `python3 -Bc`, `node --eval=...`,
  `node -p`/`--print`, `perl -e'...'`, `perl -E`, `perl -lne`, `ruby -e'...'`,
  `ruby -ne`, `php -r'...'`, `php -nr`. Each interpreter's options are now
  read with its own grammar up to the script operand, including
  `--eval=`/`--print=`, `perl -M'code'`, `php -B/-R/-E/--run`, `node --import`
  or `--require` of a `data:` URL, and versioned binaries (`python3.12`,
  `perl5.36`, `pypy3`, `nodejs`). The exact tokens are still refused anywhere
  in the command, and the shell branch is unchanged. Running a script file
  stays allowed, and script arguments such as `node server.js -p 3000` are
  not read as interpreter options.
- The diagnostics registry adds `hook.reviewer.uniq`, `hook.reviewer.file`
  and `hook.reviewer.date` for the DIAG line of the new denials.
- `harness-status --probe` decides the new cases: reviewer `uniq` with one
  and two operands, `git reflog` and `git reflog expire`/`delete`, `file -C`
  and `date -s`; executor `python3 -c"print(1)"`, `node --eval=1` and a script
  run; orchestrator `uniq` into a child.
- Not covered by the inline-code floor, unchanged: a program fed to an
  interpreter on stdin, and an interpreter behind a prefix the policy does not
  unwrap (`timeout`, `nice`).
- Tests: one case per gap with an allowed control next to it. With
  `HARNESS_TEST_BASELINE_POLICY` pointing at a released `harness-policy.py`
  (inside a copy of its scripts directory), each gap case also asserts that
  the release allowed it.
- No config migration.
## session-workspace 0.12.6 — 2026-11-03

- **Single service panes on demand.** `workspace start SESSION --pane NAME`
  (repeatable) starts only the named service panes of one session, such as
  the debug browser or one dev server. It creates the session with only those
  panes when it is not running, runs their declared commands, and keeps panes
  that already run. `workspace stop SESSION --pane NAME --confirmed` closes
  only those panes and leaves the session running; stopping the browser pane
  releases its port claim. NAME is the pane name or the part after
  `<project.id>-`, and only role `service` panes can be selected. `--pane`
  never attaches, and a subset start neither builds a `split_tree` layout nor
  restores or saves `retain_layout`.
- **Idle stop.** New optional per-pane `idle_stop_minutes` (1–1440, off by
  default) for service panes with a port to watch. A watcher samples the port
  every 30 seconds and stops the pane after the whole window with no use. For
  a dev server, use is any inbound connection. For the browser, use is CDP
  commands, read as the bytes clients sent (Linux `sock_diag`, macOS
  `nettop`). chrome-devtools-mcp holds its websocket open for its whole
  session and pings on it, so the open connection and its keepalive pings do
  not count. It reconnects by itself after the pane starts again. Where those
  bytes cannot be read, the browser counts connections instead. The stop and
  its reason are recorded in
  `$XDG_STATE_HOME/session-workspace/<project.id>/panes/<pane>.json`. A host
  that cannot count connections never stops a pane for idleness. The watcher
  needs `python3`.
- **Port safety.** `start --pane` refuses a dev-server pane (`port` plus
  `command`) whose port is already bound by another process, on every schema
  version, and names the holder (`... 3001 (web) is held by pid 4242
  (node)`). The schema-v5 full-start check names the holder too.
- **Status.** `workspace status` prints one CDP health line per browser pane
  (`browser: NAME http://127.0.0.1:PORT — up (...)  cdp_clients=N`) and, per
  pane, `running=yes|no`, the idle watcher and the last stop. `status` accepts
  `SESSION --pane NAME`. `workspace plan --json --running` adds a read-only
  `running` field per pane; plain `plan --json` is unchanged and still does
  not read tmux.
- **Harness (strict-v1).** The orchestrator's trusted-helper grammar admits
  `workspace-start.sh SESSION --pane NAME... [--no-attach]` and
  `workspace-stop.sh SESSION --pane NAME... --confirmed` (plus `--config` for
  this workspace) for configured service panes of that session only.
  **Behavior change:** executors and reviewers were already refused the
  lifecycle helpers, but could still run `workspace start` or `stop` through
  the `workspace` dispatcher on `PATH`, a copied dispatcher, or a script
  outside the cache. Every such route is now refused under
  `coordination.write`. Read verbs (`plan`, `status`, `doctor`) are
  unchanged. `harness-status` lists this as the `lifecycle` floor clause
  for executors and reviewers, and `--probe` checks it.
- No config migration. Update both providers and restart agent panes so the
  new policy loads. To roll back, install the previous session-workspace
  release and remove any `idle_stop_minutes` keys, which older releases
  reject.

## knowledge 0.5.12 — 2026-11-03

- Validating the context store while another process saves no longer reports
  a healthy store as unsafe. Every release renames the writer lock into a
  short-lived `.knowledge-context-stale.<pid>` quarantine and then removes it.
  A validator that listed the quarantine just before its releaser removed it
  checked the type of a path that was already gone and failed with
  "writer-lock quarantine must be a directory". A quarantine that has vanished
  is now treated as a finished teardown; one that stays a non-directory is
  still rejected. This was the intermittent
  `validator_no_spurious_failure_under_writer_churn` failure in CI (about 1
  validation in 2,500, so a run of about 240 failed now and then). Outside
  tests it could fail `/context-list`, the doctor's context check, or a save
  that started just as another writer released, because each of these
  validates the store while the previous releaser may still be removing its
  quarantine.
- The writer-churn test now prints the first rejection's message, and
  `scripts/test-context-locks.py` has a deterministic case for both providers
  that removes the quarantine at exactly that check.
- No store migration.

## knowledge 0.5.11 — 2026-11-03

- `validate-links.sh` now decodes a percent-encoded markdown link target before
  it looks for the file. A link target is a URL, so a space in a file name is
  written `%20`, for example the target `../api/1.2%20List%20Items.md`. Before,
  the validator looked for the literal name `1.2%20List%20Items.md` and reported
  the link BROKEN although `../api/1.2 List Items.md` exists.
- Each `%HH` escape decodes to its byte: `%25` is a literal percent sign, and
  UTF-8 escapes such as `%C3%A9` resolve. A `%` without two hex digits after it
  stays as it is, so a link to `50%off.md` still resolves. A link written with
  a plain space still passes.
- A BROKEN line still shows the link as written. Its "expected at" path is now
  the decoded path, so it names the file that was looked for.
- `**Related**:` header references are plain file names in backticks, not URLs,
  and are not decoded.
- The Claude and Codex copies of `validate-links.sh` had drifted. They are now
  byte-identical, and `scripts/test-provider-parity.sh` fails if they differ
  again. Both copies now ignore spaces between `(` and the link target, as
  Markdown does; before, only the Codex copy did.
- `doctor` runs the same validator, so its `docs-links` warnings change in the
  same way. No migration.

## session-walkthrough 0.3.0 — 2026-11-03

- **Recorded bundle removed. The live tour is the only mode.** Every
  walkthrough request runs the live overlay tour in the already-running
  browser. A request for a recorded walkthrough or an evidence bundle gets
  a plain answer that the plugin offers only the live tour.
- Removed `scripts/walkthrough.sh` and `walkthrough.py` (the `validate`,
  `render` and `scope` subcommands), `manifest.schema.json`,
  `descriptor.schema.json`, the capture-target descriptors, the `WT-*` rule
  fixtures, and the `adapters`, `manifest`, `output`, `receipts` and
  `workspace-integration` references. The `SESSION_WALKTHROUGH_*` settings
  are gone with them. No capture pilot was ever recorded, so no supported
  capture target is lost.
- The plugin suite now checks the manifest, the skill, its links, the overlay
  `node:test` suite and the example, and fails if a shipped file names a
  removed bundle helper. It no longer needs `git`; it still needs `python3`
  and `node`.
- Migration: none for the live tour. Bundles recorded under
  `.tmp/walkthroughs/` stay where they are, but this version cannot validate
  or re-render them; keep 0.2.1 installed if you still need to.

## session-chat 0.17.21 — 2026-11-03

- A send or dispatch now checks that the recipient actually submitted the
  line. Before, a successful `tmux send-keys Enter` counted as delivered. Codex
  reads fast input as a paste burst and turns an Enter that arrives inside the
  burst into a newline, so a dispatch to an idle Codex pane could sit in its
  input line forever while the sender reported success and pane-health showed
  `ok`. After Enter the transport reads the recipient's input line (the last
  `›` line for Codex, the `❯` box for Claude Code; the transcript copy above it
  is ignored) and waits up to `SESSION_CHAT_SUBMIT_VERIFY_MS` (default 1000) for
  the text to leave it.
- If the text is still staged, the transport waits
  `SESSION_CHAT_SUBMIT_RETRY_DELAY_MS` (default 250), presses Enter once more
  and checks again. It never pastes a second copy. If the text is still
  staged after that, send and dispatch return the new status 4,
  "Unsubmitted …": the text stays in the input line and the durable copy stays
  queued, so it is not lost. Broadcast counts these as `unsubmitted`. Do not
  resend; press Enter in that pane.
- pane-health reports a pane whose input line holds an unsubmitted
  session-chat message as `UNSUBMITTED` (unsubmitted input). A pane whose send
  lock is held is skipped, since a send in flight stages its text briefly.
- The "landed" check now waits for the end of the payload, not only the first
  `id:` marker. A payload that reached the TUI in two pieces matched the
  header's marker early, and the Enter then submitted the header alone or
  landed in the tail's paste burst. This affected Claude Code as well as Codex.
- Claude Code submits on the first Enter, so on Claude Code panes the check
  only confirms the submit and sends nothing extra. Shells, paste placeholders
  and unrecognized screens keep the old behavior. `SESSION_CHAT_SUBMIT_VERIFY_MS=0`
  turns the check off.
- Same change in the Claude and Codex copies. A sender on 0.17.20 still
  reports these sends as delivered, so update both providers together.

## session-workspace 0.12.5 — 2026-11-03

- `harness-status` now prints the strict-v1 role floor before the guard
  packs. The old `guards:` line listed only the optional `harness.guards`
  packs, and agents read it as the complete enforcement list: executor panes
  refused a correct change, citing that line as proof that reviewer read-only
  and executor containment were not enforced. Both are part of the immutable
  floor and were enforced.
- The `floor (strict-v1, not configurable):` lines are generated from
  `harness-policy.py` itself (`--floor-json`): a new `ROLE_FLOOR` table names
  each role's floor clauses and the rule ids the policy raises for them, and
  the bracketed counts are read from the enforcement tables (`EDIT_TOOL_NAMES`,
  `READ_COMMANDS`, `READ_GIT`, `HELPERS`, ...). A pane with an accepted
  identity sees its own role and an `all roles` line. Without one, every role
  is shown, plus `<orchestrator> (confined)` when the plan has environment
  coordinators outside the project root.
- The text line `guards:` is renamed `optional guard packs:`. `--json` adds a
  `floor` object and a `probe` key. `guards` is unchanged, so `harness-doctor`
  and other readers keep working. `orchestrator.child_chdir` and
  `orchestrator.protected_file` are guard-pack rules, so they stay on the packs
  line and are not shown as floor.
- New `harness-status --probe`: the policy decides the built-in cases for the
  pane's own floor (`--probe-json`) through `evaluate_payload()`, the code path
  every hook decision takes, so a pane can check its floor without emulating
  another identity. Nothing is run or written. An unexpected decision prints an
  `UNEXPECTED` line and the script exits 1. The helper grammar accepts
  `--probe` for `harness-status.sh` in every role, directly and through
  `workspace.sh harness-status`; hook decisions are otherwise unchanged.
- Tests: per-role `harness-status` fixtures for the floor and packs lines, a
  copy of the scripts with an edited `READ_COMMANDS`/`ROLE_FLOOR` that changes
  the printed floor, a simulated enforcement drift that `--probe` reports, a
  check that every floor rule is raised by the policy and every
  reviewer/executor/orchestrator rule is floor or a named guard-pack rule, and
  probes for every pane of a schema-v5 environment topology.
- No config migration. Update both providers together and restart agents: a
  0.12.3 policy refuses `harness-status.sh --probe` with `helper.argv`.

## session-workspace 0.12.4 — 2026-11-03

- strict-v1 accepts the documented operands of the knowledge docs
  validators: `validate-links.sh [docs-directory]`,
  `check-todos.sh [docs-directory]` and
  `check-freshness.sh [docs-directory] [days-threshold]`. Before, the policy
  table gave all three a no-argument grammar, so an agent could check only the
  pane's whole cwd. A scoped pass such as
  `validate-links.sh <workspace>/docs/decisions` failed with
  `[helper.argv]: validate-links.sh accepts no arguments`.
- The directory must be literal and must resolve, symlinks included, to an
  existing directory inside the pane's own cwd: the workspace root for the
  orchestrator, the pane's checkout for executors and reviewers. A relative
  directory resolves against that cwd. The policy refuses a directory outside
  that scope, any `..` component, a symlink that points outside, a file, a
  second directory, a glob or `~`, and a value that starts with `-` (the
  validators pass it to `find`, which reads `-delete` as an expression). The
  freshness threshold is an integer from 1 to 3650.
- The other helper rules do not change: one literal `bash` segment, no shell
  composition or expansion, no extra arguments, and only the selected
  installed helper version.
- No config migration; update the plugin and restart affected agents.
  Downgrading to 0.12.3 restores the no-argument rule.

## session-walkthrough 0.2.1 — 2026-11-03

- **Strict Content Security Policy.** A `style-src` without `'unsafe-inline'`,
  nonce-based policies included, blocked the overlay's `<style>` element. The
  card then rendered unstyled below the page while the dry run still reported
  no overlap. The overlay now adopts a constructed stylesheet, which
  `style-src` does not block. Where constructed stylesheets are missing it
  falls back to a `<style>` element with the page's nonce. `status()` reports
  `styles`, and the dry run stops when it is `blocked`.
- **Animated targets.** A target inside a CSS transition, such as a menu that
  opens with a scale effect, was measured mid-animation. The ring stayed on
  the wrong rectangle and the card could cover the target. The overlay now
  waits for the target to stop moving (at most `settleTimeout`, 1000 ms).
- **Re-created targets.** When a framework replaced the highlighted node, the
  ring stayed on the old rectangle and `status()` reported no target until the
  next scroll. Placement now follows page DOM changes and the end of CSS
  transitions and animations, and `status()` queries a detached target again.
- **Tours never discard the user's edits.** In agent trials, four of five
  generated tours reset the whole form from `onClose` or a step's `setup`,
  which would also drop edits the user made during the tour. The docs now
  forbid that, document `onClose` (undo only what the tour set), and put
  field changes behind action buttons.
- Docs: the Vue 2 `el.__vue__` helper now steps down from the outermost
  instance on a shared root element. The reload line works under strict CSP
  through chrome-devtools; the fallback is to repeat the first injection.
  Route steps drop unsaved edits. Optional `sourcePath` injection for
  chrome-devtools-mcp 1.11.0 or later. SKILL.md gives the example's full path,
  which agents missed when they looked next to `SKILL.md`.
- No migration. Update the plugin; an open tour keeps the version it was
  injected with until it is injected again.

## knowledge 0.5.10 — 2026-11-03

- The context store's writer lock no longer treats a successful `mkdir` as
  ownership. uutils mkdir (Rust coreutils, the default on Ubuntu 25.10 and
  later) through 0.10.0 exits 0 when it loses the race to create a directory.
  The loser then failed to write its pid file and deleted the winner's pid and
  lock directory on the way out, so concurrent saves failed with "cannot
  publish writer-lock holder PID" and a third writer could take the lock
  while the first still held it. The holder now claims the lock only by
  creating its pid file exclusively (O_EXCL), and a writer that loses that
  create keeps waiting without touching anything.
- A stale lock (holder process gone) is taken over in place under an
  exclusively created `.reclaim` marker, instead of being renamed away under a
  marker made with `mkdir`, which uutils could hand to two waiters at once. A
  release renames the whole lock directory into the in-store quarantine, so a
  takeover marker in flight leaves with it. The marker is now an empty
  owner-only file. A 0.5.9 directory marker is still accepted and still
  blocks a takeover.
- Same protocol as the session-scheduler task locks and the session-chat
  locks. A store can be shared by Claude and Codex writers, and a 0.5.9 writer
  rejects the new file marker as unsafe, so update both providers together.
  No store migration.

## session-chat 0.17.20 — 2026-11-02

- Send and queue locks no longer treat a successful `mkdir` as ownership.
  uutils mkdir (Rust coreutils, the default on Ubuntu 25.10 and later) through
  0.10.0 exits 0 when it loses the race to create a directory, so two senders
  could hold one lock at once. The holder now claims the lock by creating its
  pid file exclusively (O_EXCL).
- A stale lock (holder process gone) is taken over in place under an
  exclusively created reclaim marker, instead of being deleted. Deleting it
  could remove a lock that another sender claimed after the waiter read the old
  pid, which gave the lock two holders on any coreutils. It happened most
  often when a sender released and exited while a waiter was checking it. A
  release now renames the whole lock directory away, so the lock path never
  shows a directory with no holder.
- A lock whose pid file cannot be written now fails the send with an error,
  instead of being held with no pid. On Codex, a lock released while a sender
  checks it is no longer refused as unsafe.
- Same protocol as the session-scheduler task locks. A recipient's queue lock
  is shared by Claude and Codex senders, and a 0.17.19 sender can still
  double-acquire it, so update both providers together. No store migration;
  restart affected panes after updating.

## session-walkthrough 0.2.0 — 2026-11-02

- **Live tour mode, now the default.** "Walk me through", "walkthrough",
  "tour", "show me the changes" and `/session-walkthrough` run a live,
  self-driven overlay tour in the already-running managed browser. The
  recorded bundle runs only on explicit request ("recorded walkthrough",
  "evidence bundle", "manifest"). The skill description and SKILL.md routing
  say so.
- New `scripts/tour/overlay.js`: a dependency-free overlay injected through
  chrome-devtools `evaluate_script`. It provides a highlight ring, a card of at
  most 350px placed beside the target without covering it, keyboard and
  accessibility support, setup/poll/actions/watch steps, sessionStorage reload
  recovery, an optional setInterval guard and SPA navigation hook, and a Close
  that leaves no residue.
- New `references/live-tour.md`: authority, runtime contract, step shape,
  authoring guidance and procedure (fresh tab, `emulate` not `resize_page`,
  geometry checks not element-scoped screenshots, GET-only dry run, hand-over).
- New walkable example `examples/live-tour/`: a synthetic demo page and a
  nine-step tour, runnable through chrome-devtools or locally with
  `demo.html?manual=1`.
- New `node:test` suite (`scripts/tour/tests/`) for placement math,
  navigation, cleanup, reload restore, the setInterval guard and the demo
  fixture. The plugin suite runs it, so `node` is now needed to run the
  plugin tests.
- Bundle mode: the 0.1.x contracts are unchanged and no pilot is recorded.
  The docs now warn that element-scoped screenshots crop wrongly when
  `devicePixelRatio` is not 1.
- No migration. Update the plugin; the next walkthrough request uses the live
  tour. To roll back, install session-walkthrough 0.1.1.

## session-scheduler 0.7.9 — 2026-11-02

- Per-task locks no longer treat a successful `mkdir` as ownership. uutils
  mkdir (Rust coreutils, Ubuntu's default coreutils since 25.10) through
  0.10.0 exits 0 when it loses the race to create a directory, so two writers
  could hold one task lock at once. The holder now claims the lock by creating
  its pid file exclusively (O_EXCL), and the stale-lock reclaim marker is an
  exclusively created file instead of a directory. Both providers share the
  change.
- Mixed versions interoperate: a 0.7.8 reclaim marker (a directory) still
  blocks a 0.7.9 reclaimer, and the reverse. A 0.7.8 pane on a uutils host
  can still double-acquire, so update both providers together. No store
  migration; restart affected panes after updating.

## session-workspace 0.7.1–0.11.7 — release notes moved from SKILL.md

Upgrade and rollback notes that lived in `skills/session-workspace/SKILL.md`.
The 0.10.0 notes are already recorded below. Add release dates from the
release commits.

- 0.7.1: reviewer writes are limited to the pane's own drafts directory.
  Earlier releases let reviewers write any top-level `.md`/`.txt` in the
  messages store. That reached other panes' pending dispatch files.
  Downgrading restores it.
- 0.7.1: executors may read the selected installed plugin version. No config
  migration; update the plugin and restart affected agents. Downgrading
  restores the earlier executor cache-read restriction.
- 0.7.4: path checks for attached short options, operands after `--`, and
  redirection targets. No config migration; restart agents after updating.
  Downgrading restores the 0.7.3 gap.
- 0.11.7: quoted literal paths and inert note text. No config migration;
  update the plugin and restart affected agents. Ships with scheduler 0.7.6.
  To roll back, install session-workspace 0.11.5 (and session-scheduler 0.7.5,
  commit 69041bb).

## session-workspace 0.10.0 — 2026-09-28

- Executors and reviewers may read complete delivered messages addressed to or
  sent by their validated pane, and existing own drafts, through the existing
  single literal read grammar. Delivered files must be private, owned regular
  files with one link, directly in the validated messages grant, with no
  traversal or symlink component. Filename endpoint parsing uses the complete
  validated topology and rejects ambiguous or unknown pairs.
- **Compatibility change:** reviewer shell reads no longer cover unrelated
  messages, transport state, peer drafts, or ungranted provider inboxes. Removed
  topology peers invalidate their historical payload access. Recursive reads
  through an ancestor of a message store are refused (`rg`, `find`, `du`,
  recursive `grep`, `ls -R`); name explicit safe subdirectories. Glob exclusions
  do not override this boundary. Child tool workdirs inside stores are refused,
  and executor operands resolve from the effective tool workdir.
- Close a pre-existing reviewer read bypass: the restricted grammar rejects
  NUL-separated file-list options in `sort`, `du`, `wc`, and `find`, including
  long-option abbreviations, because list contents hide additional operands.
  Ordinary executor in-checkout shell retains its existing floor; this does
  not claim subprocess isolation. Ordinary content reads remain allowed. Bundled `du`
  depth and `ls` ignore options cannot hide implicit recursive cwd traversal.
  Git receives no message-store read exception.
- Report scoped reads and denials as `coordination.message_read`, and recursive
  traversal/workdir denials as `coordination.message_traversal`, including in
  decision JSON. Own-draft native writes and coordinator rules are unchanged.
- No schema/store migration. Update both plugins and restart affected panes.
  Rollback restores the executor read failure and broader reviewer access.
  This remains a shell-operand guardrail: Claude native Read, arbitrary program
  internals, and same-user filesystem races are not isolated by this change.

## session-chat 0.17.13 — 2026-09-28

- Incoming file dispatches show a literal full-file read command before the
  inline body. Truncation guidance points to that file, including when the total
  hook-context cap truncates the body. Keep `SESSION_CHAT_DISPATCH_INLINE_MAX`
  as a display tunable; reading a full task does not depend on raising it.
  Claude's no-Python fallback now also reports byte-based inline truncation.
- Pair with session-workspace 0.10.0 for scoped executor/reviewer reads. Drafts
  and full transport copies keep their existing locations and send routing;
  notify/assist consent behavior is unchanged. Update both plugins and restart.

## session-workspace 0.9.0 — 2026-09-28

- **Behavior change:** orchestrator remote mutations through direct `gh` calls
  are now denied even when no argument resolves to a child checkout. This closes
  the direct-command named-repository and numeric API-route gap; projects relying on those
  mutations must route them to their executor. Audit mode reports the denial.
- Allow a closed set of literal orchestrator reads using `OWNER/NAME` repository
  selectors, positional `repo view`, and reviewed repository API endpoints with
  effective GET. API fields/input require explicit GET. File input still sends
  contents to GitHub; confined coordinators retain filesystem containment.
- Reject aliases, extensions, unsupported flags, wrappers, shell composition,
  dynamic operands and path-valued repository selectors. Emit distinct
  `orchestrator.gh_read`, `orchestrator.gh_mutation`, and
  `orchestrator.gh_unsupported` decision rules. Executor and reviewer rules are
  unchanged. No owner allowlist or new configuration key is introduced.
- No schema/store migration. Update both providers and restart affected agents;
  accept Codex hook trust if prompted. Rollback restores the old mutation gap
  and read restrictions. Git redirections and loops remain out of scope. The
  policy remains an argv guardrail for root and confined orchestrators, not
  subprocess isolation: script files and stdin-fed interpreters can still run
  gh. Withhold write-scoped orchestrator credentials where remote mutations
  must be impossible.

## session-workspace 0.7.0 — 2026-09-23

- Support root-scoped environment orchestrators with own-worker routing and task
  metadata, the existing root policy floor, and workspace-health guard output.
- Make the unbound root orchestrator optional when all worker environments have
  their own orchestrator; retain control-directory coordinator confinement.
- Allow command-less service shells and browser panes anywhere inside the project
  root while keeping command-bearing services inside their environment checkout.
- Add schema-v5 pane runtime overrides for mixed Claude/Codex roles. Schemas 1–4
  retain their existing plan and policy behavior.
- Report manual browser-profile migration guidance in doctor when changing from
  a singular project profile to per-session profiles; add a shared-root template.

## session-workspace 0.6.4 — 2026-09-23

- Require `rg --no-config` as the prefix for reviewer and scoped executor
  ripgrep reads, preventing inherited configuration from enabling symlink
  traversal or preprocessors.
- Reject hostname-program and compressed-search options in the restricted read
  grammar. General executor in-checkout shell permissions remain unchanged.
- Add real ripgrep controls for hostile configuration and normal searches on
  both provider trees.

## knowledge 0.3.28 — 2026-09-19

- Fix a docs-taxonomy scanner false positive: the exact `docs/decisions/README.md`
  folder index no longer requires decision naming or `decided` metadata. It remains
  covered by documentation link, freshness, and TODO checks.
- Fix memory-backlinks scanner false positives: fenced code blocks and single-backtick inline
  code spans no longer contribute links, warnings, or dangling counts in any
  graph mode. Prose links retain their existing resolution behavior.
