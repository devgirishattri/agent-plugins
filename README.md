# Claude and Codex Plugins

[![validate](https://github.com/devgirishattri/agent-plugins/actions/workflows/validate.yml/badge.svg?branch=main)](https://github.com/devgirishattri/agent-plugins/actions/workflows/validate.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

This repository contains provider-specific plugins for Claude Code and Codex. The plugin implementations are intentionally separated by provider so each runtime reads only the configuration format it understands.

Start with the [usage guide](USAGE.md) for a multi-repository workspace,
worker selection, messaging, tracked review and handoffs.

## Plugins

Every plugin below ships for both providers at the same version number.

| Plugin | Version | Purpose |
|--------|---------|---------|
| `session-manager` | 2.0.2 | List local sessions and delete sessions with explicit confirmation. |
| `session-chat` | 0.25.5 | Name tmux panes, send messages and filter optional task updates |
| `session-scheduler` | 0.11.3 | Assign and review tasks, retain decisions and reserve shared resources |
| `knowledge` | 0.10.1 | Manage project docs, memory and handoffs with local search, deterministic recall, reviewed consolidation, a backlink graph and evidence checks |
| `session-workspace` | 0.35.7 | Manage tmux workers, services and Chrome DevTools, report usage and coordinate reviews |
| `chronos` | 0.2.1 | Inject fresh current date/time context with every prompt for time/day-aware agents |
| `session-walkthrough` | 0.4.2 | Guide users through changed controls with a live, clickable tour in a running app |

This table is the fifth version site, after the two plugin manifests and the two
marketplace files. Bump all five together; `scripts/validate-release.sh` fails
the release when they differ.

## Requirements

Supported platforms are macOS and Linux; `session-manager` also runs on Windows
under WSL. The scripts run on the bash 3.2 that macOS ships.

| Dependency | Needed by | Hard or optional |
|------------|-----------|------------------|
| `jq` | `session-scheduler`, `session-workspace` | Hard. Both refuse to run without it. |
| `jq` | Optional Chat updates | Reads preferences and assignment metadata. Without it the optional message goes through without filtering or duplicate detection. |
| `python3`, `tmux`, `ps` | Scheduler reservations | The helper verifies a named tmux caller. Cleanup checks reservation records with Python when present. |
| `python3`, `git` | `session-scheduler` | Python 3 validates prompt drafts and reviewed Git evidence. Verification contracts require both tools. |
| `sha256sum` or `shasum -a 256` | `session-scheduler` | Required for ordinary assignments and for reviews that verify a stored prompt checksum. |
| `node`, `python3` | `session-walkthrough` tests | Required to run the plugin suite and the live tour overlay tests (`node:test`, no packages). The tour itself runs in the browser and needs neither. |
| `python3`, `gh` | `session-workspace` PR status | Python is required; live GitHub reads additionally require authenticated `gh`. |
| `python3`, `bash`, `tmux`, `jq`, `git`, `rg` | Scheduler verification pilot | Required by the source-checkout runner; not an installed helper. |
| `jq` | `chronos` | Optional. Older Claude clients use it to recover the session ID for refreshes. Codex runs without it. |
| `curl` | `session-workspace` browser integration | Required for DevTools readiness when starting a selected managed browser from `browser` or `browsers[]` in new and existing projects. |
| `tmux` | `session-chat`, `session-workspace` | Hard. `session-chat` additionally requires that the agent itself be running inside a tmux pane, not merely that tmux be installed. |
| `tmux`, `ps` | `session-scheduler` verdicts | Review, done and block require a named tmux pane and access to its process ancestry. Notifications use `session-chat`. |
| `tmux` | `knowledge` | Optional for pane identity. Outside tmux, use the launcher's `KNOWLEDGE_PANE_NAME` for role checks. |
| `git` | `knowledge` | Hard. Store resolution and `init` both require a repository. |
| `python3` | `knowledge` search and recall | Hard. `memory-search.sh` calls it unguarded, so `/knowledge:search`, `/knowledge:recall`, and auto-recall all need it. |
| `python3` | `knowledge` v2 handoffs | Required to save or regenerate structured scope/items. Legacy v1 and plain snapshot writes retain their existing behavior. |
| `python3` | `session-manager` on Codex | Required for session listing and deletion previews, including names from `session_index.jsonl`. |
| `python3` | `session-workspace` | Used by project layout, environment and lifecycle helpers, and to start Codex panes. The usage report needs Python 3.9 or newer. |
| `python3` | `knowledge` doctor, `session-chat` message surfacing | Optional. Both degrade rather than fail. |
| `python3` | `session-chat` wakes | Reads the recipient's input line. Without it the pane is `UNKNOWN`, Chat types nothing and the request stays queued. |
| `codex` CLI | `session-manager` on Codex | Required for native deletion. Single-session deletion exits 127 if the CLI is unavailable. Bulk deletion can return 1 when planning or deletion fails. |
| GNU or BSD `date` plus a zoneinfo tree | `chronos` | Hard. It validates `AGENT_PLUGINS_TIME_ZONE` against the system zoneinfo. |

Release validation uses Ruby. On Claude, `session-manager` and `chronos` need
nothing beyond bash and the system `date`.

## Installation

### Codex

Add this repo as a Codex marketplace from GitHub:

```bash
codex plugin marketplace add https://github.com/devgirishattri/agent-plugins.git
```

Install a plugin from that marketplace:

```bash
codex plugin add <plugin-name>@girishattri-plugins
```

Review bundled hooks when Codex prompts for trust; installing or enabling a
plugin does not automatically trust its lifecycle hooks.

Upgrade the configured marketplace after new plugin versions are published:

```bash
codex plugin marketplace upgrade girishattri-plugins
```

Verify the installed version and that the intended skills, tools and hooks are
visible after upgrading. Start a new Codex session if the running session still
shows stale plugin content. Review changed hook trust separately; installation
does not grant trust. See [OpenAI's Codex plugin guide](https://learn.chatgpt.com/docs/plugins).
Check installed and enabled versions with:

```bash
codex plugin list --json
```

To upgrade all configured Git marketplaces:

```bash
codex plugin marketplace upgrade
```

For local development, add a checkout path instead:

```bash
codex plugin marketplace add /path/to/agent-plugins
```

### Claude

Add this repo as a Claude marketplace from GitHub:

```bash
claude plugin marketplace add https://github.com/devgirishattri/agent-plugins.git
```

Install a plugin from the marketplace:

```bash
claude plugin install <plugin-name>@girishattri-plugins
```

Refresh the configured marketplace, then update an installed plugin:

```bash
claude plugin marketplace update girishattri-plugins
claude plugin update <plugin-name>@girishattri-plugins
```

Repeat the second command for each installed plugin you want to update, then
run `/reload-plugins` in open Claude Code sessions to load the updated hooks,
commands, skills and MCP/LSP servers. If the new commands remain unavailable,
restart the session. Monitors require a full restart. See
[Claude reload behavior](https://code.claude.com/docs/en/plugins-reference) and
verify the installed version after updating.

Reloading plugins does not change launch-inherited environment variables such
as `SESSION_CONTEXT_HOME` or `SESSION_SCHEDULER_HOME`. Relaunch the pane after
changing those variables.

For local development, add a checkout path instead:

```bash
claude plugin marketplace add /path/to/agent-plugins
```

## Setup

What each plugin needs after installation. Variable references are in
[Session Chat Configuration](#session-chat-configuration) and
[Other Plugin Configuration](#other-plugin-configuration).

### Shared environment

Configure store paths in the launcher before starting the agent. Scheduler operations
require `SESSION_SCHEDULER_HOME`. Snapshot operations, explicit handoff verification
and tasks that attach a named snapshot require `SESSION_CONTEXT_HOME`.
The general `knowledge:doctor` health report can inspect the repository's
`.tmp/contexts` when the variable is unset.

```bash
export SESSION_CONTEXT_HOME="$HOME/.agent-context"     # knowledge context snapshots
export SESSION_SCHEDULER_HOME="$HOME/.agent-tasks"     # session-scheduler task ledger
```

Choose any paths. Set the variables in the shell that launches Claude Code or
Codex, or in your shell profile. Scripts that need them fail closed with an
explicit error when they are unset; they do not guess a path.

Start Codex with `codex --no-daemon`. Without this option, Codex can run the session
in a shared background server, which keeps the variables of the terminal that started
it. Workspace panes are not affected. Workspace
[adds this option](plugins/session-workspace/README.md#options-added-at-launch)
if the installed Codex has it. Its `-c` settings also keep Codex in the pane.

In a workspace config, include `scheduler`, `contexts` or `messages` in
`stores.pin`. Set `pin_to_session: true` on each pane group that needs the
corresponding `SESSION_SCHEDULER_HOME`, `SESSION_CONTEXT_HOME` or
`SESSION_CHAT_TARGET_MESSAGES_DIR`. The default is false. The engine reserves
these variable names and rejects overrides in `env.groups`.

### session-manager

Both providers expose two operations.

| Operation | Claude Code | Codex |
|---|---|---|
| List sessions in this project | `/session-manager:session-list` | `$session-manager:session-list` |
| Select a session for deletion | `/session-manager:session-delete` | `$session-manager:session-delete` |

Use `all` with `session-list` to include other projects. On Codex, the default
list shows active sessions. Use `--archived-only` for archived sessions or
`--archived` to include both. Listing is read-only.

For `session-delete`, supply a name or ID, or select a session from the list.
Check the full ID before confirming. Use `--all` only to delete sessions in
the current project. Both paths require a separate final confirmation.
For `--all`, review the eligible session IDs before confirming. The agent
passes the approved preview hash with `--confirmed --preview-sha256 HASH`.
Both providers use `shasum` or `sha256sum` to check the project and eligible IDs.
If the selection changes, the helper deletes nothing. Preview again and confirm the new list.

On Claude, deleting one session removes everything Claude Code keeps for it:
the transcript and any set-aside copies (`<session>.orphaned-*.jsonl`,
`<session>.jsonl.superseded-*`), subagent data, session env, debug log, file
history, legacy todos, the task list, `image-cache/`, `uploads/` and
`dev-mods/` entries, its `history.jsonl` lines, and the session's temp
directory (scratchpad, images and task output) and `cache-break-state-<session>.json`.
It checks each distinct `claude-<uid>` root under `CLAUDE_CODE_TMPDIR`,
`TMPDIR` and `/tmp` for these records. A target
reached through a symlinked directory is refused, and so is a temp root that is
a symlink or owned by another user.

On Codex, install Python 3 to read session names. Deletion requires the
native `codex` CLI on `PATH`. Native lookup tries an existing Codex daemon's
WebSocket control socket, then a temporary stdio app server that it closes after
lookup. No manual daemon startup is required; it never starts a persistent daemon.
If both native connections fail, auto mode reports a warning and falls back to local
session files and the latest names in `session_index.jsonl`; missing names display
`(untitled)`. Native metadata supplies names when available, and native-only
history has an unknown physical size until a local file is found.

Codex bulk deletion preflights native access before starting, then requires a
fresh native UUID-to-project match before each removal. Preview with
`scripts/delete-all-sessions.sh --plan [project-path]`: it separates eligible
sessions from skipped filesystem-only or conflicting records. Unavailable
native metadata or filesystem-only mode refuses the batch before deletion.
The result includes deleted, failed, and skipped counts, with UUIDs and specific
reasons for failures. Skips or failures make a confirmed batch exit nonzero.
Transcript fallback remains available for read-only listing; native deletion
continues through `codex delete --force`.

The default `SESSION_MANAGER_BACKEND=auto` allows filesystem fallback for
listing and single-session lookup. Use `filesystem` to skip the native lookup
or `native` to fail when native lookup is unavailable.

### session-walkthrough

Ask for a live tour of the changed controls in a running app. For example,
“Walk me through the new filter in the running dashboard.” To select the
skill directly, use `$session-walkthrough:session-walkthrough` on Codex or
`/session-walkthrough:session-walkthrough` on Claude Code.

One agent with browser access drives a fresh tab. A reviewer can drive
the requested demo without an extra role grant.
Prefer an existing managed demo. Start a service or browser only
when its startup is documented and authorized. Stop if a sign-in or system
prompt appears. Leave personal profiles and existing tabs alone.

Each step highlights a control and connects it to the request or a design
decision. You choose when to interact. Avoid autosaving fields and leave
saving to the user. On smaller screens, the body can scroll between the
title bar and navigation. Close removes the overlay and its saved position.
After a reload, the agent can resume a matching step on request by running
the reviewed tour again. The browser stores only a format version and the
tour and step IDs.

Ask code or progress questions in chat. “Show me the changes” gets a summary
and an offer to demonstrate. Ask separately for verification or recording.
The tour makes no recordings or uploads and registers no plugin hooks.
See the [live tour guide](plugins/session-walkthrough/skills/session-walkthrough/references/live-tour.md)
and [nine-step example](plugins/session-walkthrough/examples/live-tour/README.md).

### chronos

No setup. Its hooks inject the current time once the plugin is enabled. See
[Chronos configuration](#chronos-1) for the time zone and refresh interval.

### knowledge

Use `distill` to wrap up a session. Say “wrap up this session” or invoke
`/knowledge:distill` (Codex: `$knowledge:distill`) to prepare relevant docs,
memory, configured tickets and context as one concrete batch. After approval,
it applies the changes through existing writers and saves context last with
actual outcomes. It does not ask you to invoke each writer separately.
`reflect` proposes lessons from the current task. When two distinct
occurrences show the same mistake, it can propose a guard and a regression
check for the owning plugin.

`knowledge:explain` and `knowledge:catch-up` are retired (0.9.0) on both
providers. Ask “How does this work?” or “What changed and what did you
verify?” in chat. For uncertain evidence, see the optional
[Codex briefing guide](codex/plugins/knowledge/skills/knowledge/references/briefing.md)
or [Claude briefing guide](plugins/knowledge/skills/knowledge/references/briefing.md).
Use [Session Walkthrough](#session-walkthrough) for an interactive UI tour.
`search --explain` still explains search results.

0.8.0 retired these standalone skills on both providers. Existing snapshots,
history and memory stay in place.

| Retired skill | What to use now |
| --- | --- |
| `context-diff` | Ask to compare versions of a named snapshot. The internal `diff-context.sh` reader keeps archive support. |
| `context-search` | Use `find` in the current project. Cross-project discovery is removed. |
| `context-share` | For a requested notification use Session Chat. For an assignment use Scheduler `task-assign --context <name>` with the same store, or `--context auto` for a scheduler-owned handoff. |
| `context-verify` | Request `/knowledge:doctor --verify <name> --repository-id <id>` on Claude or `$knowledge:doctor --verify <name> --repository-id <id>` on Codex. |
| `promote` | Explicitly invoke `consolidate` and name the source. Review each diff. Any source retirement requires separate approval after verification. |

Use the project's configured stores for `find` and `doctor --verify`.
Supply an independently known repository ID for verification. `search`
accepts `--explain`. Preview a removal and confirm the target before deletion.
Stop if preview fails.

Distill uses existing, configured tracker tools; it does not ship a Jira client
or configure credentials. Missing tracker access yields drafts. It avoids
duplicate posts after ambiguous results, leaves unrelated candidates pending,
and excludes deletion, source transfers and status transitions. One batch is capped
at 10 mutations / 30,000 UTF-8 bytes of proposed diffs/payloads; larger work is
reviewed in separate batches. Approval is of exact content, not skill selection
or a tool-permission prompt. Document pre-write checks are not atomic CAS.

`remember` can capture a verified lesson or preference implicitly into the
inbox, with evidence and writer-assigned session/pane provenance. `recall` can
run bounded targeted lookups when a new topic emerges. Neither needs a hook or
repeated commands, but implicit selection is best effort. Durable memory changes
still require review.

The memory store is per repository and must be created once, from inside the
repository:

```
/knowledge:init
```

That runs a plan/apply pair: it proposes the `.gitignore` line covering the
store, then creates `.agents/memory/` with an empty `MEMORY.md` at `0700`/`0600`.
It refuses to run outside a git repository, and re-running it is a no-op. Until
a store exists, the search, recall, and remember surfaces have nothing to read.

Documentation and context commands work without a memory store. Configure
`SESSION_CONTEXT_HOME` for work on individual snapshots.

Prompt-hook recall is **off** on a fresh plugin install. Workspace enables it
by default, and its environment groups can override that. See
[recall settings](#knowledge-docs-and-memory). Standalone installs and
Workspace both leave Stop reminders off; set `KNOWLEDGE_CONSOLIDATE_NUDGE=1` in
the launch environment or the pane's environment group to request a reminder at
each eligible Stop.

A Session Chat wake carries only an ID. The prompt hook cannot use the queued
body for automatic recall. After the receiving hook surfaces a task, the agent
can look up relevant decisions. Legacy inline messages still use their bodies
for matching. If the full startup index exceeds the byte
budget, Knowledge shows a link count and lookup hint when space permits. The
complete index stays in the store.

Automatic capture uses `memory-auto-capture.sh`, requires evidence, and stays
inbox-only. The retired `KNOWLEDGE_AUTO_CAPTURE` variable governs nothing.
Claude's optional prompt Stop-hook snippet at
`plugins/knowledge/assets/capture-stop-hook.md` is an additional capture trigger;
Codex skips prompt/agent handlers. Neither provider should run a full Distill
pass on every Stop.

Capture format compatibility: 0.5 reads older inbox candidates unchanged. New
captures add writer-assigned origin fields and may include evidence; older
versions reject those fields. Before downgrading, review/consume
pending new-format candidates on 0.5, or retain a private backup and keep the
0.5 writer available. Do not edit candidate envelopes to fake compatibility
(their IDs bind content). Retained new-format dismissals also require 0.5 to
inspect/restore. A downgrade deletes no inbox or archive. Update and restart
installed plugins to activate them; changed hooks still require trust review.

`plugins/knowledge/assets/recall-snippet.md` holds a short instruction block you
can paste into `CLAUDE.md` or `AGENTS.md` so agents query the store before
substantive work.

### session-chat

Sending a message or recording a correlated reply requires a named tmux pane.
Session-chat walks the calling process's parents to identify that pane. If the
launcher supplied `SESSION_CHAT_PANE_NAME`, its value must match the pane's
name. Read-only name lookup can use the supplied name when tmux is unreachable.

A `SessionStart` hook names a pane automatically from the session's custom
title, but only when the pane has no name yet. Set or change one explicitly with:

```
/whoami <name>
```

Chat 0.23.0 binds each durable send or dispatch to the recipient's verified
tmux instance. Any role can address a uniquely named peer across sessions
on the same server. All participants should inherit the same private
`SESSION_CHAT_TARGET_MESSAGES_DIR` before launch. Each recipient retains
its own permissions. A new pane with the same name cannot drain the old work.
Relaunching a provider under the same surviving shell can preserve the pane
identity. Hold or retire outstanding work before reusing that pane.
Moving a pane to a different tmux session can change its identity. A server
restart can invalidate both bindings. Reconcile old IDs before reassigning work.

The only text the sender can type is `[chat:<id>]`. It requires a recognized
empty composer. The sender rechecks that exact wake before a single Enter.
A matching `UserPromptSubmit` or eligible `Stop` hook can deliver the queued body
even if no wake arrives. A working agent gets it after the current step, without
its input line. A pane in an unselected window can receive a wake.
Copy mode, a pane behind a zoomed pane, synchronized panes and unrecognized
layouts cannot receive a typed wake.
Treat an uncertain composer as user input. Never clear it or force submission.

When Chat cannot type, the request does not need the input line. The pane can
be any size, and a draft stays in place. On Claude, a plugin monitor announces
a request that is still queued when the agent is idle. On Codex, the sender
runs `codex queue` for the session that the recipient's last hook recorded.
A Codex session without a prompt yet still needs a readable input line.

Codex can run a session that starts with plain `codex` or `codex resume` in its
shared background server. The hooks of that session run outside its pane, so it
cannot read its messages. Start it with `codex --no-daemon` or
`codex --no-daemon resume <id>`. Workspace panes are not affected, because
Workspace starts Codex so that it runs in the pane.

A draft containing only spaces can look empty when the cursor is at Home.

A request can arrive after the recipient's `Stop` hook reads the inbox but
before the pane becomes idle. The Claude monitor announces it. On Codex, it
waits for the next `UserPromptSubmit` or `Stop` event.

Only a message that needs action wakes an agent or continues its turn. A
message sent with `--quiet`, a courtesy acknowledgement and a notice of a task
that moved on wait for the next message or prompt.

| Result | Evidence and action |
|---|---|
| `Queued` | The request is durable. The wake was blocked, or the message is quiet. Wait for the recipient hook. |
| `Unsubmitted` or `Uncertain`, exit 4 | The wake is staged or its outcome is unknown. Leave input alone. Reconcile the ID. |
| `Submitted` | The bound hook saw the exact wake prompt, or Chat saw its transcript echo with the composer clear, including during a busy turn. Check receipt separately. |
| `received` | The verified recipient hook wrote its output. Agent execution and completion remain unverified. |
| `reply` | A reply correlated to this ID. Check its author, recipient and task evidence. An acknowledgement to the assigner cannot prove reviewer receipt. |

Keep the `Message id`. For a blocked request, inspect the named pane with
`pane-health` and run the installed `delivery-status.sh ID --history`.
See [recovery for Claude](plugins/session-chat/references/delivery.md) or
[recovery for Codex](codex/plugins/session-chat/skills/send/references/delivery.md)
for uncertain output, legacy rows, holds and explicit supersession.
For a retired legacy recipient, reconcile the exact ID and sender with the
user before using `--hold-legacy RECIPIENT`. This irreversible hold allows
a replacement link without binding old work to a live pane.
If a sender retires with a wake hold, the original recipient can use
`--confirm-clear` after verifying the composer is empty. This releases only
the wake hold. It sends nothing and makes no receipt or ownership decision.
Do not resend, edit a draft, press Enter or answer a setup or trust prompt.

**Upgrade and rollback.** Pause sends and hook drains across the whole mailbox
before switching versions. Back up the private store. Move both ends together.
Older hooks can process any name-matched queue row, ignoring holds and instance
bindings. Never point them at a 0.23 mailbox. Reconcile legacy traffic before
adoption. For rollback, isolate newer records for reconciliation and restore a
consistent prior store only after checking for completed work. Keep pending
dispatch files and delivery histories out of cleanup. Both cleanup helpers
exclude queued dispatch files and unresolved managed dispatches.

New message IDs contain 16 lowercase hexadecimal characters from OS randomness.
Existing 8–16 character IDs remain readable. Failed randomness aborts sending.
The leading body envelope contains optional `[re:<id>]` then optional
`[task:<task-id>]`; later quoted tokens remain body text. Use `--task` on the
send or dispatch helper to add task association. `check-replies.sh --task ID`
shows matching associations, including multiple task replies to one request.
New replies are verified against the request's sender and recipient; legacy
rows without recipient context remain explicitly unknown. Correlation does not
establish task completion. Live hook JSON needs Python or jq to decode its
`prompt`; without either, live correlation is unavailable.

Use [optional task updates](plugins/session-workspace/README.md#optional-chat-updates)
for discretionary progress copies. Send only the task ID, change, evidence
revision and next action. Include an authorized fallback when task access is uncertain.
Keep required approvals, reviews, receipts, failures and safety reports on their existing routes.

### session-scheduler

Upgrade Chat, Scheduler and Workspace in participating panes together. Use `task-new` for
new work, `task-assign` to resume an existing task and `task-status` to inspect
it. See the workflow reference for [Codex](codex/plugins/session-scheduler/skills/task-assign/references/workflow.md)
or [Claude](plugins/session-scheduler/references/workflow.md).
Use `task-status --board` for the dashboard. The board and doctor scripts
remain available for existing automation. Select `task-contract` explicitly
to opt into pinned verification before assignment.

For a scarce suite, build, disposable database or browser, explicitly invoke
[`task-resource`](plugins/session-scheduler/skills/task-resource/SKILL.md).
Participants use one name per independent resource and share the Scheduler store.
Only a new `granted` result starts work. Keep ownership through verified cleanup.
The next waiter must claim the resource. A timeout or silence cannot transfer it.

For authorized reviewed work, an orchestrator can use this Codex skill. Claude uses the same arguments
with `/session-scheduler:task-new`.

```text
$session-scheduler:task-new "Check pagination" --stage execute --workflow example --reviewer audit --meta approval_mode=git --assign worker --prompt "Check the pagination change and verify page boundaries."
```

Use `--prompt-file PATH` for a private session-chat draft owned by the sender
(up to 65,536 bytes). Assignment keeps the draft. Creation commits first. If
delivery fails, inspect the existing ID and delivery before using `task-assign`.
Use `task-status --workflow ID` to see the status totals and any corrections
linked by `--meta fix_of=ORIGINAL_ID`. Links do not change the original status.

With `--stage execute` and a designated reviewer, the executor submits and
the independent reviewer closes. For reviewed Git, `--meta approval_mode=git`
binds ordinary approval to `REVIEW <subject> <checks>` followed by
`APPROVE <subject> <request-id> <evidence>`. The owner checks
`task-status ID --approval REQUEST SUBJECT TTL_MINUTES` using the current
request, an independently measured full commit ID or change SHA-256, and the
configured audit lifetime. Check the actual work and results before proceeding.
An assignment or receipt grants no permission to commit, push, merge or deploy.
Keep implementation and corrections in the assigned checkout. Both Chat hooks
point reviewers to `task-status ID --review-delivery BASENAME SHA256` for
the complete Scheduler packet. Use the returned request ID for the verdict,
including after an authorized owner relays an incomplete delivery.
For an unverified delivery, use the task ID and any identified sender to
reconcile the request. Withhold approval until the full evidence verifies.

Needs `jq`, `SESSION_SCHEDULER_HOME`, and **session-chat 0.17.24 or newer**
for notifications and verdict drafts. That version verifies senders and draft
owners and supports durable delivery to busy panes. Confirm the panes can
exchange messages before assigning tasks.

Scheduler 0.7.5 or later accepts a complete reviewer verdict through
`task-done <id> --note-file <own draft>` or `task-block` with the same operands.
Contracted tasks also require `--generation <N>`. Install current plugins together on
both providers. If the scheduler cannot verify the required chat version or
find the draft checker, it refuses `--note-file` before reading the file.
Inline verdicts still use the scheduler's verified actor.
The transition and verdict event commit together, then one normal-path
notification carries the complete verdict to the assigner. Task status shows
the saved artifact and delivery outcome; `pending` means unconfirmed. Do not
rerun a transition to repair notification, or send a duplicate correlated
reply. An unchanged own draft is consumed after commit unless
`SESSION_CHAT_KEEP_DRAFTS=1`. Delivery does not prove recipient observation.

You can create and query ordinary tasks outside tmux. Reviewing, completing,
or blocking a task requires the verified calling pane before any verdict is
recorded. Assignment and verdict notifications use `session-chat`.
Attaching an explicit knowledge context (`--context NAME`) additionally requires
`SESSION_CONTEXT_HOME`.
`--context auto` writes a scheduler-owned handoff under the ledger home and
needs nothing else.

Run `task-status --doctor` to check jq, tmux, the session-chat installation,
its version and ledger-home drift. For an unconfirmed delivery, check the
receiver hook, pane health and mailbox path.

`task-contract` verification (0.7.0 or later) is opt-in. Attach existing tracked
checks to a new task with a distinct reviewer, show the check list, and verify
with its exact spec digest. Assignments carry generations and bounded attempts;
completion requires source-bound executed evidence and independent reviewer
admission. Dependencies use durable admission; `inspect --fresh` and
`inspect --committed` add current-source checks for commit and release preflight.
Reconcile ambiguous outcomes explicitly before reassignment. No automatic retry
or force flag bypasses the contract. Contracted done/block with inline notes
write the ledger. With `--note-file`, they also record the verdict and attempt
to notify the eligible assigner. The coordinator can read task status.
Receipts stay in the scheduler handoff directory. Cleanup retains contracted tasks. All participating panes
and consumers need scheduler 0.7.0. Verification needs Python 3 and Git, runs
with an isolated environment, and checks the assigned actor and pinned scripts. Local
digests do not authenticate an external runner or authorize a release.

For a consequential review or recovery, the author can put the choice,
reason, evidence and result in the existing note. Contracted review stores
the exact note before dispatch, including when delivery later becomes
uncertain. Read the recorded notes with `task-status <id>` on either provider.

New scheduler IDs use `task-<epoch>-<8hex>` from OS randomness. Existing task
IDs remain valid. Creation refuses collisions among cooperating scheduler
writers under the shared task lock, then atomically publishes complete JSON.
Task cleanup on both providers keeps a surviving task’s base prompt when its ID
overlaps another task’s review or acknowledgement filename. On both providers,
apply a task or message cleanup with the digest that its preview prints. The
helper refuses a changed selection before it removes a file.
[Claude task cleanup](plugins/session-scheduler/commands/tasks-clean.md),
[Codex task cleanup](codex/plugins/session-scheduler/skills/tasks-clean/SKILL.md)

Ordinary done/block/review failures report `DIAG` JSON with separate transition,
notification and bookkeeping observations. The scheduler ships its reason
registry in `diagnostics/registry.json`.
These lines are unauthenticated: echoed input can resemble a diagnostic, and
missing output does not prove success. Inspect task status before retrying an
uncertain transition. The contract engine and other helpers do not report them yet.

### session-workspace

Workspace 0.35.1 uses [one project layout](plugins/session-workspace/README.md#quick-start).
Start with `{"project":"x"}` in `.agent-workspace/workspace.json`. Choose a
unique ID. The orchestrator and checkout `main` default to `.`. Set `orchestrator`
and `repos` to choose other directories. No mode selection is needed.

Orchestrators can [keep suitable workers](plugins/session-workspace/skills/workspace-orchestrator/SKILL.md#manage-workers)
for related corrections, verification or delivery while preserving independent review.
Unrelated tasks need fresh executors and reviewers, even on the same checkout.

In the compact layout, `workspace stop --worker NAME` acts immediately, even on a busy worker.
Versioned worker stops require `--confirmed` and check for busy workers by default.

Set [role defaults](plugins/session-workspace/README.md#model-and-effort)
for the orchestrator, executors and reviewers, or list the
[allowed models and efforts](plugins/session-workspace/README.md#allowed-models-and-efforts).
The same section covers worker visibility and caps on running agents. Add a
[lead session](plugins/session-workspace/README.md#lead-session) to have one agent
delegate to several orchestrators. Each worker or
orchestrator can override its runtime, model and effort at launch. When you leave the reviewer provider
unspecified, a Claude orchestrator prefers a Codex reviewer and a Codex
orchestrator prefers Claude. Without `models`, direct launches default to Codex.

Projects can [choose automatic Knowledge recall](plugins/session-workspace/README.md#automatic-knowledge-recall)
and [share one DevTools backend per browser](plugins/session-workspace/README.md#shared-devtools).
Both are optional. Existing files keep automatic recall at startup and on prompts,
and keep one stdio registration per configured browser.
Add `"notifications":{"routine":false,"acknowledgement":false}` to
mute optional routine copies and courtesy replies. Check the resolved
preferences in `workspace plan` and relaunch affected agents.
Run [`workspace usage`](plugins/session-workspace/README.md#workspace-usage)
for an on-demand local report. Provider counters require explicitly selected
transcripts. Unavailable measurements stay unknown.
Reviewer read-only behavior is guidance. Add [managed apps and Chrome DevTools](plugins/session-workspace/README.md#managed-services-and-chrome-devtools)
and [optional reviewed Git](plugins/session-workspace/README.md#optional-reviewed-git)
without selecting a permission mode. See the
[upgrade notes for existing projects](plugins/session-workspace/README.md#migrating-a-project)
and restart old panes.

A terminal `workspace start` now [numbers orchestrators](plugins/session-workspace/README.md#orchestrator-sessions).
It creates a new one, with its own model usage, when every existing one is in
use. Before you start after an upgrade from 0.29, follow the
[upgrade steps](plugins/session-workspace/README.md#upgrade-from-029-and-earlier).

See the [layout template](plugins/session-workspace/templates/workspace-layout.json)
and use `workspace plan --json` to check the resolved paths. Prepare the
[coordination directories](#coordination-directories) before the first launch.
Choosing a worker model does not change which account pays for that provider.

Workspace 0.27.0 retires `strict-v1` on both providers. The provider and its
selected mode, including Auto, decide file access and command approvals.
Reviewers can inspect relevant files across repositories without `read_paths`.
Workspace no longer blocks writes or shell commands by role. Keep native
sandboxing, protected branches and the project's own authorization rules.
Since 0.27.2 the plugin manifest sets no minimum Claude Code version; older
Claude Code versions are untested.

For permission setup and proposed verifier execution, read the provider's
session-workspace skill and its
[owner-reviewed verifier guidance](plugins/session-workspace/skills/session-workspace/references/verifier-capability.md).
These documents add no execution grants or sandbox exceptions.

Workflow skills use existing role and authorization boundaries; none creates an
approval ledger or changes the workspace schema.

- [`engineering-audit`](plugins/session-workspace/skills/engineering-audit/SKILL.md)
  investigates recurring mistakes and gaps in verification. It defaults to
  read-only findings. Ask for a plan or explicitly authorize a bounded fix.
  It works without a workspace configuration. See [examples](USAGE.md#engineering-audits).
- `verification-recipe` creates or maintains a project-local recipe with real
  behavior checks, isolated fixtures, retained evidence and explicit coverage
  limits. It also checks comparable timings and correctness, grades completed
  runs and artifacts (formerly `benchmark-check` and `behavioral-eval`), and
  includes bounded state checks for races, retries and late results.
- `blast-radius` reviews indirect consumers and tests the assumptions that make
  a change safe.
- `adversarial-review` adds bounded independent critique with explicit finding
  dispositions.
- `pr-status` runs one structured, read-only GitHub check for CI, review, thread
  and merge blockers. Unknown data never becomes ready.
- `design-sketch` compares a proposed design with a simpler alternative and
  identifies the observation that could settle the choice. Ask “Which interface
  fits these callers?” to select it. It works without workspace setup and can
  contribute to a configured plan review.

These workflows and the related knowledge and scheduler additions adapt ideas
from Lauren Tan’s [pstack skill collection](https://github.com/cursor/plugins/tree/0b46ec399d55f2829e88822998f53b84944837d3/pstack).

Needs tmux and `jq`. Setup is once per machine, then once per project.

Per machine, put the dispatcher on `PATH`:

```
/workspace-install
```

That copies the plugin's `templates/workspace-dispatcher.sh` to
`~/.local/bin/workspace` (override with `--target`). It is idempotent. Run it
again after a plugin update: the dispatcher lives outside the versioned plugin
cache and can otherwise go stale.

Create `.agent-workspace/workspace.json` in the repository root. The default
layout supplies store paths and grants. Use a versioned file for custom
pins, per-role grants, fixed panes or secret delivery. The installed
`workspace` command discovers this config from the current project. To support
callers that invoke `./workspace.sh`, use the optional `templates/workspace.sh`
shim. Keep project-specific behavior in the JSON config. See the
[workspace configuration](plugins/session-workspace/README.md) for the schema.

Lifecycle verbs are Claude commands (`/workspace-start`, `/workspace-stop`,
`/workspace-restart`, `/workspace-reconcile`, `/workspace-status`,
`/workspace-plan`, `/workspace-doctor`, `/workspace-install`) and matching Codex
skills.

### Secret visibility by role

Per-key recipients work in every supported `schema_version` (session-workspace
0.8.0 or later). The global role list remains an access ceiling:

| Setting | Meaning |
|---|---|
| `secrets.allow` string entry | Key is available to every globally visible role. |
| `secrets.allow` object entry | Required `key` and `roles`; key is available only to roles in both its list and the global list. Unknown fields are rejected. |
| `secrets.visible_to_roles` | Configured role names; omitted/empty means no grants. Known per-key roles outside this ceiling receive nothing. |
| `secrets.on_missing` | `warn` (default) or `fail`, applied only after filtering to keys the receiving role may see. |
| `secrets.env_file` | Optional value source; when configured it must pass the existing owner-only, mode-0600, non-symlink, project-contained, git-ignore gates. Nonempty caller environment values still take precedence. |

For example, with `master`, `executor`, and `reviewer` declared in `roles`:

```json
{
  "secrets": {
    "env_file": ".agent-workspace/secrets.env",
    "visible_to_roles": ["master", "executor", "reviewer"],
    "allow": [
      {"key": "GH_TOKEN", "roles": ["executor", "reviewer"]},
      {"key": "SECOND_READ_TOKEN", "roles": ["executor", "reviewer"]},
      {"key": "GITHUB_MCP_TOKEN", "roles": ["master"]}
    ],
    "on_missing": "fail"
  }
}
```

Master receives only `GITHUB_MCP_TOKEN`; executor and reviewer receive the
other two keys. A missing master token cannot warn or block executor delivery.
Empty per-key `roles` grants nothing. Unknown roles, duplicate per-key roles,
duplicate keys across either form (exact case-sensitive matches), invalid key
names, and missing/null object fields are validation errors. Keys must match
`^[A-Za-z_][A-Za-z0-9_]*$`. Both adapter paths use the same authorization rule;
single-key denial errors identify the rule without revealing value presence.

Plan shows `secret_keys_by_role` and per-pane `secret_keys`; doctor shows
effective key names by role and keys with no recipient. Neither prints values.
Doctor remains a workspace-wide file diagnostic: object/mixed configs check
only keys with an effective recipient and name affected roles; string-only
configs retain the legacy scan of all listed keys. File diagnostics do not
resolve caller-environment overrides. The explicit authorized `secret-value`
lookup returns a value on stdout and must not be used for reporting.

Delivery uses private single-use 0600 files passed to panes by path. Secrets are
never passed through `send-keys` or tmux metadata, and never mirrored into the
tmux session environment. This controls workspace delivery, not same-user file
access or credentials inherited through other mechanisms.

**Migration and rollback:** existing unique-key string-only configs need no
change. Upgrade both providers before adopting objects. Convert restricted
string entries to objects in the same edit that expands global visibility;
otherwise those strings intentionally grant access to the newly listed role.
Inspect plan/doctor and restart affected panes and MCP processes. No schema
version or store migration is required. Before downgrading, restore a safely
restricted legacy config; do not flatten objects to strings under a widened
global list. Previously delivered credentials remain in running processes
until those processes restart. Duplicate key rejection tightens old validation.

### Coordination directories

In the compact layout, omit `stores` to use the defaults. Workspace pins
`.tmp/messages`, `.tmp/scheduler` and `.tmp/contexts` under the project root.
All three agent roles get grants for these paths and `.agents/memory`.
The memory grant does not set `KNOWLEDGE_MEMORY_HOME`. Workspace does not
create these directories. Prepare them from the project root before first use.

```bash
(umask 077 && mkdir -p .tmp/messages .tmp/scheduler .tmp/contexts .agents/memory)
```

For [custom coordination paths](plugins/session-workspace/README.md#coordination-stores),
set `stores.base` or individual paths in `stores.overrides`. Prepare those
directories instead. Compact projects always supply grants and pins.
For schemas 1–6, keep `stores.pin`. Each role's `grants` list is optional
and defaults to empty. If you used an absolute base before Workspace 0.34.3,
[check the old store locations](plugins/session-workspace/README.md#upgrading-an-absolute-store-base)
before relaunching.

#### Message store access

With session-workspace 0.20.1 and session-chat 0.19.1 or later, executors and
reviewers can read complete file dispatches using one literal command such as
`cat '<absolute-message-path>'`. The incoming hook prints that command for a
body above `SESSION_CHAT_DISPATCH_INLINE_MAX`, with the first 200 characters.
It shows a shorter body in full.

The transport stores a separate copy. Stage long messages as data in a
private temporary file or your own `drafts/<pane-name>/` directory inside
the configured messages store. Never interpolate message text into a shell.

Use the installed dispatch helper with `--reply-to` for replies. It creates a
separate transport copy. After durable enqueue, including an uncertain wake
(exit 4), session-chat consumes eligible
unchanged own-pane drafts unless `SESSION_CHAT_KEEP_DRAFTS=1`.
Failed reads and hard transport failures retain the source. Changed or ineligible
files remain intact. Do not delete a retained draft or resend a successful
packet because cleanup kept its source.

Workspace avoids redundant directory options for stores already covered
by the pane's working directory. For other stores Claude normally receives
`permissions.additionalDirectories` through per-launch `--settings`. An
existing `--settings` argument is preserved, with `--add-dir` used for
additional stores. Codex uses `--add-dir` for additional writable stores,
including protected metadata locations. No Workspace read allowlist is
required. See [store access](plugins/session-workspace/README.md#permissions-and-shared-stores).

In versioned files, a group with `pin_to_session: true` receives the coordination
variables selected by `stores.pin`. To select `stores.memory.root` for Knowledge,
restate the same path as `KNOWLEDGE_MEMORY_HOME` in an
`env.groups` block. Nothing keeps the two in sync, so changing one alone makes
them diverge silently.

Then check the config and preview the plan before touching tmux. Both are
read-only:

```
/workspace-doctor
/workspace-plan
```

`/workspace-start` creates missing workspace resources. Adopting unmanaged
panes requires explicit confirmation. `/workspace-stop` requires confirmation
except for `stop --worker NAME` in the compact layout. With the default stop
scope, `workspace stop --confirmed` selects every configured session. Supply a
session ID to select one. `--all` or `behavior.stop_scope: all` widens the stop
to every session marked for this project. `/workspace-restart` is destructive:
it confirms its own stop phase and has no separate `--confirmed` flag. With
`behavior.stop_scope: all`, a targeted restart can stop other project-marked
sessions and start only the named one. A stop that tmux cannot confirm reports
[`[unknown]` and exits 1](plugins/session-workspace/README.md#uncertain-stop-and-status-results).
Start, reconcile and `stop --pane` also leave things as they are
[when tmux does not answer](plugins/session-workspace/README.md#when-tmux-does-not-answer).

In compact projects the orchestrator owns the objective through verification
and delivery. Use trusted project instructions in effect before the task.
Edits made during the task cannot grant permission or waive checks. Apply standing
authorization for dispatch, commit and normal work-branch push to each
covered action. A [reviewed Git target](plugins/session-workspace/README.md#optional-reviewed-git)
requires independent change evidence. Choose plan review and additional
checks as useful unless required. Verify CI against the actual delivered SHA.
Release and other sensitive operations keep their own authorization requirements.

Versioned schemas 4–6 retain their explicit dispatch, commit, push and deployment
checkpoints. The default `merge-no-ff-v1` creates a release merge even with
work alignment disabled. To promote the exact reviewed commit instead,
[opt a target into `ff-only-v1`](plugins/session-workspace/README.md#fast-forward-only-releases).
The executor advances only release after separate confirmation of the target and
both full commit IDs. A v5 executor bound to one branch may commit and push
that work branch. Coordinate any release separately in the main checkout.

### Hooks and restarts

`chronos`, `knowledge`, and `session-chat` register lifecycle hooks;
`session-manager`, `session-scheduler`, and `session-walkthrough` register none. `session-workspace`
uses `SessionStart`, `UserPromptSubmit` and `Stop` for optional reminders
and health notices. These hooks do not approve or deny operations.
`knowledge` and `session-chat` use `SessionStart`, `UserPromptSubmit`, and
`Stop` on both providers. `chronos` differs by provider: Claude registers
`UserPromptSubmit` plus a throttled `PostToolBatch` refresh, while Codex registers
only `UserPromptSubmit`, so `CHRONOS_INTERVAL_MIN` has no effect there.
`session-chat` also reads its inbox after each step of a turn, with
`PostToolBatch` on Claude and `PostToolUse` on Codex. Without a new message, this
hook prints nothing. On Claude, `session-chat` also runs one plugin monitor in
each session, and the footer shows `1 monitor`. A new session or
`/reload-plugins` starts it.

A registered hook does not turn a feature on. `knowledge`'s automatic recall and
Stop nudge are opt-in. Its SessionStart snapshot detector is automatic, but is
silent when the project has no saved snapshots.

Codex prompts for trust before running a plugin's hooks, and installing or
enabling a plugin does not grant that trust on its own. Restart the session
after installing or updating a plugin so the runtime loads the new code and
hooks.

## Session Chat Configuration

The Claude and Codex `session-chat` plugins share the same transport
configuration except for one Claude-only hook limit noted below. Export
long-lived settings in the shell that starts Claude Code or Codex, then restart
or reload the session. Command-scoped exports affect only that invocation.

### Shared variables

| Variable | Default | Purpose |
|----------|---------|---------|
| `SESSION_CHAT_VERIFY_TIMEOUT_MS` | `4000` | Maximum wait to see the complete wake before Enter. |
| `SESSION_CHAT_NOTIFICATIONS` | `{}` | Sender preferences for `send-update.sh`. Only a JSON `false` for a known optional event mutes it. The compact workspace launcher supplies this value to new agents. |
| `SESSION_CHAT_SETTLE_MS` | `300` | Pause after observing submission before releasing the wake lock. |
| `SESSION_CHAT_SUBMIT_VERIFY_MS` | `1000` | Wait for evidence of wake submission after Enter. `0` checks once. |
| `SESSION_CHAT_SUBMIT_RETRY_DELAY_MS` | `250` | Pause before the single Enter. The sender rechecks the staged wake after the delay. |
| `SESSION_CHAT_SEND_MAX_LEN` | `1024` | Single-line character limit. The complete payload also has a 9000-byte ceiling to fit hook output. Use `dispatch` for larger or multiline content. |
| `SESSION_CHAT_SEND_RETRIES` | `Legacy` | No automatic re-paste. |
| `SESSION_CHAT_RETRY_BACKOFF_MS` | `Legacy` | No retry delay. |
| `SESSION_CHAT_LOCK_TIMEOUT_MS` | Derived | Per-target send-lock wait budget. When unset, it is derived from the send budget and resets when the lock holder changes; an explicitly configured value is a hard cap. |
| `SESSION_CHAT_QUEUE_RECOVERY_GRACE_MS` | `Legacy` | New requests are eligible immediately. |
| `SESSION_CHAT_RECENT_ID_TTL_MS` | `600000` | Legacy duplicate suppression window. Managed ID history survives this window. |
| `SESSION_CHAT_DISPATCH_INLINE_MAX` | `600` | Largest dispatch body shown in full, from 256 to 8000 characters. A longer one shows its first 200 characters and the command that reads the file. |
| `SESSION_CHAT_ARCHIVE_RETENTION_DAYS` | `30` | Retention for daily searchable message-archive files. |
| `SESSION_CHAT_KEEP_DRAFTS` | `0` | Set to `1` to retain eligible own-pane drafts after durable dispatch. Otherwise, the transport checks source identity and SHA-256 before removing them. Other prompt files are retained. |
| `SESSION_CHAT_SKIP_VERIFY` | `Ignored` | Composer checks always apply. |
| `SESSION_CHAT_ALLOW_SHELL_TARGET` | `0` | Set to `1` to allow durable queueing for a shell fixture. This never permits keystrokes. |
| `SESSION_CHAT_PANE_NAME` | Unset | The engine supplies the expected pane name. A sender or verdict writer must match it to its process ancestry. Read-only name lookup can use it when tmux is unreachable. |
| `SESSION_CHAT_TARGET_MESSAGES_DIR` | `Auto-detected` | Overrides every mailbox. Supply the same absolute directory at launch for each participant. |
| `SESSION_CHAT_PRIORITY` | `normal` | Queue priority: `high` or `1` surfaces before normal messages. Prefer the `--priority` command option. |
| `SESSION_CHAT_TTL_MS` | `0` | Queue lifetime in milliseconds. `0` means no expiry. Expired rows remain available for reconciliation. Prefer the `--ttl` command option, which accepts minutes. |

### Provider-specific variables

| Variable | Provider | Default | Purpose |
|----------|----------|---------|---------|
| `CODEX_HOME` | Both, for Codex storage | `$HOME/.codex` | Locates Codex sessions and the default Codex `messages/` directory when `SESSION_CHAT_TARGET_MESSAGES_DIR` is unset. |
| `CLAUDE_HOME` | Both, for Claude storage | `$HOME/.claude` | Locates the default Claude `messages/` directory used by normal transport and cross-runtime routing when `SESSION_CHAT_TARGET_MESSAGES_DIR` is unset. |
| `SESSION_CHAT_SURFACE_MAX` | Claude only | `9000` | Combined budget for additional queued rows. Values above 9000 or invalid values use 9000 so the hook cannot acknowledge unseen rows beyond the output limit. |
| `SESSION_CHAT_REPLY_SCAN_BYTES` | Both | `4096` | Maximum prefix read from a trusted dispatch file for its leading reply envelope. An undecided envelope at the limit records no correlation. |

`HOME` supplies the standard fallback roots, and `TMPDIR` selects the parent
for private temporary and send-lock directories. The runtime supplies `TMUX`,
`TMUX_PANE`, and the provider plugin-root variables; these are integration
inputs, not session-chat user settings.

## Other Plugin Configuration

The remaining plugins expose the variables below. A `Yes` in both provider
columns means both implementations read the variable for the stated purpose;
provider-specific differences are called out explicitly.

### Knowledge (context snapshots)

`knowledge:find` searches the current repository’s README/docs, resolved memory
store, and inherited context store. It is read-only, groups results by source
with authority and lifetime labels, keeps memory's native ranking and any
degraded-query notice, supports source selection, per-source limits and JSON
output, reports partial/unavailable sources, and caps output at 64 KiB. See the command contracts for [Claude](plugins/knowledge/skills/find/SKILL.md) and
[Codex](codex/plugins/knowledge/skills/find/SKILL.md).

Structured v2 handoffs record repository scope, stable work-item IDs, reported
status, and evidence references. The context-generation workflow stages a JSON
data file for `save-context.sh --handoff --handoff-data <file>`; direct legacy
calls without data still produce v1. Doctor checks the structure, timestamp consistency, expired open work, and
recorded evidence age. Explicit `reference` evidence of the form `memory:<slug>`
also lets doctor flag missing, stale, superseded, or archived memory entries in the resolved memory
store. These are review cues; evidence remains unverified. `doctor --verify <name> --repository-id <id>`
checks local paths and commit ancestry against an explicitly bound repository;
recorded test results and external references remain unverified. See the handoff contracts for
[Claude](plugins/knowledge/skills/knowledge/references/handoffs.md) and
[Codex](codex/plugins/knowledge/skills/knowledge/references/handoffs.md).

`knowledge` reads these variables; the `SESSION_CONTEXT_*` names come from the
retired `session-context` plugin.

| Variable | Claude | Codex | Default | Purpose |
|----------|--------|-------|---------|---------|
| `SESSION_CONTEXT_HOME` | Yes | Yes | Inherited | Snapshot store root. The SessionStart banner can initialize, lock and harden a Git-root fallback. Explicit handoff verification requires the inherited store. |
| `SESSION_CONTEXT_STALE_DAYS` | Yes | Yes | `7` | Age at which `context-load` warns that a snapshot is stale. Doctor also uses it for file age and newest evidence age on in-progress/blocked handoff items; doctor accepts 0-999999 and warns/falls back to 7 for invalid values. |

Set `SESSION_CONTEXT_HOME` in the launcher before the agent starts.
Run each helper with that inherited value. Changing directories alone
does not switch stores.

### Session scheduler

| Variable | Claude | Codex | Default | Purpose |
|----------|--------|-------|---------|---------|
| `SESSION_SCHEDULER_HOME` | Yes | Yes | Required (inherited) | Shared task ledger root. Must already be present in the environment a pane/agent inherits at startup; scheduler commands and skills never export or derive it, and scripts fail closed when it is unset. |
| `SESSION_CONTEXT_HOME` | Yes | Yes | Required for explicit context (inherited) | Resolves an explicit `--context NAME` snapshot. `--context auto` uses scheduler-owned handoffs and does not require this variable. |
| `SESSION_SCHEDULER_STALE_MINUTES` | Yes | Yes | `30` | Age after which assigned or review tasks are marked `STALE`. |
| `SESSION_SCHEDULER_LOCK_TIMEOUT_SECS` | Yes | Yes | `10` | Seconds to wait for the per-task lock, a whole number of 0 or more. On timeout, the write that was waiting for the lock is not made. `task-done` can save the new status first and then time out on a later write, so check `task-status` before you retry. An invalid value falls back to `10` on Claude; Codex fails with `ERROR: invalid lock timeout`. |
| `SESSION_SCHEDULER_NOTE_MAX_BYTES` | Yes | Yes | `65536` | Maximum bytes for an own-draft verdict passed with `--note-file`; size is checked before hashing, then raw UTF-8 and NUL validation runs. |
| `SESSION_SCHEDULER_FORCE` | Yes | Yes | `0` | Set to `1` to permit otherwise illegal legacy status transitions. Prefer `--force`. Contracted tasks refuse both overrides. |
| `SESSION_CHAT_ROOT_OVERRIDE` | Yes | Yes | Unset | Development/integration override for locating the scheduler's `session-chat` dependency. |
| `SESSION_CHAT_PLUGIN_ROOT` | No | Yes | Unset | Additional Codex-only explicit locator for `session-chat`. |
| `SESSION_SCHEDULER_SKIP_VERSION_CHECK` | Yes | No | `0` | Set to `1` to bypass the Claude dispatch version check. Reading or consuming a verdict draft always requires a verified chat version. |

Scheduler storage, context
attachment, stale detection, and force behavior are shared; dependency-locator
and version-check overrides are not fully aligned.

The launcher or parent shell sets `SESSION_SCHEDULER_HOME` and
`SESSION_CONTEXT_HOME` before an agent process starts. A running agent invokes
each scheduler helper as a single literal Bash segment with the inherited values.
Direct human script use may set the variables in the parent shell first, but
generated agent instructions (skills, commands, assignment and review packets)
never combine environment setup with helper execution. Packets repeat the
absolute homes only as provenance and relaunch guidance.

Assignments, reviews and notifications use Chat and tmux. Use existing
[provider permissions and store grants](plugins/session-workspace/README.md#coordination-permissions).
Run the installed helper directly. Request narrowly scoped access only when
the provider requires it. Never bypass a denial. After an uncertain outcome
check the ledger and recipient before retrying. A failed notification after
a committed transition is partial success. Never repeat that transition or
use `--force` to repair delivery.

### Session manager and provider homes

| Variable | Claude | Codex | Default | Purpose |
|----------|--------|-------|---------|---------|
| `CODEX_HOME` | Yes | Yes | `$HOME/.codex` | Knowledge health checks can inspect Codex configuration. Codex session-manager and session-scheduler use this location for session and state data or plugin lookup. |
| `AGENT_PLUGINS_TIME_ZONE` | Yes | Yes | `Asia/Kolkata` | Validated IANA timezone used by Chronos and plugin-generated timestamps. Read by `chronos`, `session-scheduler`, and `knowledge`. `session-workspace` gives it no special handling: a project may pin it like any other value in its `workspace.json` env group, but the engine supplies no default and performs no timezone validation of its own. |

### Session workspace

| Variable | Claude | Codex | Default | Purpose |
|----------|--------|-------|---------|---------|
| `SESSION_WORKSPACE_CONFIG` | Yes | Yes | Discovered | Explicit path to the project's `.agent-workspace/workspace.json`. The bootstrap shim exports it; set it directly to drive a config outside the current project root. |
| `SESSION_WORKSPACE_PLUGIN_ROOT` | Yes | Yes | Resolved | Explicit engine root, used by the bootstrap shim and the machine-wide dispatcher when the installed plugin cannot be located by the normal search. |
| `SESSION_WORKSPACE_SOURCE_TREE_DIR` | Yes | Yes | Unset | Development override for finding sibling dependency plugins in a source checkout. |
| `SESSION_WORKSPACE_TMUX_SOCKET` | Yes | Yes | Derived at entry | Absolute tmux socket path for a workspace operation and its children. Inside tmux it must match the socket in `TMUX`. Outside tmux the default is `${TMUX_TMPDIR:-/tmp}/tmux-<uid>/default`. Set it explicitly to select a private test server. |
| `SESSION_WORKSPACE_LOCK_TIMEOUT` | Yes | Yes | `30` | Seconds to wait for the tmux lifecycle lock before giving up. |
| `SESSION_WORKSPACE_AGENT_READY_TIMEOUT` | Yes | Yes | `120` | Total seconds to wait for each targeted worker pane to become ready, including its settle window. |
| `SESSION_WORKSPACE_AGENT_READY_SETTLE_MS` | Yes | Yes | `1500` | Settle window in milliseconds for a worker's input line. A menu or missing input line restarts the window. Set to `0` to accept the first input line. |
| `SESSION_WORKSPACE_HIDDEN_SIZE` | Yes | Yes | `160x48` | Size for a hidden peer worker's tmux window, in `COLSxROWS`. Minimum 40 columns and 10 rows. Read when starting or hiding a worker. |
| `XDG_STATE_HOME` | Yes | Yes | `$HOME/.local/state` | With schema 6 peers, the engine exports the resolved state home to each pane. The engine and hook use the same `session-workspace/<project.id>/instances.json`. Configure the state home in the launcher. |
| `SESSION_WORKSPACE_STOP_GRACE_SECONDS` | Yes | Yes | `5` | Grace period given to a pane's agent to exit before `workspace-stop` escalates. |
| `SESSION_WORKSPACE_IDLE_OBSERVE` | Yes | Yes | Unset | Set to `connections` to make the browser's idle watcher count client connections instead of CDP traffic. Read when `start` arms the watcher. |
| `SESSION_WORKSPACE_IDLE_SAMPLE_SECONDS` | Yes | Yes | `30` | Seconds between idle-watcher samples, at most the idle window. Read when `start` arms the watcher. |
| `SESSION_WORKSPACE_IDLE_SECONDS_PER_MINUTE` | Yes | Yes | `60` | Length in seconds of one `idle_stop_minutes` minute. Intended for tests. |
| `SESSION_WORKSPACE_STOP_REASON` | Yes | Yes | Unset | Reason recorded for a `stop --pane`. The idle watcher sets it; leave it unset. |
| `CLAUDE_CODE_AUTO_CONNECT_IDE` | Yes | Yes | `false` in managed panes | A VS Code window accepts one Claude Code session at a time. Managed panes do not connect automatically, so they do not disconnect each other. Run `/ide` in the Claude Code pane that needs the editor. In a versioned config (schemas 1–6), set `"true"` in `env.groups.<g>.values` to opt a pane group back in. The compact layout has no `env` field. The engine also clears an inherited `CLAUDE_CODE_SSE_PORT`. |
| `SESSION_WORKSPACE_ATTACH_DRY_RUN` | Yes | Yes | `0` | Set to `1` to skip the terminal attach step. Intended for tests and automation. |

All behavior lives in the plugin engine. An adopting project contributes only a
versioned `.agent-workspace/workspace.json`. An optional `workspace.sh` shim
resolves the two locator variables and starts the engine. See
[secret delivery](#secret-visibility-by-role).

### Chronos

| Variable | Claude | Codex | Default | Purpose |
|----------|--------|-------|---------|---------|
| `CHRONOS_INTERVAL_MIN` | Yes | No | `5` | Throttle window in minutes for the Claude-only PostToolBatch refresh hook. Set `0` to refresh every batch. Each prompt gets a fresh timestamp. |

Chronos adds one `Current time` line per prompt with the weekday, local time,
zone and UTC offset. A single `date` call uses `AGENT_PLUGINS_TIME_ZONE`
(default `Asia/Kolkata`). Invalid zones emit a diagnostic without echoing
the supplied value or advancing the refresh time.

Codex is stateless and runs only on `UserPromptSubmit`. Claude also refreshes
on `PostToolBatch` after the configured interval. A registered event and
`CLAUDE_CODE_SESSION_ID` let it drain tool results without parsing them.
Older clients can supply the ID via stdin with `jq`. Without an ID, prompts
and zero-interval refreshes still work. Other batches skip the refresh.
Claude stores the last timestamp per session in an owner-only directory
under `$XDG_RUNTIME_DIR/chronos`, falling back to `$XDG_CACHE_HOME/chronos`
and then `~/.cache/chronos`.

### Knowledge (docs and memory)

The docs workflows have no docs-specific environment variables. They use the
shared `KNOWLEDGE_PANE_NAME` writer identity: session-workspace owns it for panes
it launches, and standalone callers may set it. Plugin-root values and validator
target directories are runtime or command inputs.
Memory-store surfaces honor `KNOWLEDGE_MEMORY_HOME` (explicit store target) and
`KNOWLEDGE_INBOX_RETENTION_DAYS` (capture-inbox retention, default 30).

`HOME`, `TMPDIR`, `TMUX`, `TMUX_PANE`, `PLUGIN_ROOT` and `CLAUDE_PLUGIN_ROOT`
are standard shell/runtime inputs, not plugin settings. Test-only
`KNOWLEDGE_TEST_*` fault-injection variables and shell-local variables are
omitted here.

Standalone automatic recall defaults to off. Workspace sets
`KNOWLEDGE_AUTO_RECALL=1` by default. This enables both hooks. A compact
project can add the following fields to its existing configuration.

```json
{
  "knowledge": {
    "auto_recall": "session",
    "recall_on_agent_messages": false
  }
}
```

`off` disables both automatic injections, `session` selects startup, `prompt`
selects submitted prompts and `both` selects both. Manual recall remains available.
With `prompt` or `both`, `KNOWLEDGE_RECALL_ON_AGENT_MESSAGES=false` skips
verified, complete Chat and Scheduler deliveries. The example keeps only startup
recall. Use `workspace plan` and `workspace doctor` to check the next launch.
Start fresh agent sessions after changing launch settings.

From a source checkout with tmux, run `python3 -B scripts/measure-recall.py`
to compare both providers on the same synthetic conversation. It runs the
startup hook, a question, two repeated Chat messages, a Scheduler assignment
and a question alongside an unrelated update. The output counts hook calls,
nonempty injections and UTF-8 bytes. It leaves provider tokens unknown because
the test makes no model calls.

Prompt seeds need a strong lexical field score or two distinct prompt terms.
`KNOWLEDGE_AUTO_RECALL_GRAPH` is a separate strict gate (only `1`, `yes`,
`on`, or `true`). With `KNOWLEDGE_AUTO_RECALL_GRAPH_MODE=selective` (the default),
it adds at most two active outgoing depth-one neighbours from the top two direct
seeds, only when a queried prompt term matches the text surrounding the link
(exactly or by a shared six-letter prefix). Direct hits keep their priority;
related rows identify the seed and matching link text. `KNOWLEDGE_AUTO_RECALL_GRAPH_MODE=all` restores the prior inbound/outbound
expansion and stale-node demotion. Both modes retain result and byte caps.
Invalid graph gates, invalid modes, and helper failures suppress expansion.
The filter can miss useful weak-overlap links such as “ship” versus “shipping”. See the [evaluation contract](plugins/knowledge/scripts/fixtures/README.md)
for the frozen original and independent corpora and their limitations.

The tunables below bound hook recall and implicit/optional-hook capture. The
defaults keep injected context small, so raise them deliberately.

Capture limits accept one to six decimal digits (0–999999), including leading
zeros; invalid or oversized values fall back to defaults rather than disabling
the limit. The pending/session caps are enforced for `source: auto_capture`;
manual explicit capture retains its existing behavior.

Writer exit 7 means a capture-policy refusal (missing evidence or a pending
capacity limit). `memory-remember.sh` propagates it. `memory-auto-capture.sh`
reports per-candidate refusals on stderr but exits 0; its exit status alone
does not establish that a candidate was captured.

| Variable | Claude | Codex | Default | Purpose |
|----------|--------|-------|---------|---------|
| `KNOWLEDGE_AUTO_RECALL_GRAPH_MODE` | Yes | Yes | `selective` | With graph enabled, filter outgoing links using queried-term evidence; `all` restores unfiltered expansion. Other values disable graph expansion. |
| `KNOWLEDGE_AUTO_RECALL_LIMIT` | Yes | Yes | `5` | Maximum recalled memories injected per pass. |
| `KNOWLEDGE_RECALL_ON_AGENT_MESSAGES` | Yes | Yes | `true` | Set to `false`, `off`, `no` or `0` to omit automatic prompt recall on verified agent deliveries. Other values preserve the legacy dispatch and inline routing. |
| `KNOWLEDGE_AUTO_RECALL_TERMS` | Yes | Yes | `4` | Maximum salient prompt terms queried per pass. |
| `KNOWLEDGE_AUTO_RECALL_BUDGET` | Yes | Yes | `4000` | Byte cap on the injected recall block. |
| `KNOWLEDGE_AUTO_CAPTURE_LIMIT` | Yes | Yes | `3` | Maximum candidates accepted into the capture inbox per pass. |
| `KNOWLEDGE_AUTO_CAPTURE_MAX_PENDING` | Yes | Yes | `20` | Pending inbox capacity for automatic capture; checked again under the writer lock. |
| `KNOWLEDGE_AUTO_CAPTURE_SESSION_LIMIT` | Yes | Yes | `5` | Pending automatic candidates per originating session, enforced under the writer lock. Unknown sessions share one bucket; consolidation or dismissal frees capacity. |
| `KNOWLEDGE_AUTO_CAPTURE_MAX_BYTES` | Yes | Yes | `4096` | Hard per-candidate raw-byte cap. |
| `KNOWLEDGE_CONSOLIDATE_NUDGE` | Yes | Yes | Unset (off) | Off unless set to a non-empty value other than `0`, `no`, `off`, or `false`. When on, shows the user a reminder (a Stop `systemMessage`) to review pending candidates with `/knowledge:consolidate` or `$knowledge:consolidate`. The turn ends normally. Reviewed dismissals are retained separately and do not trigger reminders. Silent on any error. |
| `KNOWLEDGE_PANE_NAME` | Yes | Yes | Auto-detected | First entry in the writer's pane-identity resolution chain, used for role detection and write provenance. Set it where tmux pane lookup is unavailable; writers fail closed with `unresolved pane identity` rather than guessing. |

## Repository Layout

```text
.claude-plugin/
  marketplace.json              # Claude marketplace metadata

.agents/
  plugins/
    marketplace.json            # Codex marketplace metadata

plugins/
  <plugin>/                     # Claude plugin implementations
    .claude-plugin/plugin.json
    commands/
    skills/
    scripts/
    agents/                     # Optional subagent definitions
    hooks/                      # Optional lifecycle hooks
    templates/                  # Optional user-copied starter files

codex/
  plugins/
    <plugin>/                   # Codex plugin implementations
      .codex-plugin/plugin.json
      skills/                   # Runtime-invocable $plugin:skill workflows
      commands/                 # Optional provider-parity reference documents
      scripts/
      hooks/                    # Optional lifecycle hooks
      templates/                # Optional user-copied starter files

scripts/
  validate-release.sh           # Pre-publish metadata and parity validation
  test-provider-files.py        # Compare files at the same path in both plugin trees
  provider-file-differences.txt # Reviewed exceptions to byte equality
  test-provider-parity.sh       # Cross-provider scheduler/context parity test
  check-commit-trailers.sh      # Rejects Co-Authored-By/Claude-Session lines

.githooks/commit-msg            # Same check for local commits (core.hooksPath)
.claude/settings.json           # Claude Code project settings: no attribution

.github/workflows/validate.yml  # CI: release validation, per-plugin smoke
                                # tests for both providers, and shellcheck
```

Git tracks two public guides in `docs/`, the [Workspace manual](docs/session_workspace_plugin_manual.md)
and the [dual-harness fleet guide](docs/dual_harness_fleet.md). Keep private
details out of both. Git ignores the local design notes, plans, trackers and
evidence in the rest of that directory.

## Provider Discovery

Claude and Codex use different marketplace roots and plugin manifests.

| Provider | Marketplace | Plugin Manifest |
|----------|-------------|-----------------|
| Claude | `.claude-plugin/marketplace.json` | `plugins/<name>/.claude-plugin/plugin.json` |
| Codex | `.agents/plugins/marketplace.json` | `codex/plugins/<name>/.codex-plugin/plugin.json` |

Codex reads `.agents/plugins/marketplace.json` and follows each entry's `source.path`, which points only to `./codex/plugins/<name>`. It does not read Claude plugin configuration. Claude reads only the Claude marketplace and manifests; it should not consume `.agents/plugins/marketplace.json` or `.codex-plugin/plugin.json`.

## Development Notes

CI checks `actionlint` and `zizmor` use upstream binaries pinned by version and
SHA-256 in `scripts/workflow-tools.json`. To reproduce either check on Linux
x86_64 or macOS ARM64 (Python 3 and ShellCheck required for actionlint):

```bash
python3 -B scripts/install-workflow-tools.py --tool actionlint --dest .tmp/workflow-tools
python3 -B scripts/install-workflow-tools.py --tool zizmor --dest .tmp/workflow-tools
python3 -B scripts/test-workflow-assurance.py --tool actionlint --bin-dir .tmp/workflow-tools
python3 -B scripts/test-workflow-assurance.py --tool zizmor --bin-dir .tmp/workflow-tools
```

Each check runs passing and faulty controls before scanning every workflow.
Zizmor runs offline with the regular persona, all severity/confidence levels,
and no configuration or suppression comments; online and stricter-persona
audits are outside this gate. Actionlint also checks embedded shell using the
installed ShellCheck; Python snippets are outside its scope. A download,
checksum, control or workflow failure fails the check. These are CI-only tools.
The native CLI job uses `.github/tools/codex/package-lock.json` with `npm ci`;
update its exact Codex dependency and lockfile together. Tool-pin updates need
review of the upstream release, asset digests and controlled-test results.
These checks do not themselves enable repository merge protection.

- Keep provider-specific manifests separate.
- Run `python3 -B scripts/test-provider-files.py` to compare files at the same
  path under `plugins/` and `codex/plugins/`. New pairs must match byte for
  byte by default. For a provider-specific difference, record the exact
  relative path once in `scripts/provider-file-differences.txt` with the
  reason. Remove the entry when the copies match or the pair goes away.
  The check rejects stale entries and missing files in mirrored directories.
- Keep Claude command behavior aligned with the corresponding Codex skills and
  any optional command references.
- Codex exposes plugin skills as invocable `$plugin:skill` workflows. Treat
  `codex/plugins/<name>/commands/*.md` as provider-parity reference documents,
  and always ship a skill twin for runtime behavior.
- Codex hooks must live at `codex/plugins/<name>/hooks/hooks.json` (a plugin-root `hooks.json` is silently ignored by the runtime). Hook commands must use the runtime-provided `PLUGIN_ROOT`; never derive a plugin root from the session cwd or pin a marketplace-cache version.
- Every hook declares what its output is for in
  `scripts/test-hook-output-contracts.py`: model context, a notice for the
  user, continuing a Stop turn, checking a tool or skill shell command, or nothing. The test runs
  each hooks.json command in both trees, bare and in scenarios that make it
  print, and checks the output against what Claude Code 2.1.357 and Codex
  0.169.0 accept for that event (`scripts/hook_contracts.py`) and against the
  declared intent. For example, a reminder meant for the user must be a
  `systemMessage`, and only a hook declared to continue the turn may print a
  Stop `decision`. A new hook without a declared intent fails the release
  check.
- Codex skills resolve scripts relative to the selected installed `SKILL.md` source. They must not rely on `CODEX_PLUGIN_ROOT`, which is not guaranteed in model-launched shell commands.
- Interactive/destructive workflows use Codex `request_user_input` when that capability is available and fall back to a direct blocking question with default-cancel semantics. Claude keeps the matching `AskUserQuestion` flow.
- Shared ideas can be documented in `docs/`, but runtime files should remain provider-local.
- Generated logs such as `firebase-debug.log` are ignored and should not be committed.
- Run `bash scripts/validate-release.sh` before publishing plugin updates, and
  `bash scripts/test-provider-parity.sh` when changing scheduler or context
  behavior on either side. CI runs both, plus every plugin's smoke tests and
  `shellcheck --severity=warning` over all `*.sh`, on push to `main` and on
  pull requests.
- CI splits those suites across parallel shard jobs (`release-checks`,
  `codex-catalog`, `plugin-manifests`, `smoke-claude-scheduler`, `smoke-claude-workspace`,
  `smoke-workspace-python`, `smoke-codex-workspace`, `smoke-plugins`, `knowledge-writes`, `knowledge-evals`,
  `macos-regressions`, `commit-trailers`). The Workspace Python tests
  run in five shards from the Claude tree. The Codex scripts are byte-identical, so
  its job runs only the shell part, the configuration tests and Codex chat delivery.
  All of them use isolated tmux servers. The macOS job checks system Bash 3.2, temporary
  paths, process cleanup, hooks and provider parity.
  `plugin-manifests` runs `claude plugin validate --strict` on every Claude
  plugin and on the marketplace, with Claude Code pinned in
  `.github/tools/claude` (2.1.357) and run from its platform package with
  install scripts off. The `validate-release` check passes
  only when every shard succeeds, and `validate-release.sh` fails if a shard is
  missing from that gate. A new push to a pull request cancels the pull
  request's older run. Runs on `main` are never cancelled.
- Run `ruby scripts/test-ci-suites.rb` to check CI coverage of test files.
  The release validator also runs this check. It follows literal test commands
  in workflow steps and shell suites, including the module selected by
  `test-knowledge.sh --suite`. When adding a new launcher, extend the check
  and test that removing the call makes the file appear in its report.
  The Knowledge runner requires one summary with at least one passing
  assertion and zero failures from each module that exits successfully.
- Commit messages must omit `Co-Authored-By` and `Claude-Session`. The `commit-trailers`
  job checks the full message of every commit added by a pull request or pushed to `main`.
  Either key at the start of a line, including an indented line, fails `validate-release`.
  Blocking a merge also depends on GitHub requiring that check. Enable the local hook
  with `git config core.hooksPath .githooks`. This replaces the clone's `.git/hooks` path.
- Review the rendered pull request description for attribution, session links and private
  project details before publishing. The commit check reads commit messages only.
  The tracked `.claude/settings.json` configures local Claude Code through
  `attribution.commit`, `attribution.pr` and `attribution.sessionUrl`.
- Write the squash message by hand. GitHub can include commit bodies and author
  trailers in a generated message. CI checks the resulting commit on `main` after merge.
- `claude plugin validate <path>` checks a single plugin or marketplace manifest
  against the Claude schema, which is a faster inner-loop check than a full
  release validation.
- `python3 -B scripts/test-session-metadata-live.py` tests session metadata with
  a disposable daemon. CI pins Codex CLI 0.169.0, uses synthetic histories,
  makes no model calls and stops its daemon.
  `python3 -B scripts/test-session-deletion-live.py` verifies preview and native
  deletion without a daemon in an isolated home, including preservation of
  another project's history. The temporary-connection deletion path is verified
  on 0.169.0.
- In this source checkout, run the isolated scheduler pilot (needs ripgrep) with
  `python3 -B scripts/verify-scheduler-workflow.py run --provider codex --output .tmp/verification/codex-run-1`
  (or `--provider claude` with a new output path). Use `check --output <same-path>`
  to compare a recorded pass with current source and artifact hashes. Evidence
  survives fixture cleanup. The plugin does not install this root helper; its
  local consistency checks do not authenticate execution or authorize release.
- `python3 -B scripts/test-scheduler-state-model.py` explores two assignment
  generations, including late and stale results.
- `python3 -B scripts/test-codex-install.py` installs all seven plugins into a
  disposable Codex home and checks skill names, duplicate wrappers, and helper
  references. It makes no model calls.
- `python3 -B scripts/plugin-evals.py` validates portable `case.json` definitions
  offline. Filter by `--plugin` or `--case`. Both `--provider` values select the same
  fixtures. The validator checks expectations and file references without
  executing scripts, calling models or grading outcomes. Use the deterministic
  suites for release checks. The shipped Codex catalog is tested with
  `python3 -B scripts/test-codex-install.py --catalog-modes`.
- `python3 -B scripts/test-engineering-audit.py` exercises the
  [audit fixtures and controls](plugins/session-workspace/evals/engineering-audit.md)
  on a disposable project. It checks scope and a reference fix without model calls.
- Follow [the plugin writing guide](shared/PLUGIN_WRITING.md) for new or changed
  procedural prose. This selectively applies ASD-STE100 clarity principles;
  it does not require dictionary compliance or certify the plugins.
  The guide covers authored result, approval, recovery, and handoff text plus
  shared technical terms. Exact helper output and protocol fields stay unchanged.
  Run `python3 -B scripts/lint-plugin-prose.py --changed-from <commit>` for
  advisory checks on changed tracked prose, or pass Markdown files explicitly
  to include new files. With no arguments it scans tracked authoring surfaces.
  `--json` emits a structured report. Style findings return exit 0; input errors
  return nonzero. The checker never edits files and is not an STE validator.
  Its deterministic controls run with `python3 -B scripts/test-plugin-prose.py`.
  Use the [comparison procedure](shared/PROSE_EVALUATION.md) to assess behavior;
  fixture validation alone does not establish a benefit from wording changes.
- Run native Claude comparisons only on explicit request with an agreed cost
  ceiling. Inspect the selected `case.yaml`, scaffold, graders and tool access in
  a disposable checkout. Check `claude plugin eval --help` for the installed
  options. Keep reports private and use `--no-publish`. Report only the checks
  that ran. Portable follow-ups and postchecks require separate evidence.
- `session-scheduler` is intentionally a file-backed ledger layered on `session-chat`; keep scheduling state out of the transport plugin.
- `session-workspace` owns tmux lifecycle, role mapping and the optional reviewed Git workflow.

### Peer orchestrators (schema 6)

Several orchestrators can share checkouts; each owns the workers it starts.
Enable role mapping and set `peers.session` to the declared root orchestrator
session. Read `workspace plan --running --json` for worker names, owners and
checkouts. `running: null` means that tmux is not installed or did not answer. A schema 6 config without `peers` retains schema 5 behavior. For
migration and rollback, stop the current sessions under their current config
before changing it. See the
[example config](codex/plugins/session-workspace/templates/workspace-peers.json) and
[commands, exit codes, migration and rollback](plugins/session-workspace/skills/session-workspace/references/environments.md#peer-orchestrators-schema-6).

### Independent workspace environments (schema v5)

Schema v5 supports independently named development/services groups for multiple
child repositories, optional local orchestrators under a root coordinator and
multiple browser profiles. Upgrade both providers before opting in. Use
`workspace start --environment web`, `workspace status --environment vue3` or
`workspace restart --environment vue3 --services`. See the
[environment contract](plugins/session-workspace/skills/session-workspace/references/environments.md)
(linked-worktree `branch` rules, pane runtimes, browser profiles, v4 merge and
rollback) and the [complete sample](codex/plugins/session-workspace/templates/workspace-multi-environment.json).

#### Root-scoped environment orchestrators

The [shared-root fixture](codex/plugins/session-workspace/scripts/fixtures/valid/shared-root-orchestrators-v5.json),
[template](codex/plugins/session-workspace/templates/workspace-shared-root.json) and its
[operating notes](codex/plugins/session-workspace/templates/workspace-shared-root.md)
put two masters at `.` with separate workers in `component-a` and `component-b`.
There is no unbound root orchestrator, so agree on who manages installation,
browser configuration and shared-store cleanup.

Session-workspace 0.12.0 removes the optional Jev integration. Before upgrading,
remove top-level `integrations`, each environment's `jev` field, and `integrations`
from `stores.pin` in schema-v5 configurations. Validation rejects these removed
fields with a migration diagnostic.
