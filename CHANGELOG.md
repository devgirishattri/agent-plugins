# Changelog

## Unreleased — Workspace 0.35.7

- Workspace starts Codex panes with `--no-daemon` if the installed Codex has that
  option. Previously Codex warned at each start, because the `-c` options of
  Workspace rule out the shared background server. Your own `--no-daemon`,
  `--remote`, `--cloud` or `daemon_auto_start` choice stands.
- A Codex pane starts without the bundled computer-use plugin when the program
  files of its `cua_repl` server do not exist. Previously Codex tried to start that
  server and warned. This applies to that launch only and changes no saved
  configuration. A working, disabled or custom server stays as it is. So does one
  that Workspace cannot check, or any server when your arguments choose a profile,
  directory, feature, plugin or MCP server.
- The checks run in the pane just before Codex starts. They make up to three CLI
  calls with a limit of 0.4 seconds each. `workspace plan` still never runs Codex.
  Claude panes, custom programs, permissions, stores and explicit model or effort
  settings do not change.
- Workspace passes its Codex effort as `--effort` if the interactive `codex --help`
  lists that option. Codex 0.180.0 has it only for `codex exec` and `codex review`, so
  its panes keep `-c model_reasoning_effort`. Effort settings in your own arguments
  stay as written.
- Versioned files accept `manual` for `agent.permission_mode`. It is Claude's newer
  name for `default`.
- Workspace also refuses `--yolo` for Codex, and `--dangerously-skip-permissions` and
  `--allow-dangerously-skip-permissions` for Claude, in `runtimes.<name>.args`.
  Config validation now makes this check too. Previously only the launch made it.
- New option `claude_session_names` starts Claude panes with `--name` and their pane
  name. It is off by default. Versioned files set it in `behavior`. Your own `--name`
  or `-n` stands.
- Workspace puts its options before a `--` entry in `runtimes.<name>.args`.
  Previously it put them after that entry, so the CLI did not read them as options.

Restart panes to use this version. No configuration change is needed unless a file
has one of the newly refused flags. Remove that flag first, because Workspace no
longer loads such a file. To roll back, first remove `claude_session_names` and
change `manual` to `default`, because earlier versions refuse them. Then install the
previous version and restart the panes. No saved state changes.

## Unreleased — Chat 0.25.5, Scheduler 0.11.3 and Workspace 0.35.6

- Chat handles a backlog of outdated task notices faster. Previously, 1,600
  outdated notices could exhaust the hook's 60-second timeout before it
  showed a fresh request.
- A reply that arrives while a request is on hold stays marked as
  `late-reply`. Releasing the hold no longer makes Chat count that reply
  as an acknowledgement.
- Chat and Workspace recognize idle Codex input after a result such as
  `• All checks passed (12s • 3 skipped)` followed by `▸ Worked for 15s`.
  Previously the elapsed time made the finished result look like a running turn.
- In versioned workspaces, `stop --worker` and `stop SESSION --pane` leave a
  live worker running by default if they cannot confirm idle input. A draft,
  a setup or trust prompt, a failed cursor query, tmux copy mode, a zoomed
  sibling or a pane narrower than 26 columns can prevent confirmation.
  Leave drafts and prompt decisions to the user. Only the user may override
  this check with `--force`. Orchestrators must never use it. The check can
  also report `[busy]` if the pane disappears. Check `workspace status --json`
  before any retry. Compact `stop --worker` still stops the worker immediately.
- Scheduler saves an ordinary assignment's status, history, routing and
  prompt checksum (`meta.assignment_prompt_sha256`) together. Review requests
  and retries reject a missing or mismatched prompt. This prevents
  an interrupted reassignment from sending an earlier prompt for review.
  Existing tasks without a checksum keep the previous checks.

Before upgrading or rolling back, reconcile interrupted assignments and
accepted work with the assigner. Upgrade Chat, Scheduler and Workspace
together on both providers. Run `/reload-plugins` in open Claude Code
sessions. Restart Codex panes.

Older Scheduler versions ignore the prompt checksum and can leave a stale
checksum on reassignment. Scheduler 0.11.3 then refuses review. Never clear
the checksum or restore an older prompt to match it. Once both providers
are upgraded, reassign only if the assigner confirms this is necessary,
safe and cannot duplicate accepted work. Otherwise keep review on hold.

## Unreleased — Chat 0.25.4, Scheduler 0.11.2 and Workspace 0.35.5

- Chat and Workspace no longer read an idle Codex pane as busy because a finished
  row, such as a command or a search, is clipped at the right edge. In that state a
  message stayed in the inbox until the next prompt. Clipping alone now counts only on
  the last marked row above the input, because Codex draws its status there.
  Both plugins carry the same reader and need this version.
- Codex can run a session that starts with plain `codex` or `codex resume` in its
  shared background server, outside its pane. Such a session cannot read its messages.
  When a message wakes it, it now says so and names the command that helps:
  `codex --no-daemon resume <id>`. Workspace panes are not affected, because Workspace
  starts Codex with `-c` settings, and Codex then runs in the pane.
- `pane-health` no longer counts messages for an earlier pane with the same name as
  backlog. They cannot arrive in the new pane. A line below the table gives their number.
- `check-replies` shows only the requests of the calling pane. Before, it showed the
  requests of every pane that uses the same mailbox. It still shows all of them when
  it finds no name for the calling pane.
- Panes with names such as `1` and `01` no longer count as the same pane. Before, a
  message to `1` could go to `01`, or fail because two panes seemed to match.
- The `message-search` guides and its empty result now say what the archive holds:
  pane, type and message ID, but not the text of ordinary messages. The full text of
  dispatches stays searchable.
- With ten waiting messages, the message hook needs about 25% less time on Claude and
  45% less on Codex. It sets the mode of a folder once for each operation, and the mode
  of a file only when it is wrong.
- A second `/task-review` on Claude, for a task without a separate reviewer, no longer
  claims that it sent a new request. It refuses, changes nothing, and names the
  commands that close the task. Codex did this already.
- Scheduler reads the answer of Chat in one step. The old way could, very rarely,
  record a queued message as delivered.
- The orchestrator guides say that a message arrives between two steps, and that an
  agent that only waits ends its turn or keeps each wait to about one minute.
- On a versioned config, `stop --pane` and `stop --worker` without `--force` no longer
  close a worker whose turn is still running when the screen shows only the status row
  and not "esc to interrupt".
- With the tmux setting `base-index 1`, a new Workspace session shows the agent and no
  longer an extra empty shell.
- A service session can have the name `clients`, `probe`, `activity` or `holders`.
  Before, `restart` stopped such a session and could not start it again.
- `reconcile` previews a missing pane as `[would-create]`. Before, it announced a
  failure that did not happen.
- A service command keeps its empty arguments.
- `plan --config` and `restart --config` without a path report the usage. Before,
  `plan` never ended, and `restart` stopped with an "unbound variable" error.
- In a compact workspace, starting a worker again with its label finds the running
  worker, even if orchestrator 1 is not running. The worker keeps its owner, whatever
  `--owner` says.
- Changing the label of an environment no longer overlooks a running worker, and
  `start --pane` no longer overlooks its browser. Under load, each check could fail
  about once in 500 times.
- The Workspace suite no longer pipes `echo` or `printf` into `grep -q`, which failed at
  random under load.
- No setting or stored data changes. To roll back, reinstall the previous versions.

## Unreleased — Knowledge 0.10.1

- A bare `[chat:<id>]` wake never triggers automatic recall, whatever
  `KNOWLEDGE_RECALL_ON_AGENT_MESSAGES` says. Before, it added memories that match the
  word "chat" to the context of the agent.
- The check of documents covers several links to local Markdown files on one line, and
  links with a `#part`. Before, it checked only the last one, so a missing file could pass.
- A memory search that falls back to fewer words no longer stops at an outdated entry
  that it cannot show. It tries the next words.
- `init` with a relative `--store` from a subfolder proposes the right line for
  `.gitignore`. Before, the first capture failed.
- No setting or stored data changes. To roll back, reinstall the previous version.

## Unreleased — Session Manager 2.0.2

- Deleting all sessions of a project covers only the sessions of the preview. The
  preview prints a hash of them, and the confirmed run needs this hash. If the
  selection changed in the meantime, nothing is deleted. Before, a session that
  started after the preview was deleted too. A direct call of the script with only
  `--confirmed` is refused.
