# Versioned workspaces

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
- Service panes (the browser, dev servers) also start and stop on their own:
  `workspace start SESSION --pane NAME` and
  `workspace stop SESSION --pane NAME --confirmed`. An optional pane
  `idle_stop_minutes` stops an unused one, and `start --pane` names the PID
  holding a taken port instead of colliding. See the README section "Single
  service panes on demand".
- Executor and reviewer panes marked `"launch": "on_demand"` (enabled role
  mapping, standard layout) stay down on a full start. The orchestrator starts
  one with `workspace start SESSION --pane NAME`. That command waits until the
  agent has kept its input line on screen for a settle window. The
  orchestrator closes it with `workspace stop SESSION --pane NAME --confirmed`,
  which leaves a busy worker running. It first follows
  [Manage workers](../../workspace-orchestrator/SKILL.md#manage-workers). The orchestrator must not
  stop or restart the session holding its own pane. Workspace refuses this
  only in schema 6 with `peers`.
  `SESSION_WORKSPACE_AGENT_READY_TIMEOUT` sets the readiness wait in seconds
  (default `120`). `SESSION_WORKSPACE_AGENT_READY_SETTLE_MS` sets the settle
  window in milliseconds (default `1500`; `0` accepts the first input line).
  See the README section "On-demand workers".
  - The idle watcher reads these variables when `start` arms it, so a change
    applies from the next start. `SESSION_WORKSPACE_IDLE_OBSERVE=connections`
    makes the browser count client connections instead of CDP traffic.
    `SESSION_WORKSPACE_IDLE_SAMPLE_SECONDS` (default `30`) is the sample
    interval. `SESSION_WORKSPACE_IDLE_SECONDS_PER_MINUTE` (default `60`) is
    the length of one configured minute, for tests. The watcher sets
    `SESSION_WORKSPACE_STOP_REASON` for the stop it records; do not set it.
- `harness` (schemas 2–6) maps `roles` and review windows (`gates`) when
  `enabled` is true. Optional `guards.lifecycle` and `guards.workspace_health`
  in schemas 3–6 select reminders and health notices. The role map is advisory.
  Remove legacy `profile`, `mode`, pane `read_paths`, `guards.protected_files`
  and `guards.orchestrator.deny_child_chdir`. They no longer control tool access.
- `orchestration` (schema v4, v5 or v6) — optional closed `reviewed-git-v1`
  targets. Each target binds a child checkout to a named remote, branches
  and a deployment strategy. Use the configured worker pair or, with `peers`,
  the caller's workers on that checkout. The profile accepts no commands,
  scripts, prompts, regexes or custom gate bypasses.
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

## Permissions and upgrades

Workspace leaves reads, writes and commands to the model and the provider's
permission settings, including Auto when selected. Reviewers can inspect any
relevant location the provider allows. A project directory needs no Workspace
read grant. Store settings select collaboration data and writable locations.
They do not authorize other actions. Keep native sandbox and approval settings.

See [Claude permissions](claude-permission-guidance.md) for shared-store
directories and trust prompts. See
[GitHub access](gh-credentials-and-read-grants.md) for credential scope.

An upgrade removes the tool and inline shell hooks. Restart panes on both
providers to clear old launcher state. Optional session and prompt reminders
and Stop health notices only provide context. Use workspace plan, status and
doctor to check the configuration and live panes.

## Reviewed orchestration (schema v4/v5/v6)

When `orchestration.enabled` is true, use the `workspace-orchestrator` skill
(`/session-workspace:workspace-orchestrator`).

- The normalized workspace plan is the sole target map.
- The orchestrator coordinates. Every Git mutation runs in the target executor.
- The fixed lifecycle requires:
  - correlated explicit plan approval
  - user confirmation
  - scheduler-tracked execution
  - reviewer-authored explicit audit approval
  - separate commit/push/deploy confirmations
- Freshness windows come from `harness.gates`.
- Ledger and session-chat records are machine-verifiable evidence.
- User confirmations remain conversational. Never describe them as harness-enforced.

## Safety gates worth relaying to the user

- The engine never renames or respawns an unmanaged pane occupying a planned
  slot. The slot fails with guidance until you use `--adopt --confirmed`
  deliberately. The adoption-candidate details are always shown first, even in
  `reconcile`'s dry-run without `--apply`.
- The engine refuses a same-name unmanaged session by default. Explicit confirmed adoption may claim it. The engine targets the exact tmux session name with `=NAME`.
- `stop` refuses to run without `--confirmed`. `restart` has no such check: it
  passes `--confirmed` to the stop itself. Check the stop and start sets before
  you run it.
- `workspace-plan`, `workspace-status`, and `workspace-doctor` are
  mutation-free. Run them freely to check state.
- A verb works on one tmux server from start to end: the one in `TMUX`, or
  `${TMUX_TMPDIR:-/tmp}/tmux-<uid>/default` outside tmux, or the absolute
  socket in `SESSION_WORKSPACE_TMUX_SOCKET` (which must match `TMUX` inside
  tmux). If that server goes away mid-operation, the verb fails. It never
  switches to, or starts, another server. A `TMUX_TMPDIR` that names a missing
  directory is refused before anything changes.

## Schema v5: independent environments

Read [references/environments.md](environments.md) for these topics:

- named development/services groups
- optional local orchestrators
- scoped routing/tasks
- multiple browser bindings

Versions 1–4 retain their single-orchestrator contract. V5 pins scope identity
at launch. Never export it manually.

## Schema v6: peer orchestrators

Schema 6 without `peers` is schema 5. With `peers`, one declared orchestrator
session can be copied by the user (`workspace start SESSION-N`), and each
orchestrator starts and owns its executor and reviewer workers
(`workspace start --checkout ID --role executor|reviewer [--label L] [--show]`,
`workspace stop --worker NAME --confirmed`, `workspace show NAME`,
`workspace hide NAME`). Another owner's worker gives `[held]` (exit 3). A
configured limit gives `[limit]` (exit 1). Read
[references/environments.md](environments.md) "Peer orchestrators
(schema 6)" for the config, output lines, ownership rule ids, hidden workers,
migration and rollback. Never export or unset launcher identity variables.

Session-workspace 0.12.0 removed the optional Jev diagnostic helper. A v5 config
that still has `integrations`, `environments[].jev`, or `"integrations"` in
`stores.pin` fails validation. Delete those fields to migrate.
