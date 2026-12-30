# session-workspace

Config-driven tmux workspace engine. One shared engine, driven by a
project-local `.agent-workspace/workspace.json`, replaces a hand-maintained
per-project `workspace.sh` launcher script.

The Claude package declares no minimum Claude Code version. Releases are
checked on current Claude Code versions; older versions are untested. See
[Migrating a project](#migrating-a-project) for the upgrade steps.

## Quick start

Create `.agent-workspace/workspace.json` at the project root. A single
repository needs only `{"project":"x"}`. Choose a unique ID in place of `x`.
The orchestrator runs in `.` and `--checkout main` selects that same directory.
There is no mode to select. To have one agent delegate to several
orchestrators, add a [lead session](#lead-session).

Set `orchestrator` to choose a different directory. An explicit `repos` map
replaces the default `{"main":"."}`. List every checkout you want, including
`main` if you still need it. The directories must exist. For example, this
project runs its orchestrator in `control` and uses two checkouts.

```json
{
  "project": "x",
  "orchestrator": "control",
  "repos": {"web": "apps/web", "api": "../api"}
}
```

`orchestrator` defaults to `.`. Paths can be absolute or relative to the
project root, including sibling repositories. Choose a unique project ID
for each independent workspace. Project and repository IDs use lowercase
letters, digits and hyphens, starting with a letter or digit.

On a fresh checkout, create the [store directories](#coordination-stores)
before starting agents. The commands below use the default paths. Initialize
the memory index with Knowledge if needed.

```sh
(umask 077 && mkdir -p .tmp/messages .tmp/scheduler .tmp/contexts .agents/memory)
workspace plan
workspace start --no-attach
workspace start --checkout web --role executor
workspace start --checkout web --role executor
workspace start --checkout web --role reviewer --show
workspace status --json
```

A worker needs a task once it is ready. Use Session Chat for a direct
request or Session Scheduler for a tracked assignment. See the
[usage guide](../../USAGE.md#track-an-assignment).

As an orchestrator, follow [Manage workers](skills/workspace-orchestrator/SKILL.md#manage-workers)
when deciding whether to keep or retire your own workers. Use fresh executors
and reviewers for unrelated tasks, even on the same checkout. Stay within the
[configured caps](#caps).

Each unlabeled worker start creates another pane. To keep a stable name across
repeated starts, supply `--label alpha`. Check status before retrying a start
that may already have succeeded.

Replace `x-web-executor-abcdef` with your worker's name from `workspace status --json`.
In this layout, `stop --worker NAME` acts immediately without checking ownership
or whether the worker is busy. It can interrupt an active turn and leaves the
task record in place.

```sh
workspace show x-web-executor-abcdef
workspace hide x-web-executor-abcdef
workspace stop --worker x-web-executor-abcdef
```

Use `workspace stop development --confirmed` only when you intend to end the
first orchestrator's session and its workers.

The `workspace start --no-attach` line above waits for the orchestrator to
show its input line. In a new directory the agent can ask for folder trust
first. Start then reports `[not ready]`. Run `workspace start development` in
a terminal to attach and answer.

Reviewers should read wherever relevant and report findings without edits.
Executors coordinate writes when they share a checkout. Roles are guidance
in this format. Normal provider permissions remain in effect. All roles
default to Codex in the launcher. For a mixed project add a top-level field such as
`"runtimes": {"orchestrator":"codex","executor":"claude","reviewer":"codex"}`,
or list the [allowed models and efforts](#allowed-models-and-efforts).
A live project session belongs to the file that started it.
Use the same path for subsequent commands.

### Orchestrator sessions

The default layout numbers its orchestrators. The first is tmux session
`x-development-1` with pane `x-orchestrator-1`. The second is `x-development-2`
with pane `x-orchestrator-2`. The first keeps the session ID `development`.
`start`, `plan`, `status`, `stop`, `restart` and `reconcile` also accept
`development-1` for it.

Run `workspace start` or `workspace start development` in a terminal. No flag
or number is needed. In a project with a [lead](#lead-session), only the second
form opens an orchestrator. Start picks the orchestrator and attaches to it.

| Where you run it | Orchestrator that start opens |
|---|---|
| Outside tmux | The lowest-numbered one that is not running or has no client attached. If there is none, a new one with the lowest free number from 2. |
| Inside tmux | `development` if it is not running. Otherwise a new one with the lowest free number. |

**Model usage.** This is new default behaviour. A terminal start now creates a
new orchestrator each time every existing one is in use. Each orchestrator runs
its own model session. Inside tmux, start never picks a detached orchestrator,
because switching to it would detach your current session. It therefore creates
a new one whenever `development` is running. Two terminals that start at the
same time get different sessions. Start reserves the session until its client
connects. If it cannot reserve the session that it picked, it does not attach.
It leaves the session running, prints the command that attaches by name and
exits 1. If tmux does not say which orchestrators are in use, start exits 1
and creates nothing.

To reattach to a particular orchestrator, name it, for example
`workspace start development-2`. A typed `development-1` or `development-N`
starts or keeps exactly that session. If start cannot reserve it, start prints
a warning and attaches.

Automatic numbering also stays off when standard output is not a terminal, such
as in agent tool calls, scripts and CI. It stays off with `--no-attach`,
`--no-agents`, `--adopt` or `--pane`. A start without a target then means
`development`, or the lead in a project that has one. `restart development` restarts that session and picks no other.

- `workspace stop development-2 --confirmed` ends one orchestrator and its
  workers. `workspace stop development --confirmed` ends the first one and its
  workers. A stop without a target ends every configured session, including
  the numbered orchestrators and services.
- From a plain terminal, a worker start belongs to `x-orchestrator-1`. Add
  `--owner x-orchestrator-2` to give the worker to another orchestrator.
- A start of `development` or `development-N` that does not attach waits for
  each agent pane that it launched to show its input line. It prints `[ready]`
  or `[not ready]`, as a worker start does, with the same
  `SESSION_WORKSPACE_AGENT_READY_TIMEOUT` (default 120 seconds). On
  `[not ready]` it exits 1 and leaves the pane running. It does not wait for a
  pane that was already running.
- A start that attaches does not wait. You can then answer a first-run
  question, such as folder trust.
- Workspace records `started_by` for each numbered copy: the starting pane's
  name, or `user`. `plan --json` shows it in the session's `instance`. A record
  without the field counts as `user`. A start that creates the copy's session
  again records the new starter. A start that keeps the session does not. In a
  project with a [lead](#lead-session), launching the agent of a copy that was
  claimed with `--no-agents` also records the new starter. A kept agent never
  changes its starter.
- An orchestrator that was started with `--runtime`, `--model` or `--effort` has
  its choice in `instance.selection`.
- Workspace removes the record of a copy or worker only when tmux confirms that
  it is gone. A session whose own markers cannot be read, or contradict each
  other, keeps its records.

### Upgrade from 0.29 and earlier

Versions before 0.30.0 named the first orchestrator's session `x-development`
and its pane `x-orchestrator`. Upgrade both providers together.

While this project's `x-development` session is running, start exits 1 and
changes nothing for any request that would create or use the first
orchestrator. This covers `development`, `development-1`, `all`, automatic
numbering and a worker start that the first orchestrator would own. `restart`
and `reconcile --apply` refuse the same targets. A session of that name that
belongs to another project does not count. Starts of `development-2` and
higher, and of their workers, still work. The same requests are refused when
tmux does not answer whether the old session is running. `stop development`
then prints `[unknown]` and exits 1. The worker records are kept. Migrate as
follows:

1. Finish or hand off the old session's work, including its workers.
2. Run `workspace stop development --confirmed`. It ends the old session and
   the workers inside it. `workspace stop all --confirmed` also ends it, with
   every other configured session.
3. Run `workspace start development`.

- Chat messages queued for `x-orchestrator` stay under that name and are not
  moved. Address later messages to `x-orchestrator-1`.
- While the old session runs, `status` and `doctor` name it and warn that its
  workers are not listed. They also say so when tmux does not answer whether it
  runs. With `--json` the warning goes to stderr and the
  JSON fields do not change. `stop --worker` does not find those workers.
  They end with the old session. Workspace keeps the worker records. After
  the session ends, the usual stale-record cleanup removes them. Workspace
  never moves a worker record to the new name.

To downgrade, first run `workspace stop --confirmed` with 0.30.0. It ends every
configured session. An older version does not know the `-1` names. It also
drops `started_by` when it rewrites the state file.

### Lead session

A lead is one more agent session that talks to you and delegates. It opens
orchestrators and gives each one a piece of the work. Each orchestrator starts and
manages its own executors and reviewers. Add a `lead` block to the project file to
get one. The block can be empty.

```json
{
  "project": "x",
  "models": {"claude": ["opus", "fable"], "codex": ["gpt-6.3-astra"]},
  "lead": {"model": "opus", "effort": "xhigh", "max_orchestrators": 2, "max_agents": 6}
}
```

```sh
workspace start                        # opens x-lead and no orchestrator
workspace start development            # opens an orchestrator yourself
workspace restart lead
workspace stop lead --confirmed
```

- The session ID is `lead`. The tmux session and its pane are both `x-lead`. It has
  the working directory, stores and grants of the orchestrators.
- `start`, `stop`, `restart`, `plan`, `status` and `reconcile` accept `lead`.
  `doctor` has no target and reports the lead's settings and caps.
- `start lead` in a terminal attaches. A start that does not attach waits for the
  input line and prints `[ready]` or `[not ready]`.
- Stopping or restarting the lead leaves orchestrators, workers and their records
  as they are. If a pane of another agent was moved into the session `x-lead`, both
  commands refuse and name the pane. Move it back first. `stop all` ends it too.
- `start all`, `restart all`, `stop all` and `reconcile all` include the lead.
  `start all` in a terminal still attaches to `x-development-1`. `start all --no-attach`
  does not wait for the input lines, so check `workspace status` before you send work.
- A missing `lead.runtime`, `lead.model` or `lead.effort` comes from the
  orchestrator defaults. If the block selects another provider, the model
  comes from that provider: its first model in `models`, or its own default.
  The effort stays when it is one of the five levels of `efforts`.
  `peers.defaults.lead` in `workspace plan --json` shows the result.
- The lead takes its settings only from the block. `start lead --model X` is refused.

At session start the plugin tells the agent in `x-lead` that it is the lead and which
skill to read. Your `AGENTS.md` or `CLAUDE.md` does not have to describe it. On Codex,
trust the plugin's hooks first.

#### What the lead can and cannot do

| Command in the pane `x-lead` | Result |
|---|---|
| `workspace start development --no-attach` | Start picks `development` if it is not running, otherwise the lowest free number. It never gives the lead a running orchestrator, so it refuses `--adopt` here. It prints the session and the pane. |
| `workspace start development-N` | Starts or keeps exactly that orchestrator. |
| `workspace start --checkout ID --role ROLE`, also with `--owner` | Refused. The lead gives the work to an orchestrator. |
| `workspace start SESSION --pane NAME` for a worker | Refused in the same way. |

- Your own `workspace start development` never opens an orchestrator that the lead
  started. To attach to it, name it: `workspace start development-2`.
- If tmux does not record who starts an orchestrator, its agent is not started.
- The [caps](#caps) limit how many orchestrators and agents run.
- The worker refusal guards against accidents. It is not a security boundary. A program
  can clear its pane name.
- With a `lead` block, a worker start needs the name of its calling pane. If tmux does
  not answer, start refuses, also with `--owner`.
- Workspace does not create a worktree for each orchestrator and does not check that
  two of them change different files. The lead's skill tells it to keep them apart.

#### Reserved names

In a file with a `lead` block, the session ID `lead` and the pane name `x-lead` are
reserved. A service or browser that uses one of them is refused, with the field in
the message. A file without the block can use both names as before.

#### Upgrade from 0.31

Version 0.31 accepted a `lead` block but started no lead. After the upgrade, a bare
`workspace start` in such a project opens the lead and no orchestrator. Use
`workspace start development` for an orchestrator, or remove the block. Rename a
service or browser that uses a reserved name. Projects without the block do not
change. Upgrade both providers together.

To remove the lead, first run `workspace stop lead --confirmed`. Then remove the
block. Without the block, `lead` is an unknown target. `workspace stop --all --confirmed`
still ends a lead session that was left running, with every other session of the project.

To downgrade to 0.31, stop the lead first, because an older version does not know the
session. If the file uses `defaults` together with `models` or `efforts`, remove
`defaults`. Version 0.31 refuses that combination.

## Coordination stores

In the compact layout, `stores` is optional. Workspace pins the following
directories at launch and grants them to the orchestrator, executors and
reviewers. All paths below start at the project root.

| Store | Default path | Optional override |
|---|---|---|
| Chat | `.tmp/messages` | `stores.overrides.messages` |
| Scheduler | `.tmp/scheduler` | `stores.overrides.scheduler` |
| Context | `.tmp/contexts` | `stores.overrides.contexts` |

Set `stores.base` to choose a common parent for all three stores. An override
replaces the entire path for one store. Relative paths start at the project
root, including overrides. Absolute paths must stay inside the project.
Omit `stores.base` to use `.tmp`. Bases and overrides must be nonempty
paths without control characters.
Pinned stores under the base must stay inside the project even if the
store directory is a symlink.

```json
{
  "project": "x",
  "stores": {
    "base": ".state",
    "overrides": {"messages": ".private/chat"}
  }
}
```

This project uses `.private/chat`, `.state/scheduler` and `.state/contexts`.
Use separate private subdirectories without symlinks or `..` components.
Keep stores outside one another. Never use a checkout or a directory
containing source files as a store. Chat can change file permissions
throughout its directory.

Check the pane grants in `workspace plan --json`. Workspace does not create
directories or move existing data. Before changing paths, finish active work,
prepare the destination directories and restart all affected panes together.
To restore the defaults, remove `stores` and restart with the original data.

Compact projects also grant shared access to `.agents/memory`. Changing the
coordination paths leaves this grant unchanged. It does not set `KNOWLEDGE_MEMORY_HOME`.
Use a versioned project for custom pins, per-role grants or memory settings.
Schemas 1–6 require `stores.pin` and default `roles.<role>.grants` to `[]`.

### Upgrading an absolute store base

Before Workspace 0.34.3, versioned projects could prepend the project root
twice at launch. This affected absolute bases, including `${PROJECT_ROOT}/.tmp`,
for stores without an override. Compact projects normalized the base already.
Upgrading leaves existing data and running panes unchanged.

1. Compare `workspace plan --json` with the paths in running panes and their
   tmux session environments. Check `SESSION_CHAT_TARGET_MESSAGES_DIR`,
   `SESSION_SCHEDULER_HOME` and `SESSION_CONTEXT_HOME` where pinned.
2. Check both locations for outstanding tasks, undelivered messages and
   changed snapshots. Pause new work and coordinate a stop with all writers.
3. If the stores differ, back up both copies. Have the owners reconcile
   active records and conflicting IDs at the planned paths before restarting.
   Never merge or delete live stores automatically.
4. Restart affected panes together. Verify the new paths against the plan
   before resuming work. If you roll back, use the equivalent project-relative
   base to keep the same locations.

## Model and effort

To give agents a list to choose from, use
[`models` and `efforts`](#allowed-models-and-efforts). To set one value for each
role, use `defaults`. Each field is optional.
A project with no defaults continues to use each provider's own settings.
Replace the synthetic model identifiers below with models available to the
selected provider.

```json
{
  "project": "x",
  "orchestrator": "control",
  "repos": {"web": "apps/web"},
  "runtimes": {"orchestrator": "codex", "reviewer": "claude"},
  "defaults": {
    "orchestrator": {"model": "lead-v1", "effort": "high"},
    "executor": {"effort": "medium"},
    "reviewer": {"model": "review-v1"}
  }
}
```

The [orchestrator](skills/workspace-orchestrator/SKILL.md#choose-workers)
honors explicit settings and chooses remaining executor settings by task
complexity and risk. If you leave the reviewer provider unspecified, Claude
prefers a Codex reviewer and Codex prefers a Claude reviewer. The orchestrator
reports any substitution and honors a required provider.

Without `models`, this preference only guides the orchestrator. Direct launches and
`peers.defaults` in `workspace plan --json` then use Codex for every omitted runtime. You can
override launch settings for one worker.

```sh
workspace start --checkout web --role executor --model build-v1 --effort high
workspace start --checkout web --role reviewer --runtime codex --model audit-v1
workspace start --checkout web --role reviewer --effort inherit --label api
workspace status --json
```

- Each flag overrides the corresponding role default for that worker.
  Switching providers with `--runtime codex` or `--runtime claude` clears
  both implicit model and effort settings. Pass new values if needed.
  `--model inherit` and `--effort inherit` explicitly use provider defaults.
- Use plain provider identifiers. The launcher checks the argument format.
  Availability, supported effort levels and access depend on the provider.
  Runtime selection leaves the provider's authentication and billing in place.
  Inspect a failed or uncertain launch before retrying. No automatic fallback
  launches a second agent.
- Each new worker records its choices at launch. `workspace status --json`
  shows `runtime`, `model` and `effort`. `inherit` means the provider chooses.
  These are launch settings. Workspace cannot observe in-session model changes.
  A retry with the same label reuses the worker. A conflicting option fails
  and leaves the worker running. For a fresh worker, use an unused label or
  omit `--label`. The [caps](#caps) still apply.
- Changes to project defaults apply on the next launch. A running orchestrator
  keeps its session settings. Its plan and status show project configuration.
  Workspace knows the provider that a running orchestrator uses, so a reviewer
  avoids that one after you change the file. It has no record of a default
  model. After you reorder the models of the same provider, it cannot tell which
  one runs.
  The flags work in the default layout, for `start --checkout` and for the
  [start of an orchestrator](#launch-flags-of-orchestrators-and-workers).

### Allowed models and efforts

Set `models` and `efforts` to say what agents may choose. Set `workers` and
`lead` for worker visibility and caps. Every field is optional. These fields
belong to the default layout. Versioned files refuse them.

```json
{
  "project": "x",
  "models": {"claude": ["opus", "fable"], "codex": ["gpt-6.3-astra"]},
  "efforts": {
    "orchestrator": ["xhigh", "medium"],
    "reviewer": ["xhigh", "high"],
    "executor": ["medium", "high"]
  },
  "workers": {"show": false},
  "lead": {"runtime": "claude", "model": "opus", "effort": "xhigh", "max_orchestrators": 2, "max_agents": 6}
}
```

| Field | Meaning | When you leave it out |
|---|---|---|
| `models.claude`, `models.codex` | Allowed models. The first one is the provider's default. A provider that is not listed cannot start. | Any model. Each role defaults to Codex. |
| `defaults.<role>` | A default `model` or `effort` for `orchestrator`, `executor` or `reviewer`, chosen from the lists. | The first entry of each list |
| `efforts.<role>` | Allowed levels for `orchestrator`, `executor` or `reviewer`, from `low`, `medium`, `high`, `xhigh` and `max`. The first one is the default. | Any level for that role. |
| `workers.show` | `true` shows new workers in their orchestrator's window. | `false` |
| `lead.runtime`, `lead.model`, `lead.effort` | Settings of the [lead session](#lead-session). | The orchestrator defaults |
| `lead.max_orchestrators` | Most orchestrators that `<project>-lead` may have running. | No cap |
| `lead.max_agents` | Most agent panes that the project may have running. | No cap |

- A string in place of a list means one fixed value. An empty list, a repeated
  entry, an unknown key, or a model listed for both providers is an error.
- With `models`, the first provider in the file is the default for
  orchestrators and executors. A reviewer gets the listed provider that its
  own orchestrator does not use. With one listed provider, it gets that one.
- `defaults` can sit next to the lists. Use it when two roles of one provider need
  different default models. A default model selects its provider for the role. A
  value that is not listed is an error. See [the example](#change-from-runtimes-and-defaults).
- `--model` selects the provider that lists the model. `--runtime` alone uses
  that provider's first model.
- Start refuses a provider, model or effort that is not listed. It names the
  allowed values and records nothing. A field with a list also refuses
  `inherit`. A field without one accepts it.
- `workspace plan --json` shows the lists in `peers` and the resulting
  defaults in `peers.defaults`. Its reviewer entry is the choice for the first
  orchestrator.
- `lead.runtime` and the provider of `lead.model` must agree. A `lead.model`
  must be in `models` when you set that field. `lead.effort` does not have to be
  in `efforts`.

#### Launch flags of orchestrators and workers

`--runtime`, `--model` and `--effort` also work when you start an orchestrator:

```sh
workspace start development --model fable
workspace start development-2 --runtime codex --effort medium
```

- Workspace records the complete choice. `restart` uses it again, also for the
  first orchestrator in `restart all`. If the choice is no longer allowed,
  restart refuses before it stops anything.
- A plain start of the first orchestrator after a stop uses the defaults. A
  numbered copy keeps its choice until its record is removed.
- A running orchestrator keeps its settings. A start with other settings is
  refused. An orchestrator that was started with `--no-agents` has no agent yet,
  so the start that launches it checks the lists. The same applies to a recorded
  worker that `start SESSION --pane NAME` launches again.
  In a terminal, `workspace start --model fable` opens a free
  orchestrator only if it runs with these settings. Otherwise it takes the next number.
- `--show` and `--hide` override `workers.show` for one new worker. A repeated
  start with the same `--label` leaves a running worker where it is.

#### Caps

- `max_agents` counts live lead, orchestrator, executor and reviewer panes of
  the project whose agent was launched, in any tmux session. This includes a
  pane whose record was lost. Service and browser panes do not count, and
  neither does a pane that was started with `--no-agents`. The start that
  launches its agent adds one. `max_orchestrators` counts live orchestrators whose
  agent `<project>-lead` launched, and limits only that caller. If one caller opens
  an orchestrator with `--no-agents` and another launches its agent, it counts for
  the one that launched it.
- Start, `restart` and `reconcile --apply` check the caps before they change
  anything. A command that only keeps running panes passes. Restart does not
  count the panes that it stops. It holds the project lock from this check until
  the new agent is launched, so another start waits and cannot take its place.
- Above `max_agents`, an agent is refused. An agent is any caller with a
  workspace pane name, from any project. You can run the command in a terminal
  of your own. It then prints a warning and continues.
- When tmux does not answer, nobody can start, because the count is unknown.
- The caps guard against accidents. They are not a security boundary. A program
  can clear its pane name.

#### What `doctor` checks

`doctor` compares Codex models and efforts with Codex's local list,
`$CODEX_HOME/models_cache.json`, and warns about an unknown one. If that file is
missing or has another format, `doctor` says that it skipped the check. It always
skips the check for Claude Code, which has no such list. It warns when
`CLAUDE_CODE_EFFORT_LEVEL` is set in its own environment or in the tmux server's
global environment, because that variable overrides `--effort`.

#### Change from `runtimes` and `defaults`

`runtimes` and `defaults` keep working, also together with `workers` and
`lead`. The lists replace `runtimes`, so you cannot combine `runtimes` with
`models` or `efforts`. You can keep `defaults`. To change a file, replace this:

```json
{
  "project": "x",
  "runtimes": {"orchestrator": "claude", "executor": "claude", "reviewer": "codex"},
  "defaults": {
    "orchestrator": {"model": "opus", "effort": "xhigh"},
    "executor": {"model": "opus", "effort": "medium"},
    "reviewer": {"model": "gpt-6.3-astra", "effort": "xhigh"}
  }
}
```

with this:

```json
{
  "project": "x",
  "models": {"claude": ["opus"], "codex": ["gpt-6.3-astra"]},
  "efforts": {"orchestrator": ["xhigh"], "executor": ["medium"], "reviewer": ["xhigh"]}
}
```

Then add the other values that agents may choose. To keep different default models
for two roles of one provider, keep their `defaults`. Here orchestrators use
`opus` and executors use `fable`:

```json
{
  "project": "x",
  "models": {"claude": ["opus", "fable"], "codex": ["gpt-6.3-astra"]},
  "defaults": {"executor": {"model": "fable", "effort": "medium"}}
}
```

Upgrade both providers to 0.32.0 first. Check `workspace plan --json` before the next start. Running panes
keep their settings.

To downgrade to 0.30, change the file back to `runtimes` and `defaults` first.
Version 0.30 refuses a file with the new fields. It ignores an orchestrator's
recorded choice and drops it when it rewrites the state file. That orchestrator
then starts with its role defaults. Worker records do not change.

## Automatic Knowledge recall

Workspace 0.33.0 accepts an optional `knowledge` object in a compact project.
This example enables only startup recall. Choose `both` to keep the startup
index and search again on developer prompts.

```json
{
  "project": "sample",
  "knowledge": {
    "auto_recall": "session",
    "recall_on_agent_messages": false
  }
}
```

| `auto_recall` | Startup index | Prompt lookup |
|---|---|---|
| `off` | No | No |
| `session` | Yes | No |
| `prompt` | No | Yes |
| `both` or omitted | Yes | Yes |

Both fields are optional. Unknown fields, other spellings and non-boolean
message settings fail validation. Compact settings override the launching
shell and tmux for every new Claude or Codex lead, orchestrator, executor
and reviewer. An omitted mode still launches with `KNOWLEDGE_AUTO_RECALL=1`.
An omitted message setting resolves to `true`. Versioned configurations
keep their existing `env.groups.<group>.values` overrides. Outside Workspace,
Knowledge reads the inherited values and defaults automatic recall to off.
Manual `/knowledge:recall` and `$knowledge:recall` work in every mode.

By default a bare file dispatch contributes no search terms. Inline messages
contribute their body. With `recall_on_agent_messages: false` and prompt
lookup enabled, the hook skips only a complete delivery verified against a
recent, single-use Session Chat notice. Scheduler uses the same transport.
The notice binds a digest of the envelope to the recipient. It contains no
body. Notice expiry is ten minutes. Queued context stays separate from
the developer prompt. A copied header, replay after consumption, mixed
question or unknown origin remains eligible for lookup, including an
unverified file pointer. Chat still delivers the message and its receipts.

The hook requires a private inherited mailbox and a verifiable tmux pane
ancestor. Older senders, unavailable process metadata and changed envelopes
can cause an extra lookup. The check cannot distinguish an identical copy
submitted first in the same pane while its notice is pending. It conveys
no authority or approval.

Use at least Workspace 0.33.0, Knowledge 0.10.0 and Chat 0.21.0 on both providers.
Inspect `peers.knowledge` in `workspace plan --json` and `workspace doctor`.
Relaunch affected agents. Running panes retain their launch environment.
For rollback, remove the object before downgrading and relaunch. No memory,
queue or Scheduler store migration is required.

## Optional Chat updates

Use Workspace 0.34.0 and Chat 0.22.0 on the sending side. A compact project
can turn off routine copies and courtesy acknowledgements with this layout.

```json
{
  "project": "sample",
  "notifications": {"routine": false, "acknowledgement": false}
}
```

All seven keys are optional JSON booleans. Each defaults to `true`.
The example keeps `milestone`, `decision`, `blocker`, `handover` and `completion`.
Check `peers.notifications` with `workspace plan --json` or `workspace doctor`.
Unknown keys and non-booleans fail validation.

New Claude and Codex leads, orchestrators, executors and reviewers receive the
configured object as `SESSION_CHAT_NOTIFICATIONS`. The launcher sends `{}` when
the setting is absent, so an unrelated tmux setting cannot mute updates.
The preferences stay local to each agent. Versioned workspaces can supply a
JSON string through the existing `env.groups.<group>.values` setting.
Relaunch affected agents after a change. To roll back, remove the object
before downgrading and relaunch. No existing store needs conversion.

Follow the [optional Chat update instructions](../session-chat/references/optional-updates.md).
For example, with the absolute Chat plugin directory in `CHAT_ROOT`, send
one milestone to an authorized recipient.

```sh
bash "$CHAT_ROOT/scripts/send-update.sh" --event milestone --task task-1700000000-aabbccdd --evidence a10bc34 --change "Parser checks passed" --next "Review the changed files" --fallback "Check the parser only. Leave fixtures unchanged." worker
```

Use a new evidence revision when the evidence changes. The same sender,
recipient, assignment, event and evidence identify a repeat. Use the
original task ID. Add a short, authorized fallback when the recipient's
access is missing or uncertain. The helper cannot determine that access.
Without a readable assignment the update can still go through without
duplicate detection. A queued message is already accepted by the transport.
If delivery is uncertain or staged, check the receipt before any further action.

Only discretionary copies use this route. Send actionable blockers,
assignments, approval requests, reviews, required receipts, delivery failures
and safety reports on their ordinary routes. A Chat handover cannot transfer
resource ownership. Use [Scheduler reservations](../session-scheduler/skills/task-resource/SKILL.md)
for a shared resource. Resolve existing claims before reverting Scheduler.

## Workspace usage

`workspace usage` reads existing project records on demand. It writes no
ledger, dashboard, transcript or report. No migration or restart is necessary.

```sh
workspace usage
workspace usage --task task-1700000000-aabbccdd --json
workspace usage --session codex executor task-1700000000-aabbccdd ./executor.jsonl \
  --session claude reviewer task-1700000000-aabbccdd ./reviewer.jsonl
```

Use `--config PATH` to select a workspace. The default reads only granted,
pinned Chat and Scheduler stores inside the project root. A managed agent
also needs the matching inherited paths. The report skips missing or unsafe
stores. It uses bounded reads and marks incomplete or malformed ledgers.
The text report shows up to 12 task rows. Use `--json` for all rows.

The report never searches provider homes. To include provider counters,
choose a dedicated local JSONL file for each session and pass
`--session PROVIDER ROLE TASK FILE`. The provider is `codex` or `claude`.
The role is `lead`, `orchestrator`, `executor` or `reviewer`.
Use `-` for an unknown role or task, including a session spanning several
tasks. Labels come from the caller. The report checks the task ID against
the ledger and the session directory against the project root. It cannot
verify the role or split one provider session between tasks.

| Measure | Interpretation |
|---|---|
| Requests and verdicts | Each transition into review counts once. A subsequent completion or block closes that review. Replayed delivery and verdict artifacts do not add another review. These counts confer no approval. |
| Messages | Count unique outbound IDs in the retained Chat log. Live, queued and unsubmitted are initial transport states. A task column or exact review dispatch ID links a message. Older rows can lack an association. |
| Task time | Elapsed runs from first assignment to completion. An uninterrupted verification operation in a v1 contract counts as active. A block until reassignment counts as waiting. The remainder stays unknown. |
| Session time | Union recorded turn intervals. Do not add concurrent turns or add turn time to task time. The current readers cannot separate model processing from waits inside a turn. |
| Tokens | Use the latest measured [Codex cumulative usage](https://github.com/openai/codex/blob/main/codex-rs/tui/src/token_usage.rs) or distinct Claude request records. [Claude cache reads and writes](https://platform.claude.com/docs/en/build-with-claude/prompt-caching) join uncached input once. Input already includes the reported cache portions. |
| Calls | Count distinct recorded tool calls. Agent launches have a separate count. An independently metered retry counts once. Aggregate parent results and ambiguous child histories are excluded. |
| Repeated context | Count UTF-8 bytes after the first identical structured Codex developer block or Claude hook context block, using digests in memory. Compute each row and the combined total independently. These are observed bytes, with no token conversion. |

`?` in text and `null` in JSON mark unknown fields. A star marks a counter
seen in only some selected sessions. Inspect `coverage`, `partial_sessions`
and `sessions_with_counter` before comparing subtotals. `counts` covers the
task table and `observed` covers the selected sessions. Chat trims older
rows. Missing records and provider format changes can limit coverage.
The report cannot measure cost or attribute unrecorded work.

Select at most 64 files, each at most 64 MiB with 4 MiB per line and 100,000
lines. The combined limit is 250,000 records, aliases and context blocks
before deduplication. Use a single stable snapshot per session. Conflicting labels, mixed
projects, ambiguous paths and symlinks are refused. A checkout outside the
project root needs a separate report. Stop using the command to roll back.

## Managed services and Chrome DevTools

Projects can run app servers and a managed browser while keeping
worker roles advisory. Start with the [managed layout](templates/workspace-managed.json).
Adapt paths, the app command, executable and package pin to your project.
This example uses the same [DevTools MCP version](https://github.com/ChromeDevTools/chrome-devtools-mcp/releases/tag/chrome-devtools-mcp-v0.20.0)
as the [shared-root template](templates/workspace-shared-root.json).

```json
{
  "project": "x",
  "orchestrator": "control",
  "repos": {"web": "apps/web", "api": "services/api"},
  "services": {
    "web": {
      "command": ["npm", "run", "dev"],
      "port": 3000,
      "idle_stop_minutes": 30,
      "idle_activity": ["connections", "output"]
    }
  },
  "browser": {
    "repo": "web",
    "pane_name": "x-devtools",
    "port": 9222,
    "chrome_program": "google-chrome",
    "mcp_package": "chrome-devtools-mcp@0.20.0",
    "idle_stop_minutes": 30
  }
}
```

`workspace start` opens an [orchestrator](#orchestrator-sessions). Services run
in separate sessions shared by all orchestrators. Use the plan to choose a session or pane.

```sh
workspace plan --environment web --services --json
workspace start web-services --pane x-service-web --no-attach
workspace browser-config --json
workspace start web-services --pane x-devtools --no-attach
workspace status web-services --json
workspace stop web-services --pane x-devtools --confirmed
workspace stop --environment web --services --confirmed
```

- Each `services` key names one app. Its `repo` defaults to the key. Use
  different keys and the same `repo` to run several apps in one checkout.
  Commands are literal argument arrays executed in that repository. A
  `port` lets the engine check availability. To enable idle stop, set a
  port and `idle_stop_minutes` from 1 through 1440. The default activity is
  `["connections"]`. Include `"output"` to count terminal output too.
- Set `browser.repo` to join that repository's service group. Omit it for
  a project-wide browser in its own `browser` session. Use a Chrome executable
  path or program name, a unique DevTools port and an exact MCP package pin.
  The engine supplies loopback debugging arguments and the per-session
  profile. Browser idle stop measures DevTools commands.
- Both resources accept `session_id` and `pane_name`. Use lowercase letters,
  digits and embedded hyphens. The default session for a repository is
  `<repo>-services`. Default pane names are `<project>-service-<id>` for
  apps and `<project>-browser-<session>` for Chrome (`<project>-browser`
  in the default global browser session). Each session has one owner and
  at most one browser. Reserve `development`, its numbered copies and `all`.
- To manage multiple browsers use `browsers` instead of `browser`. Give
  each a different session, port and `mcp_server_name`. Pick one with
  `workspace browser-config --browser SESSION_ID --json`. Check the preview
  before using `--apply` to change client files. Starting the pane alone
  leaves those files alone.
- `workspace start --environment web --services` starts the whole group,
  including its browser. Select a single pane to avoid opening Chrome.
  `workspace start all` includes services. Use `--no-services` to skip them.

### Shared DevTools

Omit `mcp_port` to keep stdio. To opt in, add a separate loopback port to
each browser. Keep every browser session, profile and server name distinct.
Pin `chrome-devtools-mcp` to an exact version, 1.8.0 or later, for
[`--page-id-routing` and `--redact-network-headers`](https://github.com/ChromeDevTools/chrome-devtools-mcp/blob/chrome-devtools-mcp-v1.8.0/README.md#configuration).
The shared launcher rejects older pins and never retries without redaction.

```json
{
  "project": "sample",
  "browsers": [
    {"session_id": "first", "port": 9324, "mcp_port": 9424,
     "chrome_program": "google-chrome", "mcp_package": "chrome-devtools-mcp@1.8.0",
     "mcp_server_name": "first-browser"},
    {"session_id": "second", "port": 9325, "mcp_port": 9425,
     "chrome_program": "google-chrome", "mcp_package": "chrome-devtools-mcp@1.8.0",
     "mcp_server_name": "second-browser"}
  ]
}
```

Use Python 3.9+, Node compatible with the pin, and `npx`. Clients need
Streamable HTTP and local header commands. Check
[Codex configuration](https://developers.openai.com/codex/config-reference)
and [Claude MCP trust and header settings](https://code.claude.com/docs/en/mcp).
Only enable this for agents trusted to share the same browser data and tools.
Tab targeting does not isolate cookies, storage or the ability to access other tabs.

Workspace 0.34.1 enables header redaction during discovery and browser use.
DevTools masks selected sensitive network headers in results sent to clients.
Response bodies, URLs, console data and shared cookies can still expose secrets.
**Restart each running shared browser backend after upgrading.** For the
first example, run `workspace restart first --no-attach` and list pages again.

From Workspace 0.34.2, discovery publishes a new catalog only after the
temporary backend shuts down successfully. On macOS, Workspace checks an
exited child's process group with the system `libproc` library when a signal
is denied. Python versions without `os.waitid` also need `/bin/ps` to check
the child's exit. If Workspace cannot confirm cleanup, it reports the error.
Resolve the cause before retrying preparation. Upgrades retain existing catalogs.

1. Preview each registration with `workspace browser-config --browser first --json`.
   Back up the project files. Check existing registrations and any standalone
   browser plugins. Resolve conflicting entries explicitly. The command refuses
   a differing Claude entry or an unmanaged Codex table. It never disables plugins.
2. With authorization, run `workspace browser-config --browser first --apply`
   and repeat for each selected browser. On first use this runs the pinned
   package to cache its tool catalog without opening Chrome. The package may
   need a download. The generated HTTP entries reference a local header helper.
   They contain no bearer token. Keep the files local to this checkout.
3. Relaunch managed agents once to load the registrations and accept provider
   trust prompts. The first pane starts one lightweight discovery listener
   per configured endpoint. It serves the catalog while Chrome is stopped.
   A tool call then reports that the browser is offline. An occupied port
   blocks a new launch. Choose a free port and regenerate the registration.
4. Run `workspace start first --no-attach`. Check `workspace status first --json`
   for CDP and `endpoint.mcp_ready`. One browser pane owns Chrome and one
   DevTools backend. Use `list_pages` and pass the chosen `pageId` on each
   page operation. Global `select_page` is hidden. Calls run serially.
   Refresh page IDs after a restart. Verify uncertain outcomes before retrying.
5. `workspace stop first --confirmed` ends the browser and its backend.
   Discovery stays available until the last associated managed pane exits.
   Existing clients can call the tools after `workspace start first --no-attach`
   without restarting. A client launched outside Workspace before discovery
   starts can require a manual reconnect.

Each authenticated listener binds only to `127.0.0.1` and refuses browser
Origin headers. The private state under `~/.local/state/session-workspace/mcp-*`
holds the catalog, short-lived listener credentials, locks and a local socket.
The backend runs in a private working directory without project credentials.
It does not inherit client roots. Tools that use local files can therefore
have different path access. If discovery itself is lost, restart the affected
managed panes and reconnect the client. For rollback, stop the browser,
restore the prior registrations, remove `mcp_port` and restart the agents.

## Optional reviewed Git

Add this block to the project example to opt a repository into the reviewed
Git workflow. Omit the block for ordinary worker coordination.

```json
{
  "reviewed_git": {
    "targets": {
      "web": {"remote": "origin", "work_branch": "topic", "release_branch": "main"}
    },
    "gates": {"plan_review_ttl_minutes": 60, "audit_ttl_minutes": 60}
  }
}
```

The target key references one unique directory in `repos`. The plan
derives its working directory and uses `reviewed-git-v1`. Both approval windows
default to 60 minutes and accept integers from 1 to 1440.
`reviewed_git.targets.<id>.strategy` defaults to `merge-no-ff-v1`. That strategy
creates a release merge even when `align_work_after_release` is false (the
default). Only a merge target may set alignment to true to fast-forward work
to that merge afterwards.

Look for `orchestration.active` and `orchestration.advisory` in
`workspace plan --json`. The orchestrator selects a separate executor and
reviewer for the target checkout and follows the [reviewed Git guide](skills/workspace-orchestrator/references/reviewed-git.md).
Use project instructions to define authorization. For example, a project
can authorize dispatch, committing reviewed changes and normal pushes to
`origin/topic` while reserving releases for the user. The orchestrator
can then resolve findings, obtain fresh review, deliver the authorized
change and check CI on the pushed SHA without asking again.

Use trusted instructions in effect before the task. Changes made during
the task cannot expand permissions or waive checks. Honor later restrictions
and direct user decisions. Keep implementation and corrections within the
assigned checkout. The orchestrator verifies independent review and authority
before directing the executor to commit or push.

Each configured target needs an independent review of the actual change.
The plan review window applies when a plan approval is used. Choose extra
review as useful unless the project requires it. Changing the target or
reviewed work invalidates affected evidence. Neither the plan nor a verdict
authorizes a Git operation. The deployment procedure still requires explicit
user authorization and final confirmation. [Versioned orchestration](#schema-v4-reviewed-git-orchestration)
retains its existing checkpoints. Workspace hooks do not enforce these instructions.

### Fast-forward-only releases

To promote the exact reviewed commit, set `strategy` on the compact target.
The [mixed example](templates/workspace-reviewed.json) keeps the default on a second repository.

```json
{
  "project": "x",
  "repos": {"web": "apps/web"},
  "reviewed_git": {
    "targets": {
      "web": {
        "remote": "origin",
        "work_branch": "topic",
        "release_branch": "main",
        "strategy": "ff-only-v1"
      }
    }
  }
}
```

The [executor procedure](skills/workspace-orchestrator/references/lifecycle.md#deploy-with-ff-only-v1)
keeps the seven preflight gates. A release requires a separate user request.
Use a complete checkout, direct refs and one matching fetch and push destination.
The remote must track release. Its fetch rules must map branches to their
same names under `refs/remotes/<remote>/`. Local, tracking and live tips must
agree for each branch. The user confirms
the target, full release base and full work tip after seeing the outgoing range.
The executor rechecks approval and advances release with `git merge --ff-only topic`.
It pushes only release, leaves work unchanged and verifies both branches.
Equal tips mean nothing to ship. Stop on divergence, release ahead or drift,
even if file trees match. Reconcile any uncertain push before further action.

#### Migration and rollback

1. Finish or reconcile pending operations. Upgrade and load both providers
   before opting in. Older versions reject this strategy.
2. Check that release is a strict ancestor of work. An earlier release merge
   can leave release ahead. Consult the owner before changing strategy in that case.
   Never rewrite history to qualify.
3. Set the compact field above or, for schemas 4–6, set the target's required
   `deploy` object to `{"strategy":"ff-only-v1"}`. Omit
   `align_work_after_release` or set it to false. Other values and unknown
   strategies fail validation.
4. Check `orchestration.<id>` in `workspace doctor` and each target's `deploy`
   in `workspace plan --json`. Doctor reports settings without contacting Git remotes.
   Repeat affected reviews and approvals after any change.
5. To roll back, reconcile any partial release and restore the previous target
   before downgrading. Omit compact `strategy` for the default. Keep versioned
   `deploy.strategy` explicit. Configuration changes never move Git refs.

## Migrating a project

Workspace 0.27.0 retires `strict-v1` in both providers. All layouts leave tool
decisions to the model and its provider. The plugin no longer intercepts
reads, writes or shell commands, including inline commands in Claude skills.
If your project relied on those blocks, set the corresponding provider,
filesystem or repository controls before upgrading.

1. Keep the default project file unchanged. For versioned projects, retain
   `harness.enabled`, `roles` and `gates` when you use mapped roles. Remove
   `harness.profile`, `harness.mode`, pane `read_paths` and the old
   `protected_files` and `orchestrator.deny_child_chdir` guards. Old `audit`
   and `enforce` values load as advisory roles. The loader leaves files intact.
2. Check `workspace plan --json`. With a role map, `harness.advisory` is true
   and `harness.active` is false. Confirm worker names, paths and ports.
   Keep a versioned file for secret delivery or fixed layouts. Never combine
   `repos` with `schema_version`.
3. Upgrade both providers and Scheduler together. Restart existing panes to
   discard inherited mode and read settings. Review changes to trusted hooks.
   Old enforcement state prevents contracted verification until restart.
4. Use `workspace plan`, `workspace status` and `workspace doctor`. The separate
   harness commands are retired. For rollback restore the original project
   file and matching plugin versions together, then restart the panes.

## Versioned workspaces

`session-workspace` replaces hand-rolled per-project launcher scripts with one
engine and a versioned JSON config for what differs between projects: layout,
per-role grants and models, exported stores, memory topology and secrets.

Creating `.agent-workspace/workspace.json` is the whole adoption. Run verbs
through the machine-wide `workspace` dispatcher or the provider commands. A
project-local `workspace.sh` shim is an optional legacy bootstrap with no
project logic. See [The bootstrap shim](#the-bootstrap-shim).

## Lifecycle verbs

Most verbs have a Claude command and a matching Codex skill. For example,
Claude exposes `/session-workspace:workspace-doctor`. Labels use the shell
dispatcher directly. Run the shell verbs as `workspace <verb> [args...]` after
the `install` verb puts the dispatcher on your `PATH` (or
`./workspace.sh <verb>` in a project with the per-project shim; see "The two
entry points"). `workspace --contract` prints the CLI contract string both
entry points check for compatibility.

| Verb | Signature | Mutates tmux? | Purpose |
|---|---|---|---|
| `doctor` | `workspace-doctor [--config PATH] [--json]` | Never | Read-only health check: tooling versions, config validity, plugin dependency versions, pane cwds, secrets-file gates, state-dir writability, runtime resolution, coordination-base drift, session-chat helper resolution, and the [configured models and efforts](#what-doctor-checks). |
| `plan` | `workspace-plan [TARGET\|all] [--config PATH] [--json] [--running]` | Never | Deterministic dry-run: resolves and prints what `start` would do (sessions, panes, configured runtime settings, env var *names*, grants) without touching tmux or running an agent CLI. At launch, the pane can [adjust the agent options](#options-added-at-launch) to the installed CLI. `--running` adds a read-only `running` field per pane, the only form that reads tmux. It is [`null` when tmux is not installed or did not answer](#when-tmux-does-not-answer). |
| `start` | `workspace-start [TARGET\|all] [--config PATH] [--no-agents] [--no-services] [--no-attach] [--adopt --confirmed]`<br>`workspace-start SESSION --pane NAME [--pane NAME...] [--config PATH] [--no-attach]`<br>`workspace-start SESSION-N [--no-attach]`<br>`workspace-start --checkout ID --role executor\|reviewer [--label L] [--show] [--owner PANE] [--config PATH] [--no-attach]` | Yes | Creates only what is missing and leaves healthy managed panes alone. In the default layout, each worker start without a label creates a new pane. Workers and orchestrators also accept [`--runtime`, `--model` and `--effort`](#model-and-effort), and workers accept `--hide`. With `lead`, start applies the [caps](#caps). `--pane` starts only the named service panes or `launch: "on_demand"` workers (a full start leaves those down); see "Single service panes on demand" and "On-demand workers". Schema 6 with `peers`: `SESSION-N` (N 2-999, the user only) starts an extra orchestrator copy, and `--checkout` starts a worker owned by the calling orchestrator (`--owner` is for the user). In versioned files, `start` and `start all` never start copies. See "Peer orchestrators". In the default layout, a terminal start [numbers orchestrators](#orchestrator-sessions). |
| `status` | `workspace-status [TARGET\|all] [--config PATH] [--json] [--pane NAME...]` | Never | Reports session/pane/role/runtime/model/effort/cwd/process/health/running for every planned pane, one CDP health line per browser, and each idle-stop pane's watcher and last stop. A failed tmux listing gives [`unknown`](#uncertain-stop-and-status-results). |
| `restart` | `workspace-restart [TARGET\|all] [--config PATH] [--no-save] [--no-agents] [--no-services] [--no-attach]` | Yes | Check the effective stop and start sets. With `behavior.stop_scope: all` a named restart can stop all project sessions and restart just the named one. In the default layout an orchestrator starts again with its [recorded choice](#launch-flags-of-orchestrators-and-workers). |
| `reconcile` | `workspace-reconcile [TARGET\|all] [--config PATH] [--apply] [--adopt --confirmed]` | Only with `--apply` | Dry-run by default; `--apply` repairs missing/misnamed managed resources without respawning healthy panes. Use `--adopt --confirmed` to preview adoption, then add `--apply` to perform it; `start --adopt --confirmed` is the direct lifecycle alternative. |
| `stop` | `workspace-stop [TARGET\|all] [--config PATH] [--no-save] --confirmed [--all]`<br>`workspace-stop SESSION --pane NAME [--pane NAME...] [--config PATH] --confirmed [--force]`<br>`workspace-stop --worker NAME [--config PATH] [--confirmed] [--force]` | Yes | Kills only tmux sessions carrying this project's managed marker. Requires `--confirmed` except for the default layout’s immediate `--worker NAME` stop. `--pane` closes only the named service panes or on-demand workers. Closing the last pane ends the tmux session. In versioned projects a busy worker stays running unless `--force` is given. `--worker NAME` closes one worker and removes its registry record. Stopping an orchestrator session ends its workers. An unconfirmed result is [`[unknown]`](#uncertain-stop-and-status-results), exit 1. |
| `show` | `workspace-show NAME [--config PATH]` | Yes | Joins a running worker to its orchestrator’s window. In versioned schema 6 only the owner or user can do this. Idempotent. See "Peer orchestrators". |
| `hide` | `workspace-hide NAME [--config PATH]` | Yes | Default layouts and versioned peers. Moves a worker pane out into a window of its own in the owner's tmux session, sized by `SESSION_WORKSPACE_HIDDEN_SIZE`. Idempotent. |
| `install` | `workspace-install [--target PATH] [--dry-run]` | Never (no tmux, no config) | Installs `templates/workspace-dispatcher.sh` to `~/.local/bin/workspace` so `workspace <verb>` works machine-wide. Idempotent, so it also refreshes that copy: an identical executable target reports `already current`, and an identical non-executable one is chmod-repaired. Backs up a differing target to `<target>.bak` before replacing it, verifies that the result answers `--contract`, reports PATH membership, and prints (never writes) the `alias ws=workspace` line. |
| `browser-config` | `workspace-browser-config [--browser SESSION_ID] [--config PATH] [--provider codex\|claude\|all] [--apply] [--json]` | Never | Derives project-scoped Codex and Claude MCP entries from `browser`. Dry-run by default; `--apply` writes and backs up project config files, but never touches tmux, and refuses conflicting unmanaged entries. |
| `label` | `workspace label ENVIRONMENT [LABEL\|--clear] [--config PATH] [--json]` | Never (state file only) | Schema 5, and schema 6 without `peers`. Shows or sets the label of an environment's unnamed executor/reviewer panes, which are named `<project.id>-<environment>-<executor\|reviewer>[-<label>]`. Refuses while one of those workers runs, and refuses a label whose names the config would not accept. Refused under `peers`: give the label with `start --checkout ... --label`. See "Worker names". |

`TARGET` is a `sessions[].id` from the config, or `all` (the default).
`--json` output on `plan`/`status`/`doctor` is produced from the same
computation as the human-readable form, so the two can never disagree.

`stop` also sends `Ctrl-C` to every managed, non-idle pane and waits
`SESSION_WORKSPACE_STOP_GRACE_SECONDS` (default `5`) before force-killing the
session, so an in-flight agent/service gets a chance to shut down cleanly.

### Uncertain stop and status results

These rules apply to every layout.

- `stop` prints `[stopped]` or `[killed]` only after tmux confirms that the pane
  or session is gone.
- `stop` prints `[absent]` only when tmux answered without the pane or session,
  or reported that no server is running.
- After a failed kill, only a listing of the whole tmux server can confirm that
  a pane is gone, because the pane can move to another session.
- Otherwise `stop` prints `[unknown]` with the reason and exits 1. It keeps the
  worker records. It never retries a kill. Run `workspace status` against the
  same tmux server before you decide to retry.
- `status` reports `health: "unknown"` for rows whose tmux listing failed, in
  text and JSON. It still exits 0. Do not read `unknown` as not running.

### When tmux does not answer

A lookup that fails is not an answer. Workspace does not read it as absent, free
or not running. These rules apply to every layout unless a line says otherwise.
Each refusal says that tmux did not answer. Run the command again when it does.

- `start` and `reconcile --apply` exit 1 and change nothing when tmux does not
  say which sessions belong to the project (default layout and schema 6 with
  `peers`).
- `reconcile` exits 1 when it cannot tell whether a numbered copy runs (same
  layouts).
- A default-layout start exits 1 and starts nothing when it cannot read which
  pane runs it. Set `--owner` to start a worker without that lookup. A project with a
  `lead` block always needs it.
- `restart` in the default layout exits 1 and stops nothing when tmux does not say
  which agents run.
- `stop` and `restart` of an orchestrator session in the default layout refuse and
  change nothing if that tmux session holds a named pane that is not its own. Its own
  panes are this project's orchestrator, the workers recorded for it, and a worker
  without a record that it started. The message names the other panes. Move each one
  back. For a worker without a record it also gives a command that closes it.
  `stop all` still ends everything.
- `stop development` also stops nothing when tmux does not answer about the session
  from before 0.30.0.
- `restart` refuses before the stop if a browser needs `curl` and it is missing. In the
  default layout and in schema versions 5 and 6 it also looks at each occupied service
  port. A program on the terminal of a pane that will end is no reason to refuse. A
  program on another terminal is. If the holder has no terminal or cannot be found out,
  restart goes on with a warning when the service pane is live, and refuses when it is
  not. A container runtime holds ports in this way. The start still refuses if the port
  is held after the stop. Then the session stays down until the port is free.
- `start` and `reconcile --apply` do not touch or adopt a session whose markers
  they cannot read. They do not start, restart or take over a pane when its
  listing, markers or command cannot be read. They report the failure and exit 1.
- A worker start that fails closes the pane or window that it made only when
  tmux confirms that the pane has no marker. If the agent was launched, the
  worker record stays until tmux confirms that the pane is gone. Start then
  prints the ID of the pane that it left open, and exits 1.
- Under `peers`, `start`, `stop`, `restart`, `reconcile --apply`, `show` and
  `hide` exit 1 and change nothing when they cannot read which pane runs them
  (versioned schema 6). A pane without a marker is still the user.
- `show` and `hide` print `[unknown]` and exit 1 when they cannot tell whether
  the worker runs.
- `label` exits 1 and keeps the label when tmux does not list the panes. That no
  server runs is an answer.
- In versioned configs, `stop --pane` and `stop --worker` can report `[busy]`
  when tmux cannot read a worker's screen or the pane disappears during the
  check. Both can give the same message, `tmux did not answer, so it is unknown
  whether a turn is running`. Check `workspace status --json` before any retry.
  If the status is uncertain, orchestrators must leave the worker alone.
- `plan --running` gives `running: null` when tmux is not installed or did not
  answer. `false` means that tmux answered without the running pane, or that no
  server runs.

### Single service panes on demand (`--pane`)

`workspace start SESSION --pane NAME` (repeatable) starts only the named
service panes of one session, such as the debug browser or one dev server. A
session that is not running is created with only those panes; their declared
commands run as in a full start. Panes already running are `[kept]`. A later
full `workspace start SESSION` adds the other panes and keeps the running ones.
`workspace stop SESSION --pane NAME --confirmed` sends `Ctrl-C`, waits the
grace period and closes the pane. Siblings keep running. Closing the last pane
ends the tmux session. Stopping the browser pane releases its port claim.

- **Selection.** `NAME` is a pane name, or the part after `<project.id>-`
  (`--pane browser` selects `example-browser`). Only role `service` panes and
  executor/reviewer panes marked `launch: "on_demand"` (see "On-demand
  workers") can be selected; other agent panes are refused. `--pane` needs one
  explicit session, never attaches, and is refused together with `--no-agents`,
  `--no-services`, `--adopt` (start) or `--all`, `--no-save` (stop). A subset
  start builds no `split_tree` layout and neither restores nor saves
  `retain_layout`, so it never overwrites the saved layout.
- **Port safety.** `start --pane` refuses to launch a dev-server pane (`port`
  plus `command`) when another process holds the port, and names the holder:
  `service port occupied before launch:
  3001 (web) is held by pid 4242 (node); nothing was started for it.` A pane
  this project already runs on that port is kept. The holder is found with
  `lsof`, or on Linux from `/proc`; a holder this user cannot inspect is
  reported with the `lsof` command to run. Full-session starts keep their
  schema-v5 check.
- **Idle stop.** A service pane with `idle_stop_minutes` (off by default) gets
  a watcher when it starts, reported as `[idle-stop] ... armed (watcher pid
  N)`. The watcher needs `python3` and samples the pane's port every 30 seconds.
  For a dev server, idle means no inbound connection to its `port` (an open HMR
  or keep-alive connection is use; on Linux, so is a connection the server
  closed in the last 60 seconds). For the browser pane, idle means no CDP
  commands to `127.0.0.1:<browser.port>` (see "Browser idleness"). After the
  whole window it runs `workspace stop SESSION --pane NAME` and records why, for
  example `idle: no CDP commands to 127.0.0.1:9326 for 30 minutes`. The watcher
  exits when its pane closes for any other reason, and an older watcher never
  stops a restarted pane. A host where connections cannot be counted (no `/proc`
  socket table and no `lsof`) never stops a pane for idleness.
- **Pane output (`idle_activity`).** A dev server that closes every connection
  after its response (such as `php artisan serve`) can look idle during steady
  use and be stopped mid-use. On Linux the watcher also counts the `TIME_WAIT`
  socket each such request leaves for 60 seconds, so any short connection that
  repeats at least once a minute (a health-check poller, too) keeps the pane up.
  macOS gives no reliable view of those, so set
  `"idle_activity": ["connections", "output"]`: new pane output since the
  previous sample, such as a request log line, then also counts as use. The
  watcher compares tmux's history size and a hash of the pane's last lines.
  Output from before the watcher armed does not count, and a sample at which the
  pane was resized only takes a new baseline. `status` shows `observing
  connections+output`, and the stop reason names both signals: `idle: no
  inbound connections to port 8000 and no new pane output for 30 minutes`.
  Output is opt-in because any periodic output (a file watcher's rebuild line, a
  health-check log, a ticking clock) keeps the pane up. `["output"]` alone
  ignores connections. It is refused on the browser pane, where Chrome writes to
  its pane on its own.
- **Run record.** Each selected pane has a record at
  `${XDG_STATE_HOME:-$HOME/.local/state}/session-workspace/<project.id>/panes/<pane>.json`
  with the watcher state, last activity, and last stop and its reason. The
  watcher and `workspace stop --pane` change it under one lock
  (`<pane>.json.lock`), and a watcher that finds a stop recorded for its pane
  exits without writing. `workspace status SESSION --pane NAME` shows it as
  `idle stop:` and `last stop:` lines.
- **Browser health line.** `workspace status` prints one line per browser pane
  before the per-session detail: `browser: example-browser
  http://127.0.0.1:9326 — up (Chrome/131.0)  cdp_clients=1`, or `down` with the
  `--pane` start command to run. Check it before a browser smoke.
- **Browser idleness and chrome-devtools.** chrome-devtools-mcp holds one
  DevTools websocket open for its whole MCP session and pings it, so an open
  connection alone is not use. A sample counts as use when the bytes received
  from clients on open connections since the previous sample exceed 32 bytes plus
  one byte per second. The bytes come from Linux `sock_diag` (the source of
  `ss -ti`) or macOS `nettop`. chrome-devtools-mcp reconnects on its next call
  after `workspace start SESSION --pane browser`, so the master does not
  restart. Where per-socket bytes cannot be read, the browser falls back to
  counting connections, and an open chrome-devtools connection then keeps it up;
  `status` shows `observing traffic` or `observing connections`.

### On-demand workers (`launch: "on_demand"`)

With a versioned role map (schemas 2–6, `harness.enabled: true`), an executor
or reviewer pane can be marked `"launch": "on_demand"`. A full `workspace
start` or `reconcile --apply` then leaves it down and reports `[on-demand] ...
not started (launch on_demand); start it with: workspace start development
--pane example-web-executor`. A running one is kept. The orchestrator starts
its fixed on-demand workers with `--pane` as needed. An idle executor may still
be needed for an authorized push. Before retiring a worker, follow
[Manage workers](skills/workspace-orchestrator/SKILL.md#manage-workers).

```bash
workspace start development --pane web-executor
workspace stop development --pane web-executor --confirmed
```

- **Ready means ready to take a message.** `start --pane` for a worker reports
  `[ready]` only after the agent's input line (Codex's `›`, Claude Code's `❯`)
  appears on every check for a settle window, so a `session-chat` send right
  after it is not typed into a booting agent or a first-run choice. The window
  is `SESSION_WORKSPACE_AGENT_READY_SETTLE_MS` milliseconds (default `1500`;
  `0` accepts the first input line). A numbered choice on that line, or a screen
  without an input line, restarts the window, so an input line that a first-run
  choice replaces a moment later (Codex's hook review or folder trust) is not
  reported ready. The window counts inside `SESSION_WORKSPACE_AGENT_READY_TIMEOUT`
  seconds (default 120), so a shorter timeout never reports ready. An ordinary
  start takes about the settle window longer. A worker that misses the timeout is
  reported as `[not ready] ... the pane is left running`, and the start exits
  non-zero.
- **Closed only when idle.** `stop --pane` for a worker first checks that it is
  idle. It leaves the worker running, reports `[busy] ... left running:
  <reasons>` and exits 1 when a scheduler task assigned to it is still
  `assigned`, a task it reviews is in `review`, its session-chat inbox queue
  holds unread messages (the plan's messages store and both providers' default
  inboxes), its screen shows a running turn (`esc to interrupt` or the live
  status row), or Workspace cannot confirm idle input for a live worker.
  A draft, a setup or trust prompt, a failed cursor query, tmux copy mode,
  a zoomed sibling or a pane narrower than 26 columns can prevent confirmation.
  Leave drafts and choices to the user. Only the user may override the busy
  check with `--force`. Orchestrators must never use it. After a pane stops,
  Workspace restores the session's standard layout.
- **Where it applies.** Only the mapped executor and reviewer roles, and never
  in a `split_tree` session (validation refuses both). A full start does not
  create a session that holds only on-demand workers; `start --pane` creates it
  with the named worker. `plan` marks each worker `(on demand: ...)`, `status`
  adds a `launch: on demand` line with the start command while it is down, and
  the Stop health check does not count a down worker as missing.
- **The orchestrator's own session.** The orchestrator may start and stop the
  on-demand workers it coordinates (environment-scoped orchestrators: those of
  their own environment), and may stop or restart other sessions such as
  `services`. It may not stop or restart the session that holds its own pane, by
  any route (`stop` or `restart` of that session or `all`, `--all`, an
  environment stop or restart covering it, or any stop while
  `behavior.stop_scope` is `all`). That would end its own turn and leave its
  workers without a coordinator. Workspace refuses this only in schema 6 with
  `peers` (`orchestrator.peer_lifecycle`). Use `--pane` stops for workers and
  services.

## Safety model

- **One tmux server per operation.** A verb chooses its server once and exports
  it as `SESSION_WORKSPACE_TMUX_SOCKET`: inside tmux, the socket in `TMUX`;
  otherwise `${TMUX_TMPDIR:-/tmp}/tmux-<uid>/default`. Every tmux call of the
  verb and its children (nested verbs, the idle watcher, the Python helpers)
  passes `-S` with that socket, and `-N`, so a server that goes away
  mid-operation is an error, never a different or a new server. Only `start`
  may create the server, with `new-session`. A `TMUX_TMPDIR` that names a
  missing directory is refused, as is a `SESSION_WORKSPACE_TMUX_SOCKET` that is
  relative or differs from the socket in `TMUX`. Set it explicitly to select a
  private (test) server. The guarantee is a fixed socket path: a different
  server started later at the same path is not detected.
- **Managed markers.** Every session and pane the engine creates carries a
  `@session_workspace_*` tmux option (`@session_workspace_project`,
  `@session_workspace_session`, `@session_workspace_pane`,
  `@session_workspace_role`, `@session_workspace_runtime`). These markers, not
  a name match, are the sole authority for "did this engine create it."
- **`=NAME` exact-match targeting.** Every tmux existence/target check uses
  `=NAME` (tmux's exact-match session syntax), never a bare name, which tmux
  prefix-matches.
- **Never renaming an unmanaged pane implicitly.** If a pane without a matching
  marker occupies a planned slot, `start` leaves it untouched and reports the
  slot as failed with guidance. To adopt it, preview with
  `workspace-reconcile --adopt --confirmed`, then add `--apply` (recommended),
  or use `workspace-start --adopt --confirmed`.
- **Never adopting an unmanaged session implicitly.** A tmux session whose name
  matches the config but carries no managed marker (every session older than
  this plugin) is refused the same way, and the refusal names the command that
  adopts it. With `--adopt --confirmed`, the adoption plan (name, window,
  existing pane count, panes already carrying markers) is printed first. `start`
  adopts directly; `reconcile` adopts only with `--apply`, so its default dry
  run changes nothing.
- **`--confirmed` gates.** `stop` refuses without `--confirmed`; the one
  exception is the default layout's `stop --worker NAME`. `--adopt` (on `start`
  or `reconcile`) requires `--confirmed`: adoption without review is never
  allowed.
- **Marker-scoped stop.** `stop` only kills a session that carries *this
  project's* marker value. A same-named session without it is reported as
  skipped, never touched. `behavior.stop_scope` controls breadth: `"selected"`
  (default) stops only the target session(s); `"all"` (or `--all`) widens to
  every session on the server carrying this project's marker, including ones
  the current config no longer lists.
- **Secrets never touch argv, `send-keys`, or tmux metadata, but they do
  transit one private file.** See "Secrets" below.
- **Project-scoped locking.** `start`, `reconcile --apply`, `stop` and the idle
  watcher's stops take one lock directory per `project.id` under the state
  directory, so concurrent invocations cannot race on splits or marker writes.
  Owning it takes an `O_EXCL` create of its `pid` file, not just a successful
  `mkdir`. A lock whose holder has died is taken over in place, under a
  `reclaim` marker and only while it still names the dead pid. A release renames
  the directory aside before removing it, so a waiter never deletes a newer
  holder's lock. A waiter times out after 30 s. `start` holds the lock only
  while it changes tmux: the browser and agent readiness waits (up to
  `SESSION_WORKSPACE_AGENT_READY_TIMEOUT`, 120 s) run after release. A pane
  stopped during that wait is reported as not ready.
  A default-layout `restart` holds one lock from its checks through the stop and
  the start. If you interrupt it in that time, it releases the lock and ends.
  The session can then be stopped. Start it again.

## Secrets

`secrets.env_file` (optional even when `secrets` exists; relative to
`project.root` unless absolute) holds `KEY=value` lines. It is parsed literally,
never `source`d or `eval`'d, so a value like `x=$(rm -rf ~)` stays inert text.
When `env_file` is set, `workspace-doctor` and `validate-config` require it to
be mode `0600`, owned by the current user, **not** a symlink, inside the project
root, and git-ignored; a config that fails any of these fails validation. With
no `env_file`, no file gate applies and allowlisted keys come from the launching
environment alone.

Delivery uses a private, single-use, 0600 temp file whose **path** (never the
value) is embedded into the target pane's launch script and passed as a plain
argv element to `bash -c`. The path is never tmux-parsed, logged, or
interpolated into a `send-keys` call. The script reads it with shell builtins
(`read`/`export`, never `.`/`source`/`eval`), exports each `KEY` into that
pane's own process environment, and unlinks the file immediately. Secrets never
use `send-keys` or `tmux set-environment` (hidden or plain).

`secrets.allow` lists the keys a pane may request. `secrets.visible_to_roles`
is the ceiling on which *roles* receive any secret: a role absent from it (or
every role, when the list is omitted or empty) gets nothing. Each `allow` entry
is a key string, which every ceiling role receives, or a closed
`{"key": "KEY", "roles": [...]}` object, which narrows that key to the listed
roles *within* the ceiling (a role outside the ceiling, or an empty `roles`,
grants nothing). Keys are unique and case-sensitive across both forms; unknown
roles are rejected. `workspace-plan` shows each pane's `secret_keys` and the
per-role key map, names only. A value in the caller's environment wins over
`env_file`. `secrets.on_missing` (`"warn"` or `"fail"`) applies when a key the
pane's role is entitled to is in neither: `"fail"` aborts that pane's launch,
`"warn"` starts the pane without it. See
[secret delivery](skills/session-workspace/references/versioned-workspaces.md#secret-delivery)
for the validation rules and the migration and downgrade steps.

## Permissions and shared stores

Every role can inspect relevant files across project directories without a
Workspace read grant, including another checkout. Keep the provider's selected
approval mode, including Auto when enabled. The model decides which actions fit
the task within that mode.

For versioned Claude roles or panes, set `agent.permission_mode` to `auto` to
request [Auto](https://code.claude.com/docs/en/permission-modes) explicitly.
Set it to `manual` to make Claude ask before most actions. `default` means the
same and also works in older CLIs.
Leave it unset to inherit the provider default. Codex uses its native approval
configuration. Workspace refuses the [flags that skip approvals](#argv-safety-rules-validated-regardless-of-the-above). Independent review, protected secrets, managed pane ownership,
Scheduler contracts and explicit release approvals keep their own rules.

In [compact projects](#coordination-stores), Workspace sets grants and pins automatically.
In versioned projects, `roles.<role>.grants` selects the stores the launcher makes available to that
role. `stores.pin` selects exported coordination paths. Neither is a file read
allowlist. Keep private stores scoped to the intended project.

- Workspace skips additional directory arguments for stores already under
  the pane working directory when that coverage is clear. It keeps explicit
  locations across symlinks and runtime directory overrides.
- Claude receives additional stores as `permissions.additionalDirectories`
  through one per-launch `--settings` argument. This avoids reintroducing
  stores as extra project roots when they contain empty `.git` markers.
  Custom `--settings` arguments stay intact. In that case Workspace falls
  back to `--add-dir` for extra stores and a trust prompt can still appear.
  See [Claude working directories](https://code.claude.com/docs/en/permissions#working-directories).
- Codex uses `--add-dir` for additional writable locations, including protected
  metadata paths such as `.agents/memory`. Removing an unnecessary grant
  does not remove an existing Git marker. Leave Git metadata and user trust
  settings alone. Normal first-time project and hook trust prompts can occur.

### Coordination permissions

Use the provider's installed command or skill and the pane's inherited stores.
Store grants cover files. Chat transport and verified Scheduler operations
also need tmux and process ancestry. A denial is a real access failure.
Check for prior effects before requesting scoped access for the exact operation.
Do not enable broad Bash, tmux or provider-home access to avoid prompts.

- Claude uses [skill-scoped Bash permissions](https://code.claude.com/docs/en/skills#pre-approve-tools-for-a-skill)
  with `${CLAUDE_PLUGIN_ROOT}` for the bundled helpers. The grant follows
  the install path. File edits, managed policy, Auto and the
  [sandbox](https://code.claude.com/docs/en/settings-reference#sandbox-network-allowunixsockets)
  still apply.
- Codex uses literal installed helper paths. An existing
  [Auto-review configuration](https://developers.openai.com/codex/config-reference/)
  (`approvals_reviewer = "auto_review"`) can review eligible requests without
  a global rule for each version. It can refuse. [Command rules](https://developers.openai.com/codex/rules/)
  match literal arguments, so a saved cache path can expire on upgrade.
  A socket grant alone may still leave `/bin/ps` blocked on macOS.

Workspace never sets an approval reviewer, writes global rules or grants a
socket. A tmux socket can control other panes on the server. Keep provider
trust decisions and explicit restrictions intact.

### Per-pane engine identity

The launcher exports the config, project root, pane name, role and cwd to
the pane process. It clears `SESSION_WORKSPACE_HARNESS_MODE` and
`SESSION_WORKSPACE_READ_PATHS_JSON` to prevent inherited legacy settings from
affecting new workers. Optional guards and environment ownership use
`SESSION_WORKSPACE_GUARDS_JSON` and `SESSION_WORKSPACE_SCOPE_JSON`. Inspect
`workspace plan --json` for the variable names. Relaunch panes after changing
their identity or settings.

### Optional reminders and health notices

Versioned workspaces can enable two groups of non-blocking notices.

- `lifecycle.session_reminder` and `.prompt_reminder`: generic role/routing
  context on SessionStart and UserPromptSubmit; no project command names.
- `workspace_health` runs only in the configured orchestrator pane.
  `warn_root_dirty`: at Stop, report root working-tree changes;
  `.warn_missing_panes`: report missing **non-optional**, non-service agent
  panes; `.branch_ahead`: for executor child roots with both configured local
  branches, report that `release` is ahead of `base`. In a schema-v5 config with
  `environments`, the orchestrator panes whose cwd is the project root (and the
  unbound root orchestrator) report it; a coordinator confined to a control
  directory does not.

The lifecycle/health wrappers exit silently before jq/Python when the guarded
v3–v6 launcher identity is absent or the feature is off. Lifecycle reminders use
event-specific `hookSpecificOutput.additionalContext` JSON on both providers.
Stop checks are bounded, skip non-git roots and absent refs, and never block
stopping.

### Schema-v4 reviewed Git orchestration

`orchestration` (schemas 4–6) declares the fixed `reviewed-git-v1` profile and
one or more targets. It requires `harness.enabled: true` and `stores.pin`
including `messages` and `scheduler`. See the [field table](#orchestration-optional-schema-v4-v5-or-v6)
and the [configuration example](skills/workspace-orchestrator/references/workspace-json.md).

The `workspace-orchestrator` skill (Claude
`/session-workspace:workspace-orchestrator`, Codex
`$session-workspace:workspace-orchestrator`) reads the `workspace-plan --json`
targets and runs the lifecycle: status → written plan → independent reviewer
approval → explicit user confirmation → scheduler-tracked executor assignment →
independent audit → separately authorized commit → push → deploy. The
[lifecycle reference](skills/workspace-orchestrator/references/lifecycle.md)
defines the approval evidence, its expiry (`harness.gates`), the Git floor and
the deploy preflight. The orchestrator coordinates. The executor runs each
authorized Git mutation. The profile permits fetch and status checks, commits on
work and normal pushes of authorized refs. Deployment follows the selected
strategy. Use a reviewed `--no-ff` merge with optional work alignment or
[fast-forward only](#fast-forward-only-releases) with no work push.
Never a force push, leading `+`, ref deletion, history rewrite, or
`checkout -B` on release. That floor is the workflow's contract; Workspace does
not filter Git commands. Protect release branches on the remote for every
workflow. User confirmations (dispatch, commit, push, deploy) are
conversational gates; the harness does not enforce them.

- Migrating from v3 is one config edit: set `schema_version: 4` (behavior
  unchanged), then add `orchestration` when ready.
- Adding or editing `orchestration` does not change launcher identity or
  require a restart. It invalidates evidence collected under the previous
  coordinates, so in-flight workflows restart at plan review.
- Restart the affected session after identity or launcher changes, including
  changes to `project.root` or a pane's name, role, cwd or runtime. Check
  `behavior.stop_scope` first. A full start leaves on-demand workers down.
- Restart after changes to `harness.roles` or `harness.guards` to refresh the
  pane environment.

## Engineering audits

Ask [`engineering-audit`](skills/engineering-audit/SKILL.md) where the project
encourages repeated mistakes or makes real behavior hard to verify.
For example, “Audit the import API and our recurring review comments.
Show where a change could prevent the next error.”

The default is a read-only answer. Ask for a plan and the agent waits after
presenting it. To authorize a fix, name the target and the allowed change.
An example application stays untouched during a harness audit.
No configuration, running pane or new dependency is required.

## Verification, review, evaluation, and PR-status skills (0.11.0)

Four skills share one contract on both providers (Claude
`/session-workspace:<skill>`, Codex `$session-workspace:<skill>`). None adds a
config field, permission grant, task/approval ledger, or store, and only
`pr-status` adds a read-only helper. Provider approval requirements still apply.

- [`verification-recipe`](skills/verification-recipe/SKILL.md): create or
  maintain a project-local recipe (launch, doctor, drive, evidence, cleanup,
  limits). Its [benchmark](skills/verification-recipe/references/benchmark-check.md)
  and [behavioral evaluation](skills/verification-recipe/references/behavioral-eval.md)
  guides replace the separate `benchmark-check` and `behavioral-eval` skill names.
- [`blast-radius`](skills/blast-radius/SKILL.md): a report-only review of an
  exact diff's indirect consumers and safety assumptions. It never authorizes
  commit, push, or deploy.
- [`adversarial-review`](skills/adversarial-review/SKILL.md): an optional,
  budgeted independent pass that tries to break an exact subject. Model agreement
  or no findings is never approval.
- [`pr-status`](skills/pr-status/SKILL.md): `scripts/pr-status.sh` (Python 3)
  reads a pull request through `gh` and reports `ready` (exit 0),
  `blocked`/`waiting`/`inconclusive` (exit 1), or unavailable (exit 2). Use
  `--repo OWNER/NAME --pr N` [`--expected-head SHA`] or `--snapshot FILE`. It never
  merges, comments, pushes, or retriggers CI, and `ready` is not permission to
  merge.

The [scheduler pilot](skills/verification-recipe/references/scheduler-pilot.md)
works only from the agent-plugins source checkout; its root runner is not
installed with the plugin.

## Design sketch and bounded state check (0.19.0)

- [`design-sketch`](skills/design-sketch/SKILL.md): a read-only sketch for an
  ambiguous interface or competing designs. It works in any session, needs no
  configured orchestrator and adds no approval step.
- `verification-recipe` has an optional
  [bounded state check](skills/verification-recipe/references/bounded-state-check.md)
  for concurrency and retry behavior.

Neither adds a config field, hook, permission grant, ledger, or default external
dependency. Claude invokes them as `/session-workspace:<skill>` and Codex as
`$session-workspace:<skill>`.

## The bootstrap shim

The per-project alternative to the machine-wide dispatcher (see "The two entry
points"; usually use the dispatcher). Copy `templates/workspace.sh` verbatim to
`<project-root>/workspace.sh`. On every invocation it:

1. Resolves `PROJECT_DIR` from `${BASH_SOURCE[0]}` and exports
   `SESSION_WORKSPACE_CONFIG=$PROJECT_DIR/.agent-workspace/workspace.json`.
2. Resolves the plugin root, in order: `$SESSION_WORKSPACE_PLUGIN_ROOT` (an
   explicit override) → the newest contract-compatible version under the Codex
   plugin cache (`~/.codex/plugins/cache`) → the same under the Claude plugin
   cache (`~/.claude/plugins/cache`). Versions are ordered with `sort -V`.
   Compatible means the candidate's `scripts/workspace.sh --contract` prints
   exactly `session-workspace-cli 1`; others are skipped.
3. If neither cache has a compatible install, exits with both providers' install
   commands and points to `SESSION_WORKSPACE_PLUGIN_ROOT`.
4. `exec bash "$root/scripts/workspace.sh" "$@"`.

## Adopting it in a new project

**Once per machine** (not per project):

1. Install the plugin (Claude: `claude plugin install session-workspace@girishattri-plugins`;
   Codex: `codex plugin add session-workspace@girishattri-plugins`).
2. Run `workspace-install` (the `install` verb) to put the dispatcher on your
   `PATH` as `workspace`. `workspace <verb>` then works inside **any** configured
   project.

**Then, per project:**

3. Create `.agent-workspace/workspace.json` (`schema_version: 1`, `2` for the
   role map, `3` for optional reminders, `4` for reviewed Git, `5` for scoped
   environments or `6` for peers). You can copy a `scripts/fixtures/valid/*.json`
   file as a starting point. See `scripts/workspace.schema.json` and the
   "Configuration reference" section below.
4. **Create any coordination directories the config expects by hand.** The
   engine does not create them; see "known limitations".
5. Run `workspace doctor` and fix everything it reports as `ERROR` (`WARN` is
   advisory).
6. Run `workspace plan` and check the topology. It mutates nothing.
7. Run `workspace start`.

Nothing is copied into the project: adoption is the config file plus its
coordination directories.

## The two entry points

Both entry points resolve the plugin identically (newest version first, each
candidate contract-checked with `scripts/workspace.sh --contract` against
`session-workspace-cli 1`), and neither pins a marketplace name.

| | `templates/workspace-dispatcher.sh` | `templates/workspace.sh` |
|---|---|---|
| Installed as | `~/.local/bin/workspace`, once per machine | `<project>/workspace.sh`, once per project |
| Installed by | the `install` verb | copying it yourself |
| Serves | every configured project | the project it sits in |
| Finds the config by | the engine's upward walk from `$PWD` | pinning `SESSION_WORKSPACE_CONFIG` to its own directory |
| Refresh when the template changes | `install` again (idempotent; an external upgrade flow may call it unconditionally) | re-copy by hand, per project |

**Prefer the dispatcher.** Use the shim (not deprecated) when a project must be
pinned to its own config regardless of `$PWD`, or when you cannot rely on `PATH`,
such as a CI job invoking `./workspace.sh`.

Both are optional. The plugin's commands and skills
(`/session-workspace:workspace-*` on Claude, `$session-workspace:workspace-*` on
Codex) resolve the config the same way from inside an agent session. The
dispatcher also lets a human, shell script or CI launch a workspace without a
provider CLI.

## Known limitations

- **`stores.memory.root` does not export `KNOWLEDGE_MEMORY_HOME`.**
  `coordination_var_name()` (in `adapters.sh` and `compute-plan.jq`) maps only
  `messages`/`scheduler`/`contexts` to an env var, and `"memory"` is not a valid
  `stores.pin` entry. To point panes' `knowledge` store at `stores.memory.root`,
  restate the path in `env.groups.<g>.values` (e.g.
  `"KNOWLEDGE_MEMORY_HOME": "${PROJECT_ROOT}/.agents/memory"`). Nothing keeps the
  two in sync; if they diverge, panes write to a different store than the config
  claims.
- **The engine never creates coordination directories** (`messages`,
  `scheduler`, `contexts` under `stores.base`, or the memory root). Create them
  yourself (the old launchers used `mkdir -p` and `chmod 700`). It creates only
  its state directory
  (`$XDG_STATE_HOME/session-workspace/<project-id>/`, 0700), that directory's
  `layouts/` and transient `lock/`, and, only with a `browser` block, the port
  registry (`$XDG_STATE_HOME/session-workspace/browser-ports/`), its transient
  `.lock/`, and the Chrome profile directory (`browser.profile_dir`). On a fresh
  clone, the first agent to write to a missing store, or a strict consumer of
  one, can fail until something creates it.
- **A freshly split "extra" pane keeps the invoking cwd.**
  `_sw_split_extra_pane` (used when a session has fewer panes than planned)
  calls `tmux split-window` without `-c`. Normally the pane is then respawned in
  its configured `cwd`. With `--no-agents` (on `start`), or for a service pane
  under `--no-services`, `_sw_launch_pane` returns before that respawn, so the
  pane stays in the split source's directory.
- **You cannot give a pane the coordination vars without mirroring them
  session-wide.** A group's `values` always enter each managed pane's process
  environment. `env.groups.<g>.pin_to_session: true` *additionally* exports the
  `stores.pin` coordination vars to the pane and mirrors the pinnable
  group+coordination subset into the tmux *session* environment for later,
  unmanaged panes. `false` suppresses both.
- **`workspace-doctor` skips its post-config checks when config validation
  fails** (pane cwds, secrets-file gates, state dir, runtime resolution,
  coordination-base drift, session-chat helper). `config.validation` then counts
  as an `ERROR` and the exit code is non-zero.

## Configuration reference

`.agent-workspace/workspace.json`, `schema_version: 1`, `2`, `3`, `4`, `5`, or `6`
(v2 adds role mapping; v3 optional shared guards; v4 optional reviewed Git
orchestration; v5 scoped environments, described at the end of this file; v6
keeps v5 and adds peer orchestrators, see "Peer orchestrators").
`validate-config.sh` is the runtime authority: it enforces its explicit key,
safety, and cross-field checks (`validate-structural.jq` for unknown/missing
keys, uniqueness, charset/safety rules, the harness/guards/orchestration rules,
and the `project.display_name` / non-empty `sessions` / `window_index` checks;
`validate-config.sh` for path containment and the secrets gates).
`scripts/workspace.schema.json` documents the contract but nothing executes it,
so a config outside the documented shape is unsupported even where it is not
rejected.

Two interpolation tokens are recognized in any string value, and nowhere
else: a literal `${PROJECT_ROOT}` **prefix** is replaced with the config's
canonicalized project root, and a literal `${PROJECT_ID}` **substring**
(anywhere) is replaced with `project.id`. No other `${...}` text, env-var
expansion, or shell substitution happens anywhere in the config.

### `browser` (optional)

This binds one pane of an existing session to a persistent Chrome DevTools
instance. The selected pane must omit `command` and `port`; the engine derives
both. The session may also hold other `service` panes (for example dev servers);
the binding never touches their `command`, `port`, or status.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `browser.session_id` | string | yes | Existing session that contains the Chrome pane. |
| `browser.pane_name` | string, `^[A-Za-z0-9._-]+$` | no | Name (after `${PROJECT_ID}` interpolation) of the one pane in `browser.session_id` that receives the Chrome argv. **Required when that session has more than one pane**; a one-pane session may omit it. An unknown name, a pane of another session, or an unsafe string is rejected. |
| `browser.port` | integer, 1–65535 | yes | Loopback DevTools port. Start records machine-local ownership and refuses a live allocation owned by another project. |
| `browser.chrome_program` | string | yes | Chrome executable name or absolute path. `doctor` checks resolution without executing it. |
| `browser.mcp_package` | exact `chrome-devtools-mcp@x.y.z` | yes | Pinned MCP package; floating tags such as `@latest` are rejected. |
| `browser.mcp_server_name` | `A-Za-z0-9_-` | no | MCP entry name; default `chrome-devtools`. |
| `browser.mcp_port` | distinct integer, 1–65535 | no | Enable [shared DevTools](#shared-devtools) at `http://127.0.0.1:<mcp_port>/mcp`. |

The selected pane must be non-optional, use a `service` role with the built-in
`shell` runtime, and omit `command` and `port`; sibling panes are unconstrained.
Only the selected pane receives the derived Chrome argv, `browser.port`, and
`browser: true` in the plan, and the plan echoes it as `browser.pane_name`.
`status` reports DevTools readiness for that pane alone (`n/a` for others).
`browser.port` may not duplicate any explicit `sessions[].panes[].port`.

The Chrome argv always binds `127.0.0.1`; its profile is
`${XDG_CACHE_HOME:-$HOME/.cache}/session-workspace/chrome/<project.id>`.
`start` waits for `/json/version`, while `status` and `doctor` report endpoint
readiness. `workspace browser-config` previews the Codex/Claude MCP entries;
`workspace browser-config --apply` backs up and merges them. With default stdio,
start the browser session before opening a new Codex or Claude session.

Lifecycle uses `browser.session_id`. A full start that includes that session
claims the port and waits for `/json/version` after starting its eligible panes.
It preserves running on-demand workers and skips stopped ones. `--no-services`
skips the Chrome pane, port claim and wait. `workspace stop <session> --confirmed`
releases the port. When Chrome shares a session with dev servers, start or stop
it alone with `workspace start <session> --pane <browser pane>` and
`workspace stop <session> --pane <browser pane> --confirmed` (see "Single
service panes on demand"). A targeted restart stops the session's live panes,
and the new full start leaves on-demand workers down. A failed sibling slot
suppresses the readiness wait and its `[ready]`/`[failed]` report. A
`split_tree` layout with `only_when_fresh: true` is built only while the window
has exactly one pane, so to move Chrome into a running session, stop that
session once. A saved `retain_layout` file from the old pane count is rejected
by tmux and overwritten on the next successful start.

### `project` (required)

| Field | Type | Required | Default | Meaning |
|---|---|---|---|---|
| `project.id` | string, `^[a-z0-9][a-z0-9-]*$` | yes | — | Slug used for session-name prefixes, the state directory, and managed marker values. |
| `project.display_name` | string | no | `project.id` | Human-readable name shown in `plan`/`status` output. |
| `project.root` | string | yes | — | Path to the project root, resolved relative to the directory containing `.agent-workspace/` (or the config file's own parent, if loaded from an unconventional location). Every pane `cwd` and coordination-store path is validated to resolve inside this root. |

### `runtimes` (required, object keyed by runtime name)

Named launch profiles. A pane's role picks one of these by key; there is no
free-form "custom command" anywhere, and no interactive runtime menu — what a
pane launches comes from the config, and `plan` shows these configured settings.
At launch, the pane can [adjust some options](#options-added-at-launch) to the
installed CLI.

| Field | Type | Required | Default | Meaning |
|---|---|---|---|---|
| `runtimes.<name>.program` | string | yes | — | Executable name or path (looked up on `PATH` if not absolute). |
| `runtimes.<name>.args` | array of strings | no | `[]` | Static argv appended after `program`, before any engine-built flags. Validated to never contain a dangerous flag (see below). |

Arguments after a `--` entry stay last, and Workspace puts its own options before
that entry.

A Codex pane also gets `-c tui.disable_paste_burst=true` after its other
engine-built flags. Codex's paste burst turns an Enter that arrives inside
fast input into a newline, so a session-chat message typed into the pane
could stay in the input line without being submitted. If
`runtimes.<name>.args` already mentions `disable_paste_burst`, the engine adds
nothing and the configured value stands. Claude panes never get this flag.

#### Options added at launch

Just before Codex starts, the pane checks the installed CLI. The result can add
these options before the configured arguments, or change the form of the effort:

| Option | Used when | Left out when |
|---|---|---|
| `--no-daemon` | `codex --help` lists it. Codex then runs in the pane without a warning about the `-c` options. | The arguments already choose a connection: `--no-daemon`, `--remote`, `--cloud` or the `daemon_auto_start` feature. |
| `-c plugins.unified-computer-use@openai-bundled.enabled=false` | The bundled computer-use plugin provides the enabled `cua_repl` server, but its `node_repl` or `node` file does not exist. Codex then starts without a server that cannot run. | The server works, is disabled or is your own, or the answer is unclear. Also when the arguments choose a remote or cloud connection, a profile, a directory, a worktree, a feature, a plugin or an MCP server. |
| `--effort LEVEL` instead of `-c model_reasoning_effort=LEVEL` | The options in `codex --help` include `--effort`. This applies only to the effort that Workspace adds. | Help does not list it, fails or is unclear. The `-c` form then stays, so the effort is not lost. |

- The options apply to that launch only. Workspace changes no saved configuration.
- `workspace plan` never runs Codex. It shows the configured settings, not
  these options.
- The check makes up to three CLI calls, and each one ends after 0.4 seconds:
  1. `codex --help` shows whether the CLI has `--no-daemon` and `--effort`.
  2. `codex mcp get cua_repl --json` shows the server and its program files.
  3. If a file is missing, the second call runs again with the plugin disabled.
     The server must then be gone, which proves that the plugin provides it.
- If a call fails or gives no clear answer, Codex starts without the change that
  depends on it.
- A CLI without `--no-daemon` gets neither of the first two options.
- A `program` whose file name is not `codex` starts unchanged.
- To keep the plugin in every case, add
  `"-c", "plugins.unified-computer-use@openai-bundled.enabled=true"` to
  `runtimes.codex.args`. Do not put quotes around the plugin name.
- A pane that already runs keeps its options until you restart it.

With [`claude_session_names`](#claude-session-names), a Claude pane makes one
similar call, `claude --help`. Without that setting, it makes no call.

#### Effort in each CLI

Workspace starts interactive sessions. The same CLI can accept other options in
its other modes, so do not copy an option from one mode to another:

| Mode | Codex | Claude Code |
|---|---|---|
| Interactive, as in a Workspace pane | `-c model_reasoning_effort=LEVEL`. Codex 0.180.0 refuses `--effort` here. | `--effort LEVEL` |
| One run without a terminal | `codex exec --effort LEVEL` or `codex review --effort LEVEL`, from 0.180.0 | `claude -p --effort LEVEL` |
| Background | A thread in the shared background server. Workspace panes use `--no-daemon` instead. | `claude agents --effort LEVEL` sets the default for the sessions that you dispatch there |

- Effort settings in `runtimes.codex.args` stay as written. Codex applies the
  last `-c` value. Workspace puts the effort of the role or pane after yours, so
  the role or pane wins.
- An `--effort` option in `runtimes.codex.args` replaces the effort of the role
  or pane. Workspace then adds no effort of its own. Use this option only with an
  interactive CLI that accepts it.
- For Claude, `CLAUDE_CODE_EFFORT_LEVEL` overrides `--effort`. The `--effort`
  option overrides saved effort settings for that session. See the
  [effort order](https://code.claude.com/docs/en/model-config#adjust-effort-level).
- An organization limit or the model can lower the level that Claude uses.

#### Claude session names

Workspace can start each Claude pane with `--name PANE`, where `PANE` is the
resolved Workspace pane name. Claude then shows this name in its prompt box, in
`/resume` and as the terminal title. The setting is off by default.

In the default layout, add a top-level field:

```json
{"project": "x", "claude_session_names": true}
```

In a versioned file, add it to `behavior`:

```json
"behavior": {"claude_session_names": true}
```

- The value must be `true` or `false`. Any other value is an error.
- Your own name in `runtimes.claude.args` stands: `-n VALUE`, `-nVALUE`,
  `--name VALUE` or `--name=VALUE`.
- The pane adds the name only if `claude --help` lists `--name`. An older CLI
  starts without it.
- A `program` whose file name is not `claude` starts unchanged. Codex panes do
  not change.
- Workspace renames no tmux session, window or pane. A running pane keeps its
  name until you restart it.
- Remove the field before you go back to a version before 0.35.7. Earlier
  versions refuse it.

The runtime *key* itself (e.g. `claude`, `codex`) is what a role's
`roles.<r>.runtime` field references. A `roles.<r>.runtime` of `shell`
is always available and does not need a `runtimes.shell` entry — it
launches the pane's interactive shell (or, for a service pane, its
configured `command`) with no engine-built agent flags at all.

### `roles` (required, object keyed by role name)

| Field | Type | Required | Default | Meaning |
|---|---|---|---|---|
| `roles.<r>.runtime` | string | yes | — | A key from `runtimes`, or `shell`. |
| `roles.<r>.agent.model` | string | no | no flag emitted | Passed as `--model VALUE` (claude and codex). `"inherit"`, `"null"`, or omitted all mean "emit nothing" — resolved identically to an omitted value. |
| `roles.<r>.agent.effort` | string | no | no flag emitted | Claude: `--effort VALUE`. Codex: `-c model_reasoning_effort=VALUE`, or [`--effort VALUE` if the interactive CLI lists it](#effort-in-each-cli). Same `"inherit"`/omitted-means-nothing rule. |
| `roles.<r>.agent.profile` | string | no | no flag emitted | Claude: `--agent VALUE`. Codex: `-p VALUE`, which loads `$CODEX_HOME/VALUE.config.toml` over your user configuration. Codex 0.134.0 and later [ignore a `[profiles.VALUE]` table](https://developers.openai.com/codex/config-advanced#profiles) in `config.toml`. Same rule. |
| `roles.<r>.agent.permission_mode` | enum: `inherit`, `default`, `manual`, `plan`, `acceptEdits`, `auto`, `dontAsk` | no | no flag emitted | Claude only, emitted as `--permission-mode VALUE`; never emitted for codex even if set. `manual` is Claude's newer name for `default`. For an older CLI that does not accept `manual`, use `default`. `bypassPermissions` is **not** in the allowed enum at all — it is rejected at the schema level, and `adapters.sh` additionally refuses to build argv containing it even if fed unvalidated input directly (defense in depth). |
| `roles.<r>.grants` | array of strings | no | `[]` | Store names (`messages`, `scheduler`, `contexts`, `memory`) used to set up [shared storage](#permissions-and-shared-stores) for agent runtimes. |
| `roles.<r>.env_group` | string | no | `"none"` | Key into `env.groups`. `"none"` resolves to `{values: {}, pin_to_session: false}` if that key isn't defined. |

`agent.model`/`effort`/`profile`/`permission_mode` can also be set **per
pane** (`sessions[].panes[].agent.*`), which takes precedence over the
role-level value; an `"inherit"` at either level defers to the next level
down, and both omitted resolves to no flag.

### `stores` (required)

| Field | Type | Required | Default | Meaning |
|---|---|---|---|---|
| `stores.base` | string | no | `.tmp` | Absolute or relative to `project.root`. The path must stay inside the project root, including after resolving existing symlinks. See [upgrading an absolute store base](#upgrading-an-absolute-store-base). |
| `stores.pin` | array, enum of `messages`/`scheduler`/`contexts`, unique | yes (key must be present; may be `[]`) | — | Which coordination stores get exported as env vars (`SESSION_CHAT_TARGET_MESSAGES_DIR`, `SESSION_SCHEDULER_HOME`, `SESSION_CONTEXT_HOME` respectively) at all. These three var names are rejected outright if they appear literally in any `env.groups.*.values` — `stores.pin` is their only source of truth, so the two can never disagree. |
| `stores.overrides` | object, string values | no | `{}` | Per-store path override, keyed by store name (`messages`/`scheduler`/`contexts` — any other key is accepted structurally but has no consumer). Overrides `stores.base + "/" + store` for that one store. Also validated to resolve inside the project root. |
| `stores.memory.mode` | enum: `shared`, `per-pane` | no | `shared` | `shared`: every granted pane gets the same memory root. `per-pane`: each pane gets its own subdirectory (see `shard` below). |
| `stores.memory.root` | string | no | `.agents/memory` | Memory store root, relative to `project.root` unless absolute. Validated to resolve inside the project root. **Produces no env export** — see known limitations. |
| `stores.memory.shard.strip_prefix` | string | no | `""` | Only used when `mode: per-pane`. A literal prefix stripped from the pane name to derive its shard subdirectory (typically `"${PROJECT_ID}-"`, already interpolated by the time it's used). |
| `stores.memory.shard.strip_suffixes` | array of strings | no | `[]` | Suffixes stripped from the (already prefix-stripped) pane name, in list order, first match wins per suffix. |
| `stores.memory.shard.fallback` | string | no | `master` | Shard name used when stripping prefix/suffixes leaves an empty string. |

When `stores.memory.mode` is `per-pane`, every dev pane name must start with
`"${project.id}-"` — enforced structurally, not just as a shard-naming
convention.

### `env` (optional)

| Field | Type | Required | Default | Meaning |
|---|---|---|---|---|
| `env.groups.<g>.values` | object, string values | yes if the group exists | — | Extra `NAME=value` pairs exported into every pane whose role's `env_group` is `<g>`. Keys must match `^[A-Z_][A-Z0-9_]*$` and must not name a reserved `SESSION_WORKSPACE_*` identity var (validation rejects both). A key matching an engine-always var (`TMUX_PANE`, `SESSION_CHAT_PANE_NAME`, `KNOWLEDGE_PANE_NAME`) passes validation but is ignored: the engine value wins. (A direct, unvalidated `adapters.sh` call drops a charset-invalid name with a warning.) The engine also ships a fixed `KNOWLEDGE_AUTO_*`/`KNOWLEDGE_CONSOLIDATE_NUDGE` default block; values here override those defaults by name. |
| `env.groups.<g>.pin_to_session` | boolean | no | `false` | The group's `values` always enter each managed pane's process env. `true` *additionally* exports the `stores.pin` coordination vars to that pane and mirrors the pinnable group+coordination subset into the tmux session environment (`tmux set-environment`, non-hidden, session scope) so a later, unmanaged pane inherits it; `false` suppresses both (see "known limitations"). |
| `env.pane_name_aliases` | array of strings | no | `[]` | Extra env-var names, each set to the pane's own name (replaces a project's bespoke `<PROJECT>_CODEX_PANE_NAME`-style variable). Same charset rule and engine-always collision rule as group values. |

Managed panes default to `CLAUDE_CODE_AUTO_CONNECT_IDE=false` and an empty
`CLAUDE_CODE_SSE_PORT`. A VS Code window accepts one Claude Code session at a
time, so panes that connect automatically disconnect each other. Run `/ide`
in the Claude Code pane that needs the editor. To opt a group back in, set
`"CLAUDE_CODE_AUTO_CONNECT_IDE": "true"` in its `values`.

Three variables are **engine-always** and never config-driven, at any
level: `TMUX_PANE` (re-pinned to the real target pane id after respawn),
`SESSION_CHAT_PANE_NAME`, and `KNOWLEDGE_PANE_NAME`. They are computed last
and win unconditionally over anything a group value or alias tried to set.
`KNOWLEDGE_PANE_NAME` in particular is an authorization boundary for who
may write to the memory store, so it is also never one of the vars
mirrored into session env — a session-scoped identity would let a
hand-added pane in that session present itself as a different pane.

### `secrets` (optional)

| Field | Type | Required | Default | Meaning |
|---|---|---|---|---|
| `secrets.env_file` | string | no | — | Relative (to `project.root`) or absolute path to a `KEY=value` file. Optional even when `secrets` exists: without it, allowlisted keys resolve from the launching process's environment only. When set, the file gates in "Secrets" above apply. |
| `secrets.allow` | array of key strings (`^[A-Za-z_][A-Za-z0-9_]*$`) or `{key, roles}` objects | no | `[]` | The only keys any pane may ever request from `env_file`. A string inherits `visible_to_roles`; an object's `roles` (unique, known role names, may be empty) intersects with it. Duplicate keys across either form are invalid. |
| `secrets.visible_to_roles` | array of strings | no | `[]` | Global ceiling: roles whose panes may receive any key. A role not listed here gets nothing, regardless of `allow`. |
| `secrets.on_missing` | enum: `warn`, `fail` | no | `warn` | Behavior when a key the pane's role is entitled to is present in neither the launching process's environment nor `env_file`. `fail` aborts that pane's launch; `warn` starts it without the key. |

### `sessions` (required, array, minimum 1 entry)

| Field | Type | Required | Default | Meaning |
|---|---|---|---|---|
| `sessions[].id` | string | yes | — | Stable identifier used as the `TARGET` argument to every lifecycle verb, and as the layout-persistence file key. |
| `sessions[].name` | string | yes | — | The actual tmux session name (commonly `"${PROJECT_ID}-<id>"`). |
| `sessions[].window_index` | integer ≥ 0 | no | `0` | Window index within the session that holds this session's panes. |
| `sessions[].retain_layout` | boolean | no | `false` | If true, the engine saves the window's `#{window_layout}` at the end of a mutating `start`/`reconcile --apply` pass; on the next one it fills pane slots, applies the configured layout, then restores the retained layout on top. `stop`/`restart` capture the *current* manual layout before killing only when `behavior.save_before_stop` is `true` and `--no-save` was not passed, so manual resizing survives a restart only then. |
| `sessions[].layout.kind` | enum: `standard`, `split_tree` | yes (if `layout` present) | — | `standard`: named tmux layout applied via `select-layout` after slot-filling. `split_tree`: an explicit, ordered sequence of splits (see below). |
| `sessions[].layout.name` | string | no | `"tiled"` | Only used when `kind: standard` — the tmux layout name passed to `select-layout`. |
| `sessions[].layout.only_when_fresh` | boolean | no | `false` | Only for `kind: split_tree`. Set `true` to construct `layout.nodes`; construction occurs **only** when the window has exactly one pane. Otherwise existing panes are matched by marker/position, so a built split tree is never rebuilt. |
| `sessions[].layout.mask_after_split_hook` | boolean | — | (always applied for `split_tree`) | A fresh split-tree build always masks the window's `after-split-window` hook and restores it byte-for-byte afterward. The field is documentation only. |
| `sessions[].layout.nodes` | array of `{id, from?, dir?, percent?}` | yes (if `kind: split_tree`) | — | Ordered split instructions. The first node has no `from`/`dir`/`percent` (it's the window's existing single pane). Every subsequent node splits the pane at `from` in direction `dir` (`v` or `h`) reserving `percent` (1-99) for the new pane, emitted as `-l <percent>%` (never the deprecated `-p <pct>`). |
| `sessions[].layout.pane_order` | array of node ids | yes (if `kind: split_tree`) | — | Authoritative mapping from split-tree node id to `panes[]` slot order. |
| `sessions[].panes[].name` | string | optional for v5 environment development workers | derived for an unnamed worker | The pane's `@name` (session-chat addressing identity) and managed-marker pane value. Enforced unique across the whole config. |
| `sessions[].panes[].role` | string | yes | — | A key from `roles`. |
| `sessions[].panes[].runtime` | string | no (v5, v6) | role runtime | Declared `runtimes` key or `shell`; pane overrides role. Harness panes cannot resolve to shell; browser-selected panes must resolve to shell. |
| `sessions[].panes[].cwd` | string | no | session/window default | Relative (to `project.root`) or absolute working directory. Validated to resolve inside the project root; a missing directory is a hard validation error **unless** `optional: true`. |
| `sessions[].panes[].optional` | boolean | no | `false` | A missing `cwd` for an optional pane is reported (INFO in `doctor`, "skipped" in `start`) rather than failing validation/the slot. |
| `sessions[].panes[].command` | array of strings, min 1 item | no | (agent argv, or interactive shell) | For a `shell`-runtime (typically `service`-role) pane: literal argv to run instead of an interactive shell. A bare string command is rejected — it must be an array, so there's never a shell re-parsing step. |
| `sessions[].panes[].port` | integer, 1-65535 | no | — | First-class metadata (surfaced in `plan`/`status` output); does not change what gets launched or add a `--port` flag anywhere. A pane with `port` and `command` is refused by `start --pane` (and by a schema-v5 start) while another process holds the port, naming the holder's PID. |
| `sessions[].panes[].idle_stop_minutes` | integer, 1-1440 | no | — (never stopped) | Only on a `service` pane with a port to watch: the browser pane or a pane with `port`. A watcher stops the pane after this many minutes with no inbound connection to that port (for the browser, no CDP commands; keepalive pings do not count) and records why. See "Single service panes on demand". |
| `sessions[].panes[].idle_activity` | array of unique strings: `connections`, `output` | no | `["connections"]` | What counts as use (either selected signal) for a pane with `idle_stop_minutes` and `port`; refused without `idle_stop_minutes`, on a non-`service` pane and on the browser pane. `connections`: an inbound connection to the port (on Linux, also one the server closed in the last 60 seconds). `output`: new pane output since the previous sample; any periodic output keeps the pane up. See "Single service panes on demand". |
| `sessions[].panes[].launch` | enum: `always`, `on_demand` | no | `always` | `on_demand`: an executor or reviewer pane of an enabled role map (schema 2-6) that a full `start`/`reconcile --apply` leaves down; the orchestrator starts it with `start --pane` (which waits for the agent's input line) and closes it with `stop --pane` (refused while it is busy). Refused on any other role and in a `split_tree` session. See "On-demand workers". |
| `sessions[].panes[].read_paths` | legacy input | no | ignored | Remove this entry. Workspace does not gate reads. |
| `sessions[].panes[].agent.*` | see `roles.<r>.agent.*` | no | role-level value, or no flag | Pane-level override of `model`/`effort`/`profile`/`permission_mode`, taking precedence over the role's own value. |

### `peers` and `environments` (schema 6)

| Field | Type | Required | Default | Meaning |
|---|---|---|---|---|
| `peers.session` | string | yes (if `peers` exists) | — | Id of the declared session that holds the one orchestrator pane (harness orchestrator role, cwd at the project root, standard layout, no `retain_layout`). Requires `harness.enabled` and `environments`. |
| `peers.limits.orchestrators` | integer ≥ 1 | no | no limit | Most orchestrator sessions, the declared one included. |
| `peers.limits.workers_per_orchestrator` | integer ≥ 1 | no | no limit | Most workers one orchestrator owns. |
| `environments[].executors` | enum: `one`, `many` | no | `one` | Schema 6 with `peers`. `many` lets several executors run on the checkout. `one` allows one at a time (`[held]` otherwise). |
| `environments[].development` | array of session ids | schema 5: yes. Schema 6 with `peers`: no | — | Under `peers` it must be empty. |

### `behavior` (optional)

| Field | Type | Required | Default | Meaning |
|---|---|---|---|---|
| `behavior.default_start_target` | string | no | `"all"` | The `TARGET` a bare `start` (no positional argument) uses. `restart` is unaffected — it always forwards one explicit target to both its `stop` and `start` halves, so the two can never disagree. Must be `"all"` or one of `sessions[].id` — anything else is a validation error, so it can never surface as "unknown session target" at launch time. An explicit positional `TARGET` always wins. |
| `behavior.attach` | enum: `if_terminal`, `never` | no | `if_terminal` | Interactive-attach policy, applied by `start` only after a fully successful run. `if_terminal`: attach to the started session when stdout is a terminal — `switch-client` when already inside tmux, `attach-session` otherwise; a non-terminal (automated) run attaches nothing and reports `attach: skipped (not a terminal)`. `never`: never attach. `--no-attach` on the CLI forces it off regardless of this field. Every branch prints one `attach: ...` line, so the decision is always visible. |
| `behavior.stop_scope` | enum: `selected`, `all` | no | `selected` | `selected`: `stop`/`restart` only touch the target session(s). `all`: widen to every session on the server carrying this project's marker. `--all` on the `stop` CLI forces `all` regardless of this field. |
| `behavior.save_before_stop` | boolean | no | `false` | If true, `stop` saves the window layout (when `retain_layout: true`) and invokes tmux-resurrect's save script (if installed) before killing anything. `--no-save` on the CLI forces this off regardless of the config value. |
| `behavior.claude_session_names` | boolean | no | `false` | If true, Claude panes start with [`--name` and their pane name](#claude-session-names). The default layout uses the top-level field `claude_session_names` instead. |
| `behavior.session_chat_helper.resolve` | string | no | `"always"` | `"never"` skips the session-chat helper-resolution check in `doctor` entirely (reported `OK`, not consulted). Any other value resolves the helper via the plugin cache/source tree. |
| `behavior.session_chat_helper.on_missing` | enum: `warn`, `fail` | no | `"warn"` | What happens when the session-chat helper does not resolve. `fail`: `start` aborts non-zero *before* taking the project lock or touching tmux (nothing is half-created), and `doctor` reports `ERROR`. `warn`: `start` proceeds with a warning and panes come up without inter-pane messaging; `doctor` reports `WARN`. Both verbs resolve the helper through the same function, so `doctor`'s verdict and `start`'s behavior cannot disagree. |

### `harness` (optional in schema v2+; guard-capable in schema v3+)

| Field | Type | Required | Meaning |
|---|---|---|---|
| `harness.enabled` | boolean | yes (if present) | Set `true` for advisory role mapping. When `false`, omit sibling fields. |
| `harness.mode` / `harness.profile` | legacy input | omit | Accepted for [migration](#migrating-a-project) only. |
| `harness.roles.orchestrator` / `.executor` / `.reviewer` | string (a `roles` key) | when enabled | Exactly these three keys; three distinct existing role names; none may be `service` or use the built-in `shell` runtime. |
| `harness.gates.plan_review_ttl_minutes` / `.audit_ttl_minutes` | integer 1–1440 | when enabled | Exactly these two keys. Freshness windows for plan review and audit. The plan exposes them as `orchestration.gates` for the reviewed Git workflow. |
| `harness.guards.lifecycle.session_reminder` / `.prompt_reminder` | boolean | no | Generic SessionStart/UserPromptSubmit routing reminders. |
| `harness.guards.workspace_health.warn_root_dirty` | boolean | no | Orchestrator-only Stop warning for root working-tree changes. |
| `harness.guards.workspace_health.warn_missing_panes` | boolean | no | Orchestrator-only Stop warning for missing non-optional, non-service panes. |
| `harness.guards.workspace_health.branch_ahead.base` / `.release` | safe literal branch names | if pack exists | Orchestrator-only neutral Stop fact per executor child root; refs are distinct, contain no `..`, and do not end in `/` or `.lock`. |

An enabled harness without scoped environments has exactly one orchestrator.
Schema v5 supports environment coordinators and an optional unbound root
coordinator. Every executor pane declares a non-`.` `cwd` that
does not resolve to the project root and has exactly one reviewer pane with
the identical `cwd`; every reviewer pane pairs with exactly one executor.

### `orchestration` (optional, schema v4, v5 or v6)

| Field | Type | Required | Meaning |
|---|---|---|---|
| `orchestration.enabled` | boolean | yes (if the block exists) | `false` is inactive and must be the only key. `true` requires an enabled role map, `stores.pin` containing `messages` + `scheduler`, `profile`, and `targets`. |
| `orchestration.profile` | const `reviewed-git-v1` | when enabled | The only orchestration profile. The fixed lifecycle, approvals, and Git floor live in the profile, never in config. |
| `orchestration.targets[].id` | unique `^[a-z0-9][a-z0-9-]*$` | yes | How the orchestrator names the target. |
| `orchestration.targets[].cwd` | safe relative path | yes | Must exactly equal one configured executor pane `cwd` (and thereby its paired reviewer), resolve to an existing child inside the project root, never `.`, no `..`, unique after physical resolution. |
| `orchestration.targets[].remote` | `^[A-Za-z0-9][A-Za-z0-9._-]*$` | yes | Named Git remote only — a URL can never appear here. |
| `orchestration.targets[].work_branch` / `.release_branch` | distinct safe literal refs | yes | No `..`, no trailing `/` or `.lock`. |
| `orchestration.targets[].deploy.strategy` | `merge-no-ff-v1` or `ff-only-v1` | yes | Create a reviewed release merge or promote the exact work commit. |
| `orchestration.targets[].deploy.align_work_after_release` | boolean | no (default `false`) | Only `merge-no-ff-v1` permits true. Fast-forward work to the release merge commit or stop and report. |

### Argv-safety rules validated regardless of the above

These rules explain why some values are rejected:

- Any static arg in `runtimes.<r>.args`, and any resolved
  `agent.permission_mode`, is rejected if it matches a hard-coded dangerous
  set:
  - Claude: `bypassPermissions` (bare, after `--permission-mode` or joined with
    `=`), `--dangerously-skip-permissions` and
    `--allow-dangerously-skip-permissions`.
  - Codex: `--yolo`, `--dangerously-bypass-approvals-and-sandbox` and
    `--dangerously-bypass-hook-trust`.

  A flag with `=VALUE` is refused too. Both config validation and `adapters.sh`
  make this check. Other approval and sandbox options, such as Codex
  `--ask-for-approval` and `--sandbox`, pass unchanged. The check covers only these
  spellings. It does not read provider settings files or `-c` values.
- `env.groups.*.values` keys, `env.pane_name_aliases` entries, and
  `secrets.allow` entries are charset-restricted (uppercase-snake-case for env
  names, identifier shape for secret keys) so a *name* cannot break out of the
  rendered `export NAME=VALUE;` string the pane's shell evaluates (values are
  always `%q`-quoted). `secrets.visible_to_roles` and `secrets.allow[].roles`
  entries are validated as references to existing role names.

## Peer orchestrators (schema 6)

This section describes versioned files. For the default layout, see
[Orchestrator sessions](#orchestrator-sessions).

Schema 6 with `peers` runs several orchestrators in parallel on the same
checkouts. The config declares one orchestrator session and the checkouts. The
user starts more orchestrators by name (`workspace start development-2`). Each
orchestrator starts its own executor and reviewer workers on a checkout
(`workspace start --checkout web --role executor`). The engine keeps copies and
workers in a state file, not in the config.

- An orchestrator controls only the workers it started. Another orchestrator
  gets `[held]` (exit 3). Lifecycle of orchestrator sessions is the user's
  (`orchestrator.peer_lifecycle`).
- `workspace stop --worker NAME --confirmed` checks whether the worker is busy
  and leaves a busy worker running. Only the user can override this check with `--force`.
- Workers start hidden, in a window of the owner's tmux session. `workspace show NAME`
  joins one into the orchestrator's window, and `workspace hide NAME` moves it out.
- `SESSION_WORKSPACE_HIDDEN_SIZE` (default `160x48`, form `COLSxROWS`, at least
  `40x10`, read per invocation) sizes a hidden worker's window.
- `plan --json` and `status --json` carry the registry as fields. Read the
  fields; never parse pane names.
- This is a guardrail on reviewed routes, not isolation.

A schema-6 config without `peers` behaves like schema 5. Schema 1-5 validation,
plans and pinned identity do not change. Older releases reject schema 6, so
upgrade both providers first. The
[environments reference](skills/session-workspace/references/environments.md#peer-orchestrators-schema-6)
gives the config rules, verbs, output lines and exit codes, ownership, migration
and rollback. Start from the [peers template](templates/workspace-peers.json)
and its [notes](templates/workspace-peers.md).

## Schema v5 root-scoped environment orchestrators

The [environment reference](skills/session-workspace/references/environments.md)
is the v5 contract; start from the
[shared-root template](templates/workspace-shared-root.json) and its
[operating notes](templates/workspace-shared-root.md). It covers:

- **Root-scoped coordinators.** Environment masters can share the project-root
  cwd; the unbound root master is optional when every worker environment has one.
- **Shared services.** `environments[].shared_sessions` lists unbound service
  sessions several environments may use; coordinate stops with all consumers. A
  pane launched from a Workspace pane
  records it in the pane option `@session_workspace_started_by`, shown by
  `workspace status` as `started by:` (JSON `started_by`). It is informational;
  nothing authorizes on it.
- **Lane branches.** `environments[].branch` names the one local branch an
  environment's executor works on; it is required for linked worktrees and
  shared Git directories. Check the active branch before writing and coordinate
  updates to shared refs.
- **Worker names.** An executor or reviewer pane may leave out `name`, giving
  `<project.id>-<environment>-executor` or `-reviewer`.
  `workspace label ENVIRONMENT LABEL` adds a suffix (1-24 characters of `a-z`,
  `0-9` and `-`, beginning with a letter or digit), kept in the project state
  file `labels.json`. Labels convey no permissions. Relabel between tasks: queued
  messages and assignments are kept by pane name.
- **Browser profiles and merging two v4 configs.** Each `browsers[]` entry uses
  `chrome/<project.id>/sessions/session-<sid>`; singular `browser` keeps
  `chrome/<project.id>`. No automatic migration runs. The reference gives the
  manual copy and merge steps.