- On Claude, the search keeps punctuation. Before, a request to delete `R&D` offered
  the session `RD`.
- On Claude, a quote in a title no longer cuts the title off, in the list and the search.
- On Codex, one damaged row in the list of names no longer stops the listing.
- No setting or stored data changes. To roll back, reinstall the previous version.

## Unreleased — Session Walkthrough 0.4.2

- The tour scrolls to a control that a panel hides. Before, it reported the control as
  shown, without a highlight.
- The highlight returns when the page removes a control and restores it later.
- The setup of a step is not tried again after the user leaves the step.
- In the demo, Next keeps the menu open.
- No setting changes. To roll back, reinstall the previous version.

## Unreleased — Chronos 0.2.1

- Only the test suite changed. It no longer pipes text into `grep -q`.

## Unreleased — Chat 0.25.3

- An answer that another agent asked for no longer waits for that agent's next
  message or prompt. The guides said to add `--quiet` to a reply that needs no
  action, and an agent used it for a requested answer. They now limit `--quiet` to
  information that nobody asked for.
- No script, setting or stored data changes. To roll back, reinstall the previous
  version.

## Unreleased — Scheduler 0.11.1

- Overlapping assignments of one task no longer mix their texts. Before, the
  ledger could record one assignment while the saved prompt, and later the review
  packet, held the text of the other. Each assignment now writes its own draft in
  `locks/`. Under the task lock the draft becomes `prompts/<id>.md`, together with
  the ledger record. If another assignment changed the reviewer in the meantime,
  the slower one is refused. Both providers need this version for the full effect.
- A failed, refused or crashed assignment leaves the recorded prompt unchanged. On
  Claude, a task that went to review during the transport also keeps its assignee
  and its review request. `tasks-clean` removes a draft that a crash left, together
  with its task.
- `task-done` refuses an ordinary approval that names only an earlier review
  request of the task. The message names the current request. An approval without
  a request ID still works, and `task-block` accepts every reason. The ledger
  lists the sent requests in the new field `meta.sent_review_requests`. It does
  not know requests from before the update.
- A Codex command no longer waits forever for a task lock that it cannot create:
  folder gone, disk full or read-only file system. It stops after
  `SESSION_SCHEDULER_LOCK_TIMEOUT_SECS`, like Claude.
- Other stored formats do not change. To roll back, reinstall the previous version.

## Unreleased — Chat 0.25.2

- A large inbox no longer slows an agent down or blocks it. Chat now sorts all
  waiting messages in one pass and checks only those that it can show. Before, a
  hook with many waiting messages could reach its limit of 60 seconds. On Claude,
  more than about 64 KB of waiting messages also left the hook waiting for its own
  lock, so it delivered nothing.
- One batch has at most 20 messages. The others follow after the next step or with
  the next prompt.
- Without `python3`, a message with terminal colors or other control characters no
  longer breaks the hook output. Chat drops these characters and keeps the text.
- Without `jq` and `python3`, a subagent no longer takes a message from its parent.
- Settings and stored data do not change. To roll back, reinstall the previous
  version.

## Unreleased — Workspace 0.35.4

- Workspace no longer leaves a Python cache folder, `scripts/__pycache__`, in the
  installed plugin when it starts or stops a worker or watches an idle service.
  A comparison of the installed files with the release failed on this folder.
- No settings or stored data change. To roll back, reinstall the previous version.

## Unreleased — Chat 0.25.1

