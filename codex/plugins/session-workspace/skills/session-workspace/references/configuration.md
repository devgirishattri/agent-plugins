# Workspace configuration and lifecycle

## Configuration model (enforced)

A project opts in by creating `.agent-workspace/workspace.json`. Set
`schema_version: 1`, `2` for role mapping, `3` for shared guard packs,
`4` for reviewed orchestration, `5` for independent environments, or `6` for peer orchestrators. The config describes:

- `project` — id/display name/root
- `runtimes` — named launch profiles (e.g. `claude`, `codex`), replacing any
  free-form custom-command entry
- `roles` — per-role runtime, optional `agent.{model,effort,profile}`,
  coordination stores and an environment group. Claude inherits the provider
  mode by default. Set `agent.permission_mode` to `auto` on the role or pane
  to request Auto explicitly, or to `manual` to make Claude ask before most
  actions. Codex keeps its own approval configuration.
- `behavior.claude_session_names` — `true` starts Claude panes with `--name` and
  their pane name. The default is `false`.
- `stores` — which coordination stores (`messages`, `scheduler`, `contexts`)
  get exported/session-pinned, plus memory topology (`shared` vs `per-pane`)
  - `stores.base` accepts a project-relative path or an absolute path inside
    the project. Each override replaces the full path of its store.
    Before 0.34.3, launch could duplicate the root for absolute bases.
    Check old and planned locations for outstanding work before restarting.
    Preserve both copies until the owners reconcile any differences.
- `sessions[].panes[]` — declarative session/window/pane plan.
  - A `split_tree` layout kind covers hand-built layouts that a named layout
    can't express.
  - `optional: true` marks a pane whose `cwd` might not exist yet (an
    un-cloned child repo). The engine skips such a pane. It never launches the
    pane with a wrong or inherited cwd.
- `secrets` — an owner-only (mode 0600, git-ignored) env file, gated by
  `secrets.allow` / `secrets.visible_to_roles` / `secrets.on_missing`
- `behavior` — attach/stop-scope/save defaults
- `browser` — optional Chrome DevTools binding: `session_id`, a pinned MCP
  package, a loopback port, and a portable derived profile.
  - A session with more than one pane also needs `pane_name`. It names the
    single pane that receives the Chrome argv. A one-pane session can omit it.
  - Only the selected pane reports DevTools readiness. Siblings keep their own
    `command`/`port`.

### Worker readiness and idle-watcher settings

- Service panes (the browser, dev servers) also start and stop on their own:
  `workspace start SESSION --pane NAME` and
  `workspace stop SESSION --pane NAME --confirmed`. An optional pane
  `idle_stop_minutes` stops an unused one, and `start --pane` names the PID
  holding a taken port instead of colliding. [Starting selected panes](../../workspace-start/SKILL.md)
