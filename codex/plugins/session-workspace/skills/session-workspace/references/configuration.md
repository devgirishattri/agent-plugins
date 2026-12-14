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
  to request Auto explicitly. Codex keeps its own approval configuration.
- `stores` — which coordination stores (`messages`, `scheduler`, `contexts`)
  get exported/session-pinned, plus memory topology (`shared` vs `per-pane`)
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
  --confirmed`, which leaves a busy worker running. The orchestrator must not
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
  targets. Each target identifies a child checkout, remote, branches, and merge strategy.
  It uses a configured worker pair or, with `peers`, the caller's workers on that checkout. It
  accepts no commands, scripts, prompts, regexes, or custom gate bypasses.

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
registry. Stop an idle worker with `workspace stop --worker NAME --confirmed`.
A held name or checkout reports its owner and exits 3. A reached limit exits 1.
See the [peer configuration, ownership rules and migration procedure](environments.md#peer-orchestrators-schema-6).

Session-workspace 0.12.0 removed the optional Jev diagnostic helper. A v5 config
that still has `integrations`, `environments[].jev`, or `"integrations"` in
`stores.pin` fails validation. Delete those fields to migrate.