- A working agent gets a message after its current step again. Since 0.23.0,
  Chat types nothing into a busy pane, and the message waited for the end of the
  turn. Now the recipient's own hook reads the inbox after each step:
  `PostToolBatch` on Claude and `PostToolUse` on Codex. It needs no input line,
  so it cannot touch a draft or answer an approval dialog. See
  [a working agent](plugins/session-chat/references/delivery.md#a-working-agent).
- Information and outdated notices still wait for the next prompt or for a
  message that needs action.
- A subagent no longer takes messages from its parent, on any hook event. The same
  applies to an agent that runs as a command of another agent in the same pane,
  such as `claude -p` or `codex exec`. This needs a readable process list, and an
  earlier prompt or step of the main agent.
- The sender now reads that the agent is working and gets the message after the
  current step.
- Start a new Claude session or run `/reload-plugins`. Restart Codex and approve
  the new hook in `/hooks`. Without that approval, a message still waits for the
  end of the turn. Stored formats do not change. To roll back, reinstall the
  previous version.

## Unreleased — Chat 0.25.0 and Scheduler 0.11.0

- `Stop` continues a turn only for a message that needs action. The hook shows
  the other waiting messages with it, or at the next prompt. The same rule
  applies to the Claude monitor. See
  [what can wake an agent](plugins/session-chat/references/delivery.md#what-can-wake-an-agent).
- `--quiet` on `send`, `dispatch` and `reply` marks information that needs no
  action. Chat types nothing for it. `routine` and `acknowledgement` updates
  are quiet.
- Scheduler marks its notices with their task and state. Chat checks waiting
  notices against the ledger. Notices of a task that moved on share one line
  with the task, its state and the message IDs. A reply never counts as such a
  notice.
- The hook shows a dispatch of up to 600 characters in full, down from 6000. A
  longer one shows its first 200 characters and the command that reads the
  file. Set `SESSION_CHAT_DISPATCH_INLINE_MAX` from 256 to 8000 to change the
  limit. The rules for peer content appear once for each batch.
- `delivery-status.sh` starts with `stage=`: `queued`, `received`,
  `acknowledged` or `completed`. `pane-health` no longer counts quiet messages
  as a backlog.
- Scheduler 0.11.0 no longer sends "ready for REVIEW" to the assigner when a
  reviewer received the request. The verdict still notifies the assigner. A
  task that you assign to your own pane sends no message. Acknowledgements
  contain one line.
- The first messages to a new Claude message store no longer fail when several
  agents send them at the same moment.
- Dispatch files, the archive, delivery history and the ledger keep every
  record. An assignment in the ledger now also names its message. The other
  stored formats do not change. Sessions on an older version still
  treat every message as actionable. To roll back, reinstall the previous
  versions.
- Start a new Claude session or run `/reload-plugins`. Restart Codex and review
  its changed hooks. Codex can install an update while its sessions run. Those
  sessions then lose their hooks until you restart them.

## Unreleased — Chat 0.24.2 and Workspace 0.35.3

- Chat 0.24.2 can start a turn without the input line. Delivery no longer
  depends on the terminal size, and a draft stays in place. Claude uses a
  plugin monitor, and its footer shows `1 monitor`. Codex uses `codex queue`.
  Chat still types the wake when the input is clearly empty.
- A request that arrives during a turn that `Stop` continued no longer waits
  for the next prompt. On Claude, the monitor announces it. On Codex, every
  `Stop` reads the inbox.
- A request to a new Codex session waits up to 30 seconds for the start
  animation to end. Before, Chat took the animation for a draft.
- A status row that repaints just before Chat presses Enter no longer leaves the
  wake unsubmitted in the input line.
- To use 0.24.2, start a new Claude session or run `/reload-plugins`. Restart
  Codex and review its changed hooks.
- Chat 0.24.1 no longer prints an `integer expected` error when several
  updates are sent at the same moment. The error did not affect delivery.
- On Codex, a request that arrives after `Stop` reads the inbox and before the
  pane becomes idle can stay queued until the next hook event.
- Chat and Workspace 0.35.3 use the same input-line parser on both providers.
  It recognizes faint or gray hints and custom status rows. Codex can shade
  the input area or draw full-width separators.
  Panes in unselected windows are readable. Drafts, dialogs, copy mode, covered
  panes and synchronized panes still block a wake. The Chat check now needs
  `python3`. Without it, requests stay queued.
  A draft containing only spaces can look empty when the cursor is at Home.
- No stored data changes. To roll back, reinstall the previous versions.

## Unreleased — Workspace 0.35.0, Scheduler 0.10.0, Knowledge 0.10.0 and Chat 0.22.0

- Workspace 0.35.0 adds [fast-forward-only releases](plugins/session-workspace/README.md#fast-forward-only-releases)
  for individual reviewed Git targets on both providers. `ff-only-v1` requires
  a strict fast-forward to the approved work commit and leaves work unchanged.
  Existing projects keep their release merges and alignment settings.
- Workspace 0.34.3 fixes absolute `stores.base` paths for versioned projects
  on both providers. Pane exports and session pins now match the plan.
  Validation rejects empty bases or overrides, control characters in these
  paths and pinned store symlinks that lead outside the project.
  Omit an empty base to use `.tmp` and remove empty overrides.
  If you used an absolute base, [check for split stores](plugins/session-workspace/README.md#upgrading-an-absolute-store-base)
  before relaunch. The upgrade moves no data.

- Workspace 0.34.2 fixes [shared DevTools](plugins/session-workspace/README.md#shared-devtools)
  shutdown on macOS. An exited child can cause a permission error when it
  is the last member of its process group. Both providers check exit and group
  membership before accepting that result. Other permission errors still stop
  preparation. Discovery now saves the catalog only after successful cleanup.
- Workspace 0.34.1 enables `--redact-network-headers` for [shared DevTools](plugins/session-workspace/README.md#shared-devtools)
  discovery and browser sessions on both providers. Pin `chrome-devtools-mcp`
  to 1.8.0 or later and restart the shared browser backend after upgrading.
  Redaction covers selected sensitive headers only. Keep response bodies,
  URLs, console data and shared cookies private. Stdio launches are unchanged.
- Compact workspaces can configure [optional Chat updates](plugins/session-workspace/README.md#optional-chat-updates).
  The task update helper suppresses repeated evidence for one recipient and
  assignment. Ordinary delivery and required lifecycle messages are unchanged.
  Omit `notifications` to keep every event enabled.
- [`workspace usage`](plugins/session-workspace/README.md#workspace-usage)
  reports observed reviews, deliveries, elapsed and classified time from
  project records. Explicit local transcripts can supply tokens, calls and
  repeated context bytes. It saves no report or message bodies.
- [`task-resource`](plugins/session-scheduler/skills/task-resource/SKILL.md)
  offers optional first-in, first-out reservations under the existing Scheduler
  home. The holder verifies cleanup before release. Recovery requires evidence
  that the previous owner cannot resume. Resolve outstanding claims before
  rolling back. No additional workflow stage is required.

- Compact projects can set `knowledge.auto_recall` to `off`, `session`,
  `prompt` or `both`. Plan and doctor report the resolved settings.
  Existing projects keep both automatic hooks and the previous message routing.
- Set `knowledge.recall_on_agent_messages` to `false` to skip automatic
  prompt lookup on whole, verified Chat and Scheduler notifications. Chat
  publishes a short-lived digest before delivery. A mixed developer question
  or unverifiable notification stays eligible. Manual recall remains available.
  [Upgrade and rollback](plugins/session-workspace/README.md#automatic-knowledge-recall).
- An optional `browser.mcp_port` enables one DevTools backend per running
  browser. Agents can discover tools before browser startup and keep their
  HTTP connection settings across browser restarts. Page operations require
  explicit IDs. Existing stdio registrations stay unchanged until an authorized
  migration. [Prerequisites and migration](plugins/session-workspace/README.md#shared-devtools).

## 2026-12-23 — Workspace 0.32.1 and Knowledge 0.9.9

- `stop` and `restart` of an orchestrator session refuse if a pane of another agent
  was moved into it, for example a worker of another orchestrator or project, or the
  lead. The message names the panes and nothing changes. `stop all` still ends everything.
- `stop development` stops nothing when tmux does not answer about the session from
  before 0.30.0. Before, it could still stop the present session.
- `restart` finds a missing `curl` for a browser, and a service port that a program on
  another terminal holds, before it stops anything. If it is not certain that the stop
  frees a port, for example one that a container runtime holds, it gives a warning and
  goes on while the service pane is live.
- When Git itself fails, Knowledge says so and gives the exit code. Before, it said
  that `.gitignore` does not cover the memory store. It still refuses the write.

## 2026-12-23 — Workspace 0.32.0

- A default-layout project with a `lead` block has a session named `lead`. A plain
  `workspace start` opens it instead of an orchestrator. Use `workspace start
  development` for an orchestrator. The lead starts orchestrators and gives them work,
  but it cannot start executors or reviewers.
- `defaults` can stand next to `models` and `efforts`.
- `restart` finds out who runs it before it stops anything. `stop lead` and
  `restart lead` refuse if a pane of another agent is in the lead's session.
- An orchestrator whose window was moved is found and not started a second time.
- Stop the lead before you remove its block. Before a downgrade to 0.31.0, stop the
  lead and remove `defaults` from a file that also has `models` or `efforts`.

## 2026-12-23 — Workspace 0.31.0

- A default-layout project can list the allowed `models` for each provider and
  `efforts` for each role. The first entry is the default. Start refuses any
  other value before it records or launches anything. With `models`, a reviewer
  gets the listed provider that its orchestrator does not use. `runtimes` and
  `defaults` keep working, but not in the same file. See the
  [fields, migration example and downgrade notes](plugins/session-workspace/README.md#allowed-models-and-efforts).
- `--runtime`, `--model` and `--effort` also work when you start an orchestrator.
  Restart uses the recorded choice again.
- `workers.show` makes new workers visible. `--hide` hides one new worker.
- `lead.max_agents` and `lead.max_orchestrators` cap the running agents. An agent
  above a cap is refused. The user gets a warning for `max_agents`. This version
  does not start a lead session.
- In the default layout, restart holds the project lock until the new agent is
  launched. Another start or stop waits, so it cannot take the restarted
  orchestrator's place. An interrupted restart releases the lock and starts nothing.
- `doctor` warns about a Codex model or effort that Codex's local list does not
  have, and about `CLAUDE_CODE_EFFORT_LEVEL`, which overrides `--effort`.
- More tmux lookups that fail no longer count as absent or as permission. `show`,
  `hide`, `label` and `status` say so, and so does a caller that cannot be identified.
- A failed worker start closes only the pane that it made, and only when tmux
  confirms that the pane is unmarked. Other panes in that window stay. If an agent
  was launched and the pane is not confirmed closed, the worker record stays and
  the pane ID is printed.

## 2026-12-23 — Workspace 0.30.1, Knowledge 0.9.8, Chat 0.20.2, Scheduler 0.9.2 and Walkthrough 0.4.1

- The reviewed deployment check no longer refuses every deployment after the
  first when `align_work_after_release` is false. Release may be ahead of work
  if it holds only merge commits and exactly the files of the newest commit it
  shares with work. Before the push, the merged release must match work exactly.
  The check still stops when a hotfix on release was also copied to work. It can
  stop when the same side branch was merged into both.
- Every reviewed deployment stops when the checkout has Git replacement refs.
- The docs freshness check uses the file date of a doc with uncommitted content
  edits. A mode change or a failed lookup keeps the commit date.
- Memory search and recall accept a query that contains an apostrophe.
- Claude's scheduler commands pass names, notes and reasons as one quoted
  argument. They state when to use `--generation`, `--force` and `--note-file`.
- `whoami` does not rename a pane when the new name differs from its
  `SESSION_CHAT_PANE_NAME`, because messaging would then refuse the pane.
- `tasks-clean` also asks for confirmation when it finds only orphans.
- A closed walkthrough stays closed. The agent no longer injects it again.

## 2026-12-22 — Workspace 0.30.0

- In the default layout, a terminal `workspace start` now creates a new
  orchestrator each time every existing one is in use. This costs model usage.
  Reattach to a particular one with `workspace start development-N`.
  Non-terminal starts and versioned configs do not number automatically.
- The default layout's first orchestrator is now tmux session
  `<project>-development-1`, pane `<project>-orchestrator-1`. Before you start
  it, stop a running `<project>-development` session. Follow the
  [upgrade steps](plugins/session-workspace/README.md#upgrade-from-029-and-earlier).
  Queued chat messages and worker records do not move to the new name.
- A default-layout start of an orchestrator that does not attach waits for the
  agent's input line and exits 1 when it does not appear.
- A terminal start that cannot reserve the session it picked does not attach.
  It prints the command that attaches by name and exits 1.
- Start, restart and `reconcile --apply` also refuse the first orchestrator when
  tmux does not say whether the old session is running.
- A tmux lookup that fails no longer counts as absent or as permission. See
  [when tmux does not answer](plugins/session-workspace/README.md#when-tmux-does-not-answer).
  - `start` and `reconcile` exit 1 when tmux does not say which sessions or
    panes run, whose they are, or (default layout) which pane runs the start.
    They no longer adopt, restart or duplicate such a session or pane.
  - `stop --pane` reports an on-demand worker as `[busy]` when its screen cannot
    be read. The reason is new: `tmux did not answer, so it is unknown whether a
    turn is running`. `--force` still stops it.
  - `plan --running` gives `running: null` when tmux is not installed or did not
    answer. A failed listing gave `false` before.
- The records of a live numbered copy and its workers no longer disappear when
  the active pane of its session carries another project's marker.
- Numbered copies record `started_by`. Older versions drop the field.
- In every layout, `stop` reports `[unknown]` and exits 1 when tmux cannot
  confirm a removal. `status` reports `unknown` health for a failed listing.

## 2026-12-17 — Workspace 0.29.2

- Managed panes no longer connect Claude Code to VS Code automatically. A
  window accepts one session at a time, so each new pane disconnected the
  previous one and left a "switched to another Claude Code session" warning.
  Panes also drop a `CLAUDE_CODE_SSE_PORT` inherited from the tmux server,
  which could attach them to another project's window.
- Run `/ide` in the Claude Code pane that needs the editor. In a versioned
  config (schemas 1–6), set `CLAUDE_CODE_AUTO_CONNECT_IDE` to `"true"` in
  `env.groups.<g>.values` to restore automatic connection for a pane group.
  The compact layout has no `env` field. Restart existing panes to apply the
  change.

## 2026-12-16 — Workspace 0.29.1, Chat 0.20.1 and Scheduler 0.9.1

- Compact orchestrators use trusted instructions in effect before the task.
  Changes made during the task cannot expand authority or waive checks.
  Orchestrators protect their own session across the full stop or restart scope.
- Reviewed Git assignments, including corrections and verification contracts,
  limit changes to the assigned checkout. The owner verifies independent
  review and authority for later Git actions. Existing authorizations still apply.
- Chat identifies the task and, when the delivery record matches, the sender
  of an unverified review. The hook withholds the packet and its path.
  Upgrade the three plugins together. No configuration or store migration is needed.

## 2026-12-15 — Workspace 0.29.0, Chat 0.20.0 and Scheduler 0.9.0

- Compact orchestrators use standing project authorization through dispatch,
  commit and normal work-branch push. Reviewed targets keep independent
  change review. Plan review is discretionary unless required. Verify CI on
  the delivered revision. Versioned checkpoints and deployment controls remain.
- Chat routes review deliveries through Scheduler on both providers.
  Two-pane feedback remains available for ordinary tasks. Assignment and
  review packets use existing grants first. Claude command
  grants name the installed helpers. Provider trust and sandbox decisions
  still apply. Codex task status also shows inline findings and delivery
  state after a missed notification. No global approval rules or configuration fields are added.
- Upgrade participating panes together and reload or restart to pick up
  commands, skills and hooks. No store or config migration is needed.
  To roll back, restore the previous three versions together and reload.

## 2026-12-15 — Workspace 0.28.0

- Claude and Codex add [engineering audits](USAGE.md#engineering-audits).
  Ask where an API, a check or a simpler guide could prevent a recurring
  mistake. The skill defaults to read-only findings. It can propose a plan
  and wait, or carry out an explicitly authorized improvement.
- No workspace configuration, hook, permission or store changes are required.
  Existing projects can keep their current workflows.

## 2026-12-15 — Cross-provider review and custom coordination paths

- Workspace 0.27.5 recommends a Codex reviewer for a Claude orchestrator
  and a Claude reviewer for a Codex orchestrator when the reviewer provider
  is unspecified. Explicit settings take precedence. The orchestrator reports
  unavailability before using a reviewer on its own provider.
- Compact projects now accept `stores.base` and `stores.overrides` for Chat,
  Scheduler and Context. Existing projects keep their default paths and
  automatic grants. [Changing paths](plugins/session-workspace/README.md#coordination-stores)
  requires restarting the affected panes. Workspace does not move data.

## 2026-12-15 — Guides state the goal and leave the method to the agent

- Workspace 0.27.4, Knowledge 0.9.7 and Scheduler 0.8.6 replace fixed steps,
  counts and fill-in templates with the goal, the facts to cover and examples.
  No script, flag or exit code changes.
- Workspace: plan and review packets state the facts that apply instead of
  filling five labels. An adversarial review chooses the cases that matter for
  the change and names any relevant case it did not check. On Claude,
  `design-sketch`, `blast-radius` and the bounded state check are shorter.
- Knowledge: a snapshot covers the commits of the session instead of the last
  five or ten, and uses any headings that help. `docs-create` no longer
  prescribes a document template, or line and reference counts for tables and
  splits.
- On Claude, `workspace-start`, `workspace-stop` and `workspace-restart` now
  point to the skill file by path. The skill name they gave before resolves to
  the command itself.
- The Codex `tasks-clean` command passes the original arguments unchanged to
  its skill. The Claude command still contains the full cleanup instructions.
- Previews, confirmations, digest checks, handoff IDs and data, role checks and
  the independent docs review are unchanged.

## 2026-12-15 — Claude replies need a message ID

- Claude Chat 0.19.7 rejects `--reply-to` with an empty message ID in
  `send-message.sh` and `dispatch-to-session.sh`. Before, the reply went out
  as an ordinary message, so the sender's `/check-replies` did not link it to
  the original. Codex already rejected it. Its version advances to match.

## 2026-12-15 — Recover an interrupted memory write directly

- Knowledge 0.9.6 adds `memory-write.sh recover --store <path>` on both
  providers. It finishes or undoes an interrupted `apply`, `index` or
  `retire`, and prints which of the two happened. Before, only another
  `apply`, `index` or `retire` did this.
- The purge, `dismiss` and `restore` refusals, the doctor and `unlock` now
  name the command. `unlock` is still needed first when the interrupted
  process left a lock.
- Recovery now changes no memory file when it cannot tell which version to
  keep. It returns `4` when a file was edited after the interruption, when a
  saved copy is damaged, or when undoing the write could remove the only copy
  of an inbox item's text. Before, it could overwrite or delete that text. The
  message says how to keep the files as they are.
- If the inbox item changed but the write is installed, recovery still refuses
  and keeps the item. The message now says how to finish.
- A failed removal is now an error. Before, recovery could report success and
  leave the inbox item or the journal in place.
- The `unlock` and `recover` commands in messages are quoted, so they work
  when a path contains a space.
- `apply`, `index` and `retire` still recover on their own, with the same
  checks. No migration is needed.

## 2026-12-15 — Cleanup previews never suggest a plain apply

- Claude Chat 0.19.6 and Scheduler 0.8.5 change one cleanup message. When
  neither `shasum` nor `sha256sum` is installed, a cleanup preview has no
  digest. It told you to run `--apply` alone, which skips the check against
  the previewed list. It now tells you to install one of them and preview
  again.
- `--apply` without a digest still works. The Codex versions advance to match
  and their behavior does not change.

## 2026-12-15 — Consolidate applies the approved bytes

- Knowledge 0.9.5 makes `consolidate` pass the hashes that the user approved
  to the memory writer, on both providers. Earlier instructions hashed the
  index, the target and the candidate again just before each write. That hid a
  change made after approval, and the write could replace it.
- `consolidate` now hashes each store file before it reads it, stages every
  file before approval and shows the hashes with the diffs. A changed file
  stops the batch and needs a new approval. So does an approved item that
  changes because you declined an earlier one.
- Two updates to one memory now build on each other. After exit `4`,
  `consolidate` checks whether the item was installed before it continues.
- The writer, its options and its exit codes do not change. No migration is
  needed.

## 2026-12-15 — Purge waits for an interrupted memory write

- Knowledge 0.9.4 stops `memory-write.sh purge` with exit 4 while an
  interrupted write's journal is pending, on both providers. Earlier releases
  deleted the candidate. If recovery then rolled the write back, neither the
  memory nor its candidate remained. `dismiss` and `restore` already refused.
- The refusal and the doctor warnings now name the commands that recover the
  journal: `apply`, `index` and `retire`. The doctor said that any
  `memory-write.sh` command did.
- After recovery, make a new purge plan. No migration is needed.

## 2026-12-15 — Shorter guides

- Scheduler 0.8.4, Chat 0.19.5, Knowledge 0.9.3 and Workspace 0.27.3 shorten
  their guides, skills and commands on both providers. Commands, options,
  confirmations and exit codes do not change. No script behavior changes and
  no migration is needed.
- Several Codex command references that repeated a skill now point to it.
- Corrections: the Scheduler guides say that a `done` or `blocked` task is
  never marked `OVERDUE`. The Claude Knowledge guide says that Codex plugin
  hooks accept `command` and `mcp_tool` handlers. The Workspace README says
  that `stop --worker NAME` in the default layout needs no `--confirmed`.
- The root README documents `SESSION_SCHEDULER_LOCK_TIMEOUT_SECS` (default 10
  seconds). An invalid value falls back to 10 on Claude and stops the Codex
  helper with an error.
- Entries from Workspace 0.18.1 down are shorter. They keep behavior,
  migration and rollback notes. Git history holds the original text.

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

Workspace 0.27.0 retired `strict-v1` and its hooks on both providers. The
`strict-v1` rules in this and earlier entries no longer apply.

- Strict-v1 requires a literal installed helper invocation. No role may remove
  or move the project root, its ancestors or the home directory with `rm`,
  `mv`, `rmdir` or `find -delete`.
- Strict-v1 applies the orchestrator's child-write rules to more copy, redirect,
  shell-input and child Git forms.
- The orchestrator refuses direct writes to its configured scheduler ledger.

## session-chat 0.17.24 — 2026-11-22

- Senders and receivers resolve their pane from the calling process's tmux
  ancestry. The outgoing envelope carries the resolved name and pane ID.
- A matching launcher-supplied `SESSION_CHAT_PANE_NAME` works as before. A
  mismatch refuses the operation before mailbox or reply-correlation writes.
  Read-only name lookup can use the supplied name when tmux is unreachable.
- Attribution trusts the tmux server. A process with administrative access to
  that server can rename or drive a pane, including in a non-peer workspace.

## session-scheduler 0.7.13 — 2026-11-22

- Ordinary and contracted review, done and block transitions require the
  calling pane's verified actor before the scheduler writes a record or a
  verdict artifact. An unavailable tmux socket or process table refuses the
  transition.
- Scheduler notifications require session-chat 0.17.24 or later. Both providers
  also verify that version before reading a `--note-file` draft. If the
  installed version becomes too old or unknown after commit, cleanup keeps the
  draft.
- Existing tasks and verdicts need no data migration.

### Verify the upgrade

Upgrade all three plugins together. Reload Claude plugins with `/reload-plugins`.
Restart affected Codex panes and accept plugin trust.

For the full regression checks, use a terminal with tmux and process-table
access and a checkout of the matching marketplace revision. Run from its root.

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

- Schema 6 adds optional peer orchestrators (`peers`). Declare one root
  orchestrator and the checkouts it can use. A user can start another instance
  by session ID, such as `workspace start development-2`. Each orchestrator
  starts and owns its executor and reviewer workers. A config without `peers`
  follows schema 5.
- Workers start in their own tmux windows. `workspace show NAME` and
  `workspace hide NAME` move a running worker. `workspace stop --worker NAME --confirmed`
  checks for unfinished work. A held name or checkout reports its owner and
  exits 3.
- `workspace plan --json` lists workers by name, role, checkout and owner.
  `--running` adds liveness, and `workspace status --json` reports live
  visibility. The engine records peer instances under `XDG_STATE_HOME` and
  pins that location for each launched pane.
- `SESSION_WORKSPACE_HIDDEN_SIZE` sets the hidden window size (default
  `160x48`, minimum `40x10`).
- Strict-v1 checks peer ownership. In schema 5, workers in an environment
  managed by the unbound root orchestrator now accept its `environment=root`
  task tag.
- Workspace sends tmux commands to one socket path. Bound clients use `-N`.
  Only `workspace start` can create a server, with `new-session`, at most once.
  It does so only if tmux reports no server at the selected socket when the
  command begins. A missing `TMUX_TMPDIR` is rejected. Idle watchers verify both the
  project and pane markers before claiming a pane.
- Upgrade both providers before using schema 6. See the
  [peer configuration and rollback procedure](codex/plugins/session-workspace/skills/session-workspace/references/environments.md#peer-orchestrators-schema-6).

## session-workspace 0.16.2 — 2026-11-19

- `workspace start SESSION --pane NAME` now waits for a worker's input line to
  stay on screen before reporting `[ready]`. A menu or a missing input line
  restarts the wait. Before, a Codex hook-review or folder-trust menu could
  follow a briefly shown `›`.
- `SESSION_WORKSPACE_AGENT_READY_SETTLE_MS` defaults to `1500` milliseconds.
  Set it to `0` to accept the first input line. The window counts toward
  `SESSION_WORKSPACE_AGENT_READY_TIMEOUT` and runs outside the project lock.
  A timeout reports whether the agent showed a choice, had no input line, or
  showed one too briefly.

## Plugin instruction updates — 2026-11-18

- Knowledge 0.5.14 clarifies how to review documents and run validators. Session Chat 0.17.23 documents pane discovery, draft ownership and delivery results.
- Session Manager 1.8.1 documents Codex archive filters. Session Scheduler 0.7.11 explains when a review can be retried and how to check its delivery.
- Session Walkthrough 0.3.1 explains what closing a live tour removes. Session Workspace 0.16.1 documents which commands each workspace role can run.

## session-manager 1.8.0 — 2026-11-16

- **Codex can archive and unarchive a session.** New Codex-only
  `session-archive` and `session-unarchive` skills and commands run the native
  `codex archive` and `codex unarchive`. Archiving is the reversible step
  before a delete: the session moves to `archived_sessions/` and leaves the
  active list until it is unarchived. Claude Code has no local session archive,
  so the Claude side is unchanged apart from the version.
- `list-sessions.sh` accepts `--archived-only`, and `search-sessions.sh` takes
  an optional `--archived` or `--archived-only` after the query.

## session-workspace 0.16.0 — 2026-11-16

- **Coordinators name their workers with a label.** An executor or reviewer
  pane in a schema-v5 environment's development session may now omit `name`.
  The loader names it `<project.id>-<environment>-executor` or `-reviewer`,
  plus `-<label>` once the environment has a label. A name written in the
  config is never changed.
- **New verb `workspace label ENVIRONMENT [LABEL | --clear] [--json]`.**
  Without a label it shows the label and the worker names. A label starts with
  a lowercase letter or digit and contains 1–24 characters from `a-z`, `0-9`
  and `-`. It is kept in the project state file `labels.json`, so the names
  survive restarts.
- `label` is refused in these cases:
  - a worker whose name would change is running
  - the new names would not be unique
  - the config names all the environment's workers
- Strict-v1 lets an environment coordinator label its own environment and the
  root coordinator label any. Workers are refused. A label grants nothing.
- Run records, session-chat queues, scheduler assignments and per-pane memory
  stay keyed by pane name: relabel between tasks.

## session-workspace 0.15.1 — 2026-11-16

- **The policy hook now runs for the newer tools.** Before 0.15.1, some tools ran with no policy
  check: `REPL`, `Workflow`, `EnterWorktree` and `SubagentHandback` on Claude
  Code, and `spawn_agent` and every MCP tool on Codex. Codex asks
  to trust the changed hook again.
- Strict-v1 reports, but never blocks, worktree, spawn and Codex MCP calls in
  worker panes. An integrity failure now refuses these tools. The hook does not
  cover `UserPromptExpansion`.

## session-workspace 0.15.0 — 2026-11-16

- **Lanes can no longer change each other's branches.** Linked worktrees share
  every ref. Before 0.15.0, an executor could move, delete or push another
  lane's branch, and a root orchestrator could write lane branches. Strict-v1
  now refuses these (`git.lane_ref`).
- **Config.** `environments[].branch` is required when an environment's checkout
  shares its git repository with another checkout. It must be unique and a safe
  literal branch name. An orchestration target in that environment must use it
  as `work_branch`. Adding it restarts only that environment's panes.
- **Migration:** a config with environments on shared worktrees fails
  validation with `environments that share a git repository must each
  declare branch` until each declares the branch its worktree is on.
- Keep release branches protected on the remote. Lanes do not deploy; merge
  them into the release branch in the main checkout.

## session-manager 1.7.12 — 2026-11-16

- **Deleting a Claude session, singly or in bulk, now removes everything Claude
  Code keeps for it.** Earlier releases left these behind:
  - set-aside transcripts `<session>.orphaned-*.jsonl` and
    `<session>.jsonl.superseded-*`, which hold the same content as the live one
  - `image-cache/<session>/`, `uploads/<session>/`, `dev-mods/<session>/`,
    `tasks/<session>/` and `cache-break-state-<session>.json`
  - the temp directory `claude-<uid>/<project>/<session>/` under
    `CLAUDE_CODE_TMPDIR`, `TMPDIR` or `/tmp`
- A target reached through a symlinked directory is refused and reported. A
  temp root that is a symlink or owned by another user is refused.

## session-workspace 0.14.1 — 2026-11-16

- **An active harness turns off Claude Code `@file` mentions.** A mention
  inserts file contents without a tool call, so no hook saw it: a dispatched
  `@<path>` could read a file outside the pane's checkout. Panes launched in
  `audit` or `enforce` get `CLAUDE_CODE_DISABLE_FILE_MENTIONS=1`, which
  `env.groups` cannot override. The plan lists it in `env_names`. An inactive
  harness leaves mentions alone.
- **Codex panes turn the paste burst off**, which could leave a session-chat
  message unsubmitted. Every Codex pane launches with
  `-c tui.disable_paste_burst=true`, unless `runtimes.<name>.args` already
  mentions `disable_paste_burst`.
- The `SessionStart` hook now also matches `fork`, in both trees.

## chronos 0.1.5 — 2026-11-16

- The Claude mid-turn time refresh now runs on `PostToolBatch`, once per tool
  batch, instead of on `PreToolUse` before every tool call.
  `CHRONOS_INTERVAL_MIN` (default 5 minutes) and the per-session state are
  unchanged. A `PreToolUse` call from an older configuration is still throttled.
- The Codex build is unchanged (per-prompt `UserPromptSubmit` only).

## knowledge 0.5.13 — 2026-11-16

- **The consolidation nudge no longer continues the turn.** Both providers now
  print `{"systemMessage": "..."}` from the Stop hook. Only the user runs
  consolidate, so the reminder goes to the user.
- Claude `hooks/hooks.json` quotes every `${CLAUDE_PLUGIN_ROOT}` path, so a
  plugin root with a space in it runs, and `claude plugin validate --strict`
  passes.

## session-scheduler 0.7.10 — 2026-11-16

- **An unsubmitted dispatch is recorded as queued, not failed.** session-chat
  0.17.21 returns status 4 when a dispatch is staged in the recipient's input
  line but not submitted. Nothing is rolled back or resent. This covers
  `task-assign`, the `task-review` reviewer dispatch, assigner acks, verdict
  notifications and contract dispatches. A WARN names the pane to press Enter in, and `task-assign`
  prints `dispatch: unsubmitted`. Earlier releases could roll back the
  assignment or send a duplicate. Ledger and `diag/1` outcome words are
  unchanged.

## session-chat 0.17.22 — 2026-11-16

- **Queued messages reach Claude again.** A message queued for a busy Claude
  Code pane showed on screen but never entered the model's context. The Codex
  copy is unchanged.
- Pane auto-naming uses `session_title` first, then the transcript. It never
  overwrites an existing name.
- `hooks/hooks.json` quotes every `${CLAUDE_PLUGIN_ROOT}` path, so a plugin
  root with a space in it runs, and `claude plugin validate --strict` passes.
- Start Codex agent panes with `tui.disable_paste_burst = true` (recommended).
  Leave it off in panes a person types into.

## session-workspace 0.14.0 — 2026-11-16

Phase 1 of several orchestrators ("lanes") in one project: shared services.

- **`environments[].shared_sessions`.** An environment with an orchestrator may
  list unbound sessions of service shells that it shares with other
  environments. The ids must be unique, name configured sessions that no
  environment owns, and hold only service shell panes. Without an orchestrator
  the error is `shared_sessions requires an environment orchestrator`. Changing
  the list restarts only that environment's panes.
- **Start-only sharing.** That orchestrator may run `start SESSION --pane NAME`
  on a listed session. A running pane is kept. Its `stop`, `restart` and
  `reconcile` are refused (`routing.shared_stop`), as is a whole-session
  `start`. The root coordinator, the user and the idle watcher stop shared
  services as before. Workers never get the shared set.
- **`started_by`.** A pane launched by `start` or `reconcile` from a harness
  pane records that pane in `@session_workspace_started_by`. `workspace status`
  prints `started by: NAME`, and its JSON has `started_by` (null when unknown
  or not running). It is informational; nothing authorizes on it.

## session-workspace 0.13.2 — 2026-11-16

Groundwork for several orchestrators ("lanes"), each on its own git worktree.

- **Policy gaps closed.** `Monitor` commands (on Claude Code before 2.1.314)
  and `PowerShell` commands (on any version) reached no policy. `Monitor` now
  follows the `Bash` rules, and an active harness refuses `PowerShell`.
- **A hook that cannot run blocks the call** (Claude Code 2.1.295 and later).
- **An environment orchestrator's shell** could stop, restart or reconcile
  another environment's sessions or shared services. It now has the same scope
  as its helper calls (`routing.scope`). The root orchestrator is not narrowed.
- **Orchestrators cannot write the main checkout or git common dir of lanes**
  on linked worktrees (`orchestrator.child_write`). A main checkout that holds
  the project root or the orchestrator's cwd stays writable, except its `.git`.
  Submodules are unchanged.
- `start --pane` releases the project lock before its readiness waits, so other
  `start` and `stop` calls no longer time out. A pane stopped during the wait
  is reported as not ready.
- Adding, changing or removing another environment no longer fails running
  panes closed (`identity.scope`). A change to a pane's own entry still does.
  The root orchestrator reaches a new lane's orchestrator without a restart.
  The plan carries `scope_identity` for each scoped pane.

## session-workspace 0.13.1 — 2026-11-12

- **Executors may write the `find -exec` placeholder as a bare `{}`.** Before,
  it was refused with `path.dynamic`. It stays refused where `{}` could start a
  command, for example `time find ... {} +`; use `'{}'` there. Reviewer panes
  are unchanged. No config migration.

## session-workspace 0.13.0 — 2026-11-12

- **On-demand workers.** In an active strict-v1 harness (schema 2-5), an
  executor or reviewer pane can set `"launch": "on_demand"`. The default is
  `"launch": "always"`.
  - A full `workspace start` or `reconcile --apply` leaves it down, reported as
    `[on-demand] ... start it with: workspace start SESSION --pane NAME`, and
    keeps it when it is running. It does not create a session that holds only
    on-demand workers.
  - Validation refuses `launch` on any other role, without an active harness,
    and in a `split_tree` session.
  - `plan` marks the pane `(on demand: ...)` and its `--json` pane carries
    `launch`. `status` adds a `launch: on demand` line with the start command
    while it is down. The Stop health check does not count it as missing.
- **`start --pane` for a worker waits until it is ready**: the agent draws its
  input line (Codex `›`, Claude Code `❯`). A numbered choice, such as a folder
  trust question, is not ready. After `SESSION_WORKSPACE_AGENT_READY_TIMEOUT`
  seconds (default 120) it reports `[not ready] ... the pane is left running`
  and exits non-zero.
- **`stop --pane` leaves a busy worker running.** A worker is busy with any of
  these: an `assigned` task, a task it reviews in `review`, unread session-chat
  inbox rows, or a running turn (`esc to interrupt`). It reports
  `[busy] ... left running: <reasons>` and exits 1, and the summary gains
  `busy: N`. `--force` (with `--pane` only) stops it anyway.
- **strict-v1:** the orchestrator may start and stop its on-demand workers,
  never with `--force`. It may no longer stop or restart, by any route, the
  session that holds its own pane (`orchestrator.self_stop`). This includes
  `all`, `--all` and any session stop while `behavior.stop_scope` is `all`.
- With uutils `mkdir`, two processes could hold the project lock. The lock is
  now claimed by an exclusive pid file.
- **Upgrading.** No config migration. If an orchestrator now gets
  `orchestrator.self_stop`, run the command from a terminal outside the
  workspace, or stop the other sessions by name.

## session-workspace 0.12.13 — 2026-11-12

- **Schema-v5 Stop health warnings run.** With `harness.guards.workspace_health`
  set, v5 panes showed no dirty-root, missing-pane or branch-ahead warning.
- Under reviewed-git-v1 the hook does not refuse an executor's
  `git push --force`, `git reset --hard` or `git checkout -B`. The README now
  says so, and lists `SESSION_WORKSPACE_READ_PATHS_JSON` and
  `SESSION_WORKSPACE_SCOPE_JSON`.

## session-workspace 0.12.12 — 2026-11-04

- **Reviewer `git remote` reads only as bare `git remote`** (`reviewer.git`).
  `git remote -v`, `--verbose`, `get-url [--all|--push] NAME` and
  `show -n NAME` print the remote URL, which can hold a credential. 0.12.11
  allowed them. Executor and orchestrator Git checks are unchanged.
- No config migration.

## session-workspace 0.12.11 — 2026-11-04

- **Security: reviewer panes run only exact read forms.** strict-v1 is the only
  read-only guard for a Claude reviewer. 0.12.10 still allowed `cat ^x`, `a~b`,
  `cat x --`, `ls -- -`, BSD `find -E`, `-f`, `-Bnewer` and `-samefile`,
  `git grep -f -q -- x` and a `jq include` search path. `workspace.json` cannot
  add commands or exceptions.
- **Now refused:** unlisted spellings such as `head -5`, double quotes,
  backslashes, redirection, `git -C`, `grep -f` and `jq`. Use forms such as
  `head -n 5`, `sort -k 2`, `grep -e PATTERN`,
  `git diff 'HEAD~1' -- FILE` and single quotes, and run git from the pane
  checkout.
- **Claimed reviewers fail closed.** Without `SESSION_WORKSPACE_CONFIG` the
  hook stays a no-op. But if `SESSION_WORKSPACE_ROLE`,
  `SESSION_WORKSPACE_PANE_NAME` or the tmux pane `@name` holds `reviewer`,
  every gated call is refused (`identity.reviewer`) until a readable config
  of a known schema backs the pane.
- No config migration. Update the plugin and restart reviewer panes.

## session-workspace 0.12.10 — 2026-11-04

- **A manual stop's record is no longer lost to the idle watcher.** The symptom
  was no last stop in `status`, or `pane closed by something other than its
  idle watcher`. Affected since 0.12.6: panes with `idle_stop_minutes` stopped by
  `workspace stop --pane`. Both now update the record under a lock,
  `<pane>.json.lock`.
- No config migration.

## session-workspace 0.12.9 — 2026-11-04

- **Pane output as an idle-stop signal.** New optional pane field
  `idle_activity`: unique values from `"connections"` and `"output"`, default
  `["connections"]`. It is allowed only on a service pane that sets
  `idle_stop_minutes` and `port`, never on the browser pane. The validator
  refuses other use, and unknown, repeated or empty values.
  - `"output"` counts any new pane output as use, including periodic lines such
    as a rebuild or health-check log. A pane resize does not count.
    `["output"]` alone ignores connections.
  - Use it for dev servers that close every connection after the response, such
    as `php artisan serve` with `Connection: close`.
  - `workspace status` shows `observing connections+output`, the plan and status
    JSON carry `idle_activity`, and the stop reason names both signals:
    `idle: no inbound connections to port 8000 and no new pane
    output for 30 minutes`.
- **Behavior change on Linux:** `connections` also counts server-side
  `TIME_WAIT` sockets, so a default dev-server pane stays up for up to 60 seconds
  after its last request. A connection that repeats at least once a minute, such
  as a health poll, keeps it up for good. `["output"]` alone opts out. `status`
  adds `(+N closed in the last 60s)`. On macOS the watcher reads sockets
  through `lsof`, which never lists `TIME_WAIT`, so use `"output"` there.
- No config migration. To roll back, install 0.12.8 and remove any
  `idle_activity` keys, which older releases reject.

## session-workspace 0.12.8 — 2026-11-03

Security fix for strict-v1 executors and confined orchestrators. Update both
providers together and restart agents.

- Before 0.12.8 they could run inline code in three ways: on an interpreter's or
  shell's stdin, behind a launch prefix such as `timeout`, `nice` or
  `find -exec`, or through fish `--command` options. A command on a second line also escaped
  per-command checks, including `sudo`. All are now refused.
- A bare `python3` or `bash` with nothing piped in is refused too. Script runs
  and `python3 -m MODULE` stay allowed.
- No config migration.

## session-workspace 0.12.7 — 2026-11-03

Security fix for strict-v1. Update both providers together and restart agents.

- Reviewers could write files (`uniq` with a second operand, `file -C`), set the
  clock (`date -s`), read files named in a list (`file -f`, `shasum -c`) and
  destroy reflog history (`git reflog expire`).
- The orchestrator's child-write floor treated writing forms of read commands as
  reads.
- Executors could pass inline code in attached or clustered interpreter options,
  such as `python3 -c"..."` or `node --eval=...`.
- No config migration.

## session-workspace 0.12.6 — 2026-11-03

- **Single service panes on demand.** `workspace start SESSION --pane NAME`
  (repeatable) starts only the named service panes of one session and keeps
  panes that already run. `workspace stop SESSION --pane NAME --confirmed`
  closes only those panes; stopping the browser pane releases its port claim.
  NAME is the pane name or the part after `<project.id>-`. Only role `service`
  panes can be selected. `--pane` never attaches, and a subset start neither
  builds a `split_tree` layout nor restores or saves `retain_layout`.
- **Idle stop.** New optional pane field `idle_stop_minutes` (1–1440, off by
  default) for service panes with a port. A watcher samples every 30 seconds
  and stops the pane after the whole window with no use.
  - For a dev server, use is any inbound connection.
  - For the browser, use is CDP commands, read as the bytes clients sent (Linux
    `sock_diag`, macOS `nettop`), not an open connection or its keepalive pings.
    Where those bytes cannot be read, connections count.
  - The stop and its reason are recorded in
    `$XDG_STATE_HOME/session-workspace/<project.id>/panes/<pane>.json`.
  - A host that cannot count connections never stops a pane for idleness. The
    watcher needs `python3`.
- **Port safety.** `start --pane` refuses a dev-server pane (`port` plus
  `command`) whose port another process holds, on every schema version, and
  names the holder (`... 3001 (web) is held by pid 4242
  (node)`).
- **Status.** `workspace status` prints a CDP health line per browser pane
  (`browser: NAME http://127.0.0.1:PORT — up (...)  cdp_clients=N`) and, per
  pane, `running=yes|no`, the idle watcher and the last stop. It accepts
  `SESSION --pane NAME`. `workspace plan --json --running` adds a read-only
  `running` field; plain `plan --json` does not read tmux.
- **Strict-v1.** The orchestrator may start and stop service panes with
  `--pane`. Executors and reviewers can no longer run `workspace start` or
  `stop` by any route (`coordination.write`).
- No config migration. Update both providers and restart agent panes. To roll
  back, install the previous release and remove any `idle_stop_minutes` keys,
  which older releases reject.

## knowledge 0.5.12 — 2026-11-03

- Context-store validation no longer fails now and then with "writer-lock
  quarantine must be a directory". This happened while another process released
  the lock and removed its `.knowledge-context-stale.<pid>` directory. It could
  fail
  `/context-list`, the doctor's context check or a save.
- No store migration.

## knowledge 0.5.11 — 2026-11-03

- `validate-links.sh` decodes percent-encoded link targets (`%20`, `%25`, UTF-8
  escapes) before it looks for the file. A `%` without two hex digits stays as
  it is. `**Related**:` header references are not decoded.
- A BROKEN line shows the link as written and the decoded "expected at" path.
- Both providers now ignore spaces between `(` and the link target.
- `doctor` `docs-links` warnings change in the same way. No migration.

## session-walkthrough 0.3.0 — 2026-11-03

- **Recorded bundle removed. The live tour is the only mode.**
- Removed `scripts/walkthrough.sh` and `walkthrough.py` (`validate`, `render`
  and `scope`), the manifest and descriptor schemas, the `WT-*` rules, the
  bundle references and the `SESSION_WALKTHROUGH_*` settings.
- Migration: none for the live tour. Bundles under `.tmp/walkthroughs/` stay,
  but this version cannot validate or re-render them; keep 0.2.1 installed if
  you still need to.

## session-chat 0.17.21 — 2026-11-03

- A send or dispatch now checks that the recipient actually submitted the line.
  Before, a Codex pane could hold it unsent while the sender reported success.
- It waits up to `SESSION_CHAT_SUBMIT_VERIFY_MS` (default 1000). If the text is
  still staged, it waits `SESSION_CHAT_SUBMIT_RETRY_DELAY_MS` (default 250) and
  presses Enter once more. It never pastes a second copy.
- If the text stays staged, send and dispatch return the new status 4,
  "Unsubmitted …". The text stays in the input line and the durable copy stays
  queued. Broadcast counts these as `unsubmitted`. Do not resend; press Enter
  in that pane.
- A payload that arrives in two pieces is no longer submitted as its header
  alone.
- pane-health reports such a pane as `UNSUBMITTED`. A pane whose send lock is
  held is skipped.
- Shells, paste placeholders and unrecognized screens keep the old behavior.
  `SESSION_CHAT_SUBMIT_VERIFY_MS=0` turns the check off.
- Update both providers together: a 0.17.20 sender still reports these sends as
  delivered.

## session-workspace 0.12.5 — 2026-11-03

- `harness-status` prints the strict-v1 role floor, renames `guards:` to
  `optional guard packs:` and gains `floor` in `--json`. New `--probe` exits 1
  on an unexpected decision.
- No config migration. Update both providers together and restart agents: a
  0.12.3 policy refuses `--probe` with `helper.argv`.

## session-workspace 0.12.4 — 2026-11-03

- Strict-v1 accepts the documented operands of `validate-links.sh`,
  `check-todos.sh` and `check-freshness.sh`: a docs directory inside the pane's
  own cwd, and a freshness threshold.
- No config migration; update the plugin and restart affected agents.
  Downgrading to 0.12.3 restores the no-argument rule.

## session-walkthrough 0.2.1 — 2026-11-03

- The overlay renders under a strict Content Security Policy, including a
  `style-src` without `'unsafe-inline'`. `status()` reports `styles`, and the
  dry run stops when it is `blocked`.
- The highlight waits for a moving target (at most `settleTimeout`, 1000 ms)
  and follows a target that the page re-creates.
- **Tours must never discard the user's edits.** `onClose` undoes only what the
  tour set, and field changes go behind action buttons. Route steps drop
  unsaved edits.
- Optional `sourcePath` injection needs chrome-devtools-mcp 1.11.0 or later.
- No migration. An open tour keeps its old version until it is injected again.

## knowledge 0.5.10 — 2026-11-03

- Two writers could hold the context-store lock with uutils `mkdir` (through
  0.10.0; default on Ubuntu 25.10 and later). Saves failed with "cannot publish
  writer-lock holder PID". The lock is now claimed by an exclusive pid
  file.
- The `.reclaim` marker is now an empty owner-only file. A 0.5.9 directory
  marker still blocks a takeover.
- A 0.5.9 writer rejects the new marker, so update both providers together. No
  store migration.

## session-chat 0.17.20 — 2026-11-02

- Two senders could hold one send or queue lock at once. This happened with
  uutils `mkdir` (through 0.10.0; default on Ubuntu 25.10 and later), or after a
  stale-lock cleanup on any coreutils. A lock whose pid file cannot be written
  now fails the send. On Codex, a lock released while a sender checks it is no longer
  refused as unsafe.
- A 0.17.19 sender can still double-acquire a recipient's queue lock, so update
  both providers together. No store migration; restart affected panes.

## session-walkthrough 0.2.0 — 2026-11-02

- **Live tour mode, now the default.** "Walk me through", "walkthrough",
  "tour", "show me the changes" and `/session-walkthrough` run an overlay tour
  in the already-running managed browser. The recorded bundle runs only on
  explicit request ("recorded walkthrough", "evidence bundle", "manifest").
- New overlay `scripts/tour/overlay.js` and reference
  `references/live-tour.md`.
- New example `examples/live-tour/`, runnable through chrome-devtools or
  locally with `demo.html?manual=1`.
- No migration. To roll back, install session-walkthrough 0.1.1.

## session-scheduler 0.7.9 — 2026-11-02

- Two writers could hold one task lock with uutils `mkdir` (through 0.10.0;
  Ubuntu's default since 25.10). The lock is now claimed by an exclusive pid file,
  and the reclaim marker is a file instead of a directory.
- A 0.7.8 and a 0.7.9 reclaim marker still block each other. A 0.7.8 pane on a
  uutils host can still double-acquire, so update both providers together.
  No store migration; restart affected panes.

## session-workspace 0.7.1–0.11.7 — release notes moved from SKILL.md

Upgrade and rollback notes that lived in `skills/session-workspace/SKILL.md`.
The 0.10.0 notes are recorded below.

- 0.7.1: reviewer writes are limited to the pane's own drafts directory.
  Earlier releases let reviewers write any top-level `.md`/`.txt` in the
  messages store, including other panes' pending dispatch files. Downgrading
  restores that.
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
  sent by their validated pane, and existing own drafts.
- **Compatibility change:** reviewer shell reads no longer cover unrelated
  messages, transport state, peer drafts or ungranted provider inboxes. Peers
  removed from the config lose access to their old payloads. Recursive reads
  through an ancestor of a message store are refused (`rg`, `find`, `du`,
  recursive `grep`, `ls -R`); name explicit safe subdirectories.
- Closes a reviewer read bypass through NUL-separated file-list options in
  `sort`, `du`, `wc` and `find`.
- No schema/store migration. Update both plugins and restart affected panes.
  Rollback restores the executor read failure and broader reviewer access.
- This is a shell-operand guardrail. It does not isolate Claude native Read,
  program internals or same-user filesystem races.

## session-chat 0.17.13 — 2026-09-28

- Incoming file dispatches show a literal full-file read command before the
  inline body, and truncation guidance points to that file.
  `SESSION_CHAT_DISPATCH_INLINE_MAX` stays a display tunable; reading a full
  task does not depend on raising it.
- Pair with session-workspace 0.10.0. Update both plugins and restart.

## session-workspace 0.9.0 — 2026-09-28

- **Behavior change:** direct orchestrator `gh` remote mutations are now denied,
  even when no argument resolves to a child checkout. Before, named-repository
  and numeric API routes passed. Route such mutations to the executor. Audit
  mode reports the denial.
- Literal orchestrator reads with `OWNER/NAME` selectors, `repo view` and
  reviewed API endpoints (effective GET) are allowed. New rules:
  `orchestrator.gh_read`, `orchestrator.gh_mutation` and
  `orchestrator.gh_unsupported`. Executor and reviewer rules are unchanged.
- This is not subprocess isolation: script files and stdin-fed interpreters can
  still run `gh`. Withhold write-scoped orchestrator credentials where remote
  mutations must be impossible.
- No schema/store migration. Update both providers and restart affected agents;
  accept Codex hook trust if prompted. Rollback restores the old mutation gap
  and read restrictions.

## session-workspace 0.7.0 — 2026-09-23

- Add root-scoped environment orchestrators with own-worker routing. The unbound
  root orchestrator is optional when every worker environment has its own.
- Allow command-less service shells and browser panes anywhere inside the
  project root. Command-bearing services stay inside their environment checkout.
- Add schema-v5 pane runtime overrides for mixed Claude/Codex roles. Schemas 1–4
  keep their behavior.
- Doctor gives manual browser-profile migration guidance when changing from a
  single project profile to per-session profiles. Add a shared-root template.

## session-workspace 0.6.4 — 2026-09-23

- Reviewer and scoped executor ripgrep reads require the `rg --no-config`
  prefix. Inherited configuration could enable symlink traversal or
  preprocessors.
- The restricted read grammar rejects hostname-program and compressed-search
  options. General executor in-checkout shell permissions are unchanged.

## knowledge 0.3.28 — 2026-09-19

- The docs-taxonomy scanner no longer requires decision naming or `decided`
  metadata for the exact `docs/decisions/README.md` index.
- Memory backlinks ignore links in fenced code blocks and single-backtick code
  spans, in every graph mode.