- Executor and reviewer panes marked `"launch": "on_demand"` (enabled role
  mapping, standard layout) stay down on a full start. The orchestrator starts
  one with `workspace start SESSION --pane NAME`. Every check must show the
  agent's input line for `SESSION_WORKSPACE_AGENT_READY_SETTLE_MS` milliseconds
  (default `1500`). Set it to `0` to accept the first input line.
  `SESSION_WORKSPACE_AGENT_READY_TIMEOUT` sets the total readiness wait in
  seconds (default `120`). [Worker readiness](../../workspace-start/SKILL.md)
  The orchestrator closes the worker with `workspace stop SESSION --pane NAME
  --confirmed`, which leaves a busy worker running. It first follows
  [Manage workers](../../workspace-orchestrator/SKILL.md#manage-workers). The orchestrator must not
  stop or restart the session holding its own pane. Workspace refuses this
  only in schema 6 with `peers`.
  - The idle watcher reads these variables when `start` arms it, so a change
    applies from the next start. `SESSION_WORKSPACE_IDLE_OBSERVE=connections`
    makes the browser count client connections instead of CDP traffic.
    `SESSION_WORKSPACE_IDLE_SAMPLE_SECONDS` (default `30`) is the sample
    interval. `SESSION_WORKSPACE_IDLE_SECONDS_PER_MINUTE` (default `60`) is
    the length of one configured minute, for tests. The watcher sets
    `SESSION_WORKSPACE_STOP_REASON` for the stop it records; do not set it.

### Roles and orchestration settings

- `harness` (schemas 2–6) maps `roles` and review windows (`gates`) when
  `enabled` is true. Optional `guards.lifecycle` and `guards.workspace_health`
  in schemas 3–6 select reminders and health notices. The role map is advisory.
  Remove legacy `profile`, `mode`, pane `read_paths`, `guards.protected_files`
  and `guards.orchestrator.deny_child_chdir`. They no longer control tool access.
- `orchestration` (schemas 4–6) — optional closed `reviewed-git-v1`
  targets. Each target identifies a child checkout, remote, branches, and deployment strategy.
  It uses a configured worker pair or, with `peers`, the caller's workers on that checkout. It
  accepts no commands, scripts, prompts, regexes, or custom gate bypasses.
  Choose `merge-no-ff-v1` or `ff-only-v1` in each target's `deploy.strategy`.
  Only the merge strategy allows `align_work_after_release: true`.
  See [examples and migration](../../workspace-orchestrator/references/workspace-json.md).

`workspace.schema.json` in `scripts/` documents this shape. `validate-config.sh`
enforces it in two ways:

- Structurally, via `validate-structural.jq`: unknown/missing keys, name
  uniqueness, env var naming, permission_mode allowlist, etc.
- Against the filesystem: cwd/symlink escape checks, and the secrets file's
  location/mode/ownership/git-ignore state.

### Secret delivery

Scope each credential before delivery. See
[GitHub access and provider permissions](gh-credentials-and-read-grants.md).

`secrets.allow` accepts strings and closed objects with required
`key` and `roles` fields, for example
`["SHARED_TOKEN", {"key":"MCP_TOKEN","roles":["master"]}]`.

Visibility rules:

- A string inherits `secrets.visible_to_roles`.
- An object receives the intersection of `secrets.visible_to_roles` and its own `roles`.
- The global list is always a ceiling.
- Omitted/empty global visibility, or empty per-key roles, grants nothing.
- Role names reference the configured `roles` map, not fixed semantic role labels.

Validation fails on any of these:

- unknown roles
- duplicate object role names
- duplicate keys (exact, case-sensitive across both forms)
- invalid identifiers
- unknown object fields
- missing/null object fields

Keys match `^[A-Za-z_][A-Za-z0-9_]*$`.

Both secret-file delivery and the explicit single-key lookup authorize before
resolving values. `on_missing` applies only to entitled keys. A missing
master-only token cannot warn or block executor delivery. A lookup denial names
the allowlist, global ceiling, or per-key roles rule. It does not reveal
whether a value exists.

Reporting:

- Plan reports `secret_keys_by_role` and each pane's `secret_keys` as names only.
- Doctor reports effective names by role and keys with no recipient.
- For object/mixed configs, doctor file checks cover only effective keys and
  name affected roles.
- Legacy string-only doctor file checks still scan every key.
- Doctor is workspace-wide and diagnoses the file. Caller environment overrides
  still apply at delivery.

The authorized `secret-value` command intentionally returns the resolved value.
Never use it to populate reports or logs.

Migration:

- Existing unique-key string configs need no change.
- Before you add a role to global visibility, convert keys that role must not
  receive to object entries in the same edit.
- Update both providers, inspect plan/doctor, then restart affected panes and
  MCP processes.
- No `schema_version` or store migration is required.
- Before downgrading, restore a safely restricted string-only config.
- Never flatten object entries into strings under a widened global list.

This controls workspace delivery. It does not control same-user filesystem
access or independently inherited credentials.

A secret is delivered to exactly one pane's spawned PROCESS environment through
a private, single-use, mode-0600 file. The delivery steps are:

1. `adapters.sh secret-file` resolves and gates the secret (`secrets.allow` /
   `visible_to_roles` / `on_missing`).
2. It writes `KEY=VALUE` lines to that file.
3. It returns only the file PATH, never the value.
4. The pane's launch script reads that path with shell `read`/`export`
   BUILTINS. It never uses `.`/`source`/`eval`, so a value can never be
   re-parsed as code.
5. The launch script exports each var into that pane's own process
   environment, then unlinks the file immediately.

Secrets never go through `tmux set-environment` (hidden or plain), `send-keys`,
or argv. A hidden tmux variable is never passed into a new process's
environment. A plain one is session-scoped, so every later pane would inherit
it. Any pane can also read it with `show-environment`.

Non-secret env that a role's `env_group` marks `pin_to_session: true` DOES use
plain `tmux set-environment` on purpose. That path is for coordination vars a
hand-made pane should also inherit. Secrets are excluded from it by
construction.

## Tmux socket selection

- Lifecycle commands and their children use one tmux socket path. Inside
  tmux, they use the socket in `TMUX`. Outside tmux, the default is
  `${TMUX_TMPDIR:-/tmp}/tmux-<uid>/default`. Set
  `SESSION_WORKSPACE_TMUX_SOCKET` to select an absolute socket path. Inside
  tmux, that path must match `TMUX`. A missing `TMUX_TMPDIR` directory stops
  the operation. Only `workspace start` can create a server. It can do so
  at most once and only if tmux reports no server at the selected socket when
  the command begins. If the connection is lost during `stop`, it can report a session as
  absent.

## Schema v5: independent environments

Read [references/environments.md](environments.md) for these topics:

- named development/services groups
- optional local orchestrators
- scoped routing/tasks
- multiple browser bindings

Versions 1–4 retain their single-orchestrator contract. V5 pins scope identity
at launch. Never export it manually.

## Default layout orchestrators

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

## Lead session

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

### What the lead can and cannot do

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

### Reserved names

In a file with a `lead` block, the session ID `lead` and the pane name `x-lead` are
reserved. A service or browser that uses one of them is refused, with the field in
the message. A file without the block can use both names as before.

### Upgrade from 0.31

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

## Allowed models and efforts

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

### Launch flags of orchestrators and workers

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
- A running orchestrator keeps its settings.
  Workspace knows the provider that a running orchestrator uses, so a reviewer
  avoids that one after you change the file. It has no record of a default
  model. After you reorder the models of the same provider, it cannot tell which
  one runs.
  A start with other settings is
  refused. An orchestrator that was started with `--no-agents` has no agent yet,
  so the start that launches it checks the lists. The same applies to a recorded
  worker that `start SESSION --pane NAME` launches again.
  In a terminal, `workspace start --model fable` opens a free
  orchestrator only if it runs with these settings. Otherwise it takes the next number.
- `--show` and `--hide` override `workers.show` for one new worker. A repeated
  start with the same `--label` leaves a running worker where it is.

### Caps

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

### What `doctor` checks

`doctor` compares Codex models and efforts with Codex's local list,
`$CODEX_HOME/models_cache.json`, and warns about an unknown one. If that file is
missing or has another format, `doctor` says that it skipped the check. It always
skips the check for Claude Code, which has no such list. It warns when
`CLAUDE_CODE_EFFORT_LEVEL` is set in its own environment or in the tmux server's
global environment, because that variable overrides `--effort`.

### Change from `runtimes` and `defaults`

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

## When tmux does not answer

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
- `stop --pane` reports an on-demand worker as `[busy]` when its screen cannot be
  read: `tmux did not answer, so it is unknown whether a turn is running`. In
  versioned configs `stop --worker` does the same. A user override with `--force`
  bypasses the busy check. An orchestrator leaves a worker running when its
  state is uncertain.
- `plan --running` gives `running: null` when tmux is not installed or did not
  answer. `false` means that tmux answered without the running pane, or that no
  server runs.

## Peer orchestrators in schema 6

Add `peers.session` to name the declared root orchestrator session. From a user
terminal, start another instance with `workspace start SESSION-N` (N from 2
through 999). Each orchestrator starts workers with `workspace start --checkout
ID --role executor|reviewer`. Add `--label L` to distinguish workers or
`--show` to start the worker beside its owner.

Use `workspace status --json` to find a worker's name, checkout, and owner.
`workspace show NAME` joins the worker to its owner's window. `workspace hide NAME`
moves it to a separate window in that session. `SESSION_WORKSPACE_HIDDEN_SIZE`
defaults to `160x48` and accepts `COLSxROWS` of at least `40x10`.
The engine pins `XDG_STATE_HOME` for every launched pane so they share the
registry. An orchestrator stops a worker under
[Manage workers](../../workspace-orchestrator/SKILL.md#manage-workers) with
`workspace stop --worker NAME --confirmed`.
A held name or checkout reports its owner and exits 3. A reached limit exits 1.
See the [peer configuration, ownership rules and migration procedure](environments.md#peer-orchestrators-schema-6).

Session-workspace 0.12.0 removed the optional Jev diagnostic helper. A v5 config
that still has `integrations`, `environments[].jev`, or `"integrations"` in
`stores.pin` fails validation. Delete those fields to migrate.
