# session-workspace — user manual

**Applies to Session Workspace 0.35.0 on both providers.**
Use the [seven-plugin usage guide](../USAGE.md) for a full example, or the
[configuration reference](../plugins/session-workspace/README.md) for detailed
settings. After an update, check the installed versions, reload Claude plugins
and start a new Codex session. Review changed hooks before trusting them.

For provider permissions, Auto mode and shared stores, see
[permissions and shared stores](../plugins/session-workspace/README.md#permissions-and-shared-stores).

## 1. Set up a project

The minimum configuration is `{"project":"x"}`. The published guides cover the rest:

- Several repositories and first launch: [usage guide, Launch a project](../USAGE.md#launch-a-project) and [Quick start](../plugins/session-workspace/README.md#quick-start).
- Models and autonomy: [Model and effort](../plugins/session-workspace/README.md#model-and-effort).
- Choose [automatic Knowledge recall](../plugins/session-workspace/README.md#automatic-knowledge-recall)
  and [optional Chat updates](../plugins/session-workspace/README.md#optional-chat-updates) for new agents.
- Inspect recorded activity with [workspace usage](../plugins/session-workspace/README.md#workspace-usage).
- Coordinate scarce test and build resources with [task-resource](../plugins/session-scheduler/skills/task-resource/SKILL.md).
- Managed apps and Chrome DevTools: [Managed services and Chrome DevTools](../plugins/session-workspace/README.md#managed-services-and-chrome-devtools).
- Numbered orchestrators from 0.30.0: [Orchestrator sessions](../plugins/session-workspace/README.md#orchestrator-sessions) and [Upgrade from 0.29 and earlier](../plugins/session-workspace/README.md#upgrade-from-029-and-earlier).
- Changing formats, including the `strict-v1` retirement: [Migrating a project](../plugins/session-workspace/README.md#migrating-a-project).

## 2. Lifecycle and coordination commands

See [Lifecycle verbs](../plugins/session-workspace/README.md#lifecycle-verbs).
Do not run `stop` or `restart` from inside the session you are stopping.
Detach first (`Ctrl-b d`), then run it from the plain shell.

### 2.1 Schema versions

See [Adopting it in a new project](../plugins/session-workspace/README.md#adopting-it-in-a-new-project) and [Configuration reference](../plugins/session-workspace/README.md#configuration-reference).

### 2.2 Migrate to peer orchestrators

See [Migration and rollback](../plugins/session-workspace/skills/session-workspace/references/environments.md#migration-and-rollback) under peer orchestrators.

### 2.3 Choose a reviewed release strategy

Compact targets default to a release merge. Versioned targets require
`orchestration.targets[].deploy.strategy`. To ship the reviewed work commit
without an extra merge, choose `ff-only-v1` and omit work alignment.
See the [compact example and migration](../plugins/session-workspace/README.md#fast-forward-only-releases).
Check `workspace doctor` and `workspace plan --json` before a fresh review.
Both strategies require separate user authorization and final confirmation.

## 3. Installing the command and setting up a versioned project

### 3.1 Install the plugin and the `workspace` command — once per machine

See [Adopting it in a new project](../plugins/session-workspace/README.md#adopting-it-in-a-new-project) and [The two entry points](../plugins/session-workspace/README.md#the-two-entry-points).

For the default layout, continue with section 1. The remaining steps in section 3 describe
versioned configurations.

### 3.2 Write `.agent-workspace/workspace.json`

Start from a fixture rather than a blank file:

```bash
mkdir -p .agent-workspace
cp "$PLUGIN_ROOT/scripts/fixtures/valid/project-d.json" .agent-workspace/workspace.json
```

`project-d.json` is the minimal shape (one session, two panes, no services);
`project-a.json` is the fully-loaded one (multi-session, split-tree layout,
per-pane memory, grants, service panes with ports). Full field reference:
`plugins/session-workspace/README.md` § "Configuration reference".

A minimal working config:

```jsonc
{
  "schema_version": 1,
  "project": { "id": "project-x", "display_name": "Project X", "root": "." },
  "runtimes": {
    "claude": { "program": "claude", "args": [] },
    "codex":  { "program": "codex",  "args": [] }
  },
  "roles": {
    "orchestrator": { "runtime": "claude", "grants": [], "env_group": "dev" },
    "executor":     { "runtime": "codex",  "grants": ["messages", "scheduler"], "env_group": "dev" }
  },
  "stores": {
    "base": ".tmp",
    "pin": ["messages", "scheduler", "contexts"],
    "memory": { "mode": "shared", "root": ".agents/memory" }
  },
  "env": {
    "groups": {
      "dev": {
        "values": {
          "KNOWLEDGE_MEMORY_HOME": "${PROJECT_ROOT}/.agents/memory"
        },
        "pin_to_session": true
      }
    }
  },
  "sessions": [{
    "id": "development",
    "name": "${PROJECT_ID}",
    "window_index": 0,
    "layout": { "kind": "standard", "name": "even-horizontal" },
    "retain_layout": true,
    "panes": [
      { "name": "${PROJECT_ID}-master",   "role": "orchestrator", "cwd": "." },
      { "name": "${PROJECT_ID}-executor", "role": "executor",     "cwd": "." }
    ]
  }],
  "behavior": {
    "default_start_target": "all",
    "attach": "if_terminal",
    "stop_scope": "selected",
    "save_before_stop": true
  }
}
```

Only two interpolation tokens exist, and only inside string values:
`${PROJECT_ROOT}` as a **prefix**, and `${PROJECT_ID}` anywhere as a substring.
No other `${...}`, no env expansion, no shell substitution — ever.

For `stores.base`, both `.tmp` and `${PROJECT_ROOT}/.tmp` select the same
directory. If an earlier version used an absolute base, follow the
[upgrade checks](../plugins/session-workspace/README.md#upgrading-an-absolute-store-base)
before relaunching.

### 3.3 Create directories and verify

The engine does not create the coordination directories. Create them, then run
`workspace doctor` and `workspace plan` before `workspace start`. See
[Adopting it in a new project](../plugins/session-workspace/README.md#adopting-it-in-a-new-project) and [Coordination directories](../README.md#coordination-directories).

## 4. Adding a versioned configuration to an existing project

Identical to §3, with one extra step first: decide what your topology actually
is. Write down, before touching JSON:

1. How many tmux **sessions** (one for agents, one for long-running services is
   the common split), and their names.
2. For each session, the ordered list of **panes**: name, role, working
   directory, and whether it is `optional` (an un-cloned child repo).
3. For each **role**: which runtime (`claude`/`codex`/`shell`), which
   coordination stores to configure (`grants`), and whether it
   gets the pinned env group.
4. Whether memory is `shared` (one store for all panes) or `per-pane`
   (each pane gets its own shard directory).

Then map each of those onto the config and run the §3.3 loop. `plan` printing
the topology you wrote down on paper is the acceptance test.

## 5. Replacing a hand-written `workspace.sh` with a versioned file

The goal is to end with **no `workspace.sh` at all** — the config plus the
machine-wide `workspace` command replace it entirely.

The dangerous part is that `workspace.sh` is often **gitignored and
untracked**, so `git checkout --` cannot bring it back, and neither can
anything else once it is gone.

```bash
git check-ignore -v workspace.sh    # if this prints anything, it is untracked
cp workspace.sh workspace.sh.bak    # ALWAYS, before replacing or deleting
```

Then:

1. Read the old launcher and translate its topology into the config — session
   names, pane names, cwds, per-role store grants, which env vars it
   exported, `tmp/` vs `.tmp/`.
2. `workspace plan` and **diff it against the old script's documented
   topology** before any cutover. This is the step that catches translation
   mistakes while they are still free.
3. `workspace doctor` — pay attention to the coordination-base drift
   warning; it tells you if live ledger files sit under a base your config
   doesn't use.
4. `workspace start` — the config is enough; nothing needs to be at
   `./workspace.sh` any more.
5. Once a real session has come up cleanly, **delete `workspace.sh`**. Keep
   `workspace.sh.bak` until you have lived with the new setup for a day or
   two; if the file was untracked, that `.bak` is the only copy in existence.

**Behavior changes on cutover, deliberately:**

- With the default `behavior.stop_scope` of `"selected"`, pass a session ID
  and `--confirmed` to stop one configured session. Omitting the ID selects
  every configured session. The `--all` flag or a configured stop scope of
  `"all"` widens the operation to other sessions carrying this project's
  marker, including sessions absent from the configuration.
- The interactive **free-form "custom command" menu option is gone**. What a
  pane runs is entirely decided by the config.
- `--choose-session` is gone — it was dead code in every old launcher (an early
  `return 0` made the branch unreachable, so it silently behaved as
  `--no-attach`).
- Secrets no longer go anywhere near `send-keys` (§6).

## 6. Things that will bite you

**Secrets, memory and unmanaged panes** are covered in
[Secrets](../plugins/session-workspace/README.md#secrets),
[secret visibility by role](../README.md#secret-visibility-by-role),
[Known limitations](../plugins/session-workspace/README.md#known-limitations) (`KNOWLEDGE_MEMORY_HOME` is not derived from `stores.memory.root`) and
[Safety model](../plugins/session-workspace/README.md#safety-model) (adopting an unmanaged pane or session).

**`--no-agents` / `--no-services` leave a freshly-split pane in the wrong cwd.**
The pane is created but its runtime is never launched, and the respawn that
would have set `-c <cwd>` is what normally fixes the directory. Known gap
(see §9).

**Measure exit codes bare.** `workspace doctor | head` reports `head`'s
status, not doctor's.

**tmux hygiene.** Every existence check uses tmux's `=NAME` exact-match syntax,
because a bare name prefix-matches and can silently hit someone else's session.
If you script around this plugin, do the same.

## 7. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `doctor` reports `config.validation` ERROR and every later check is skipped | Correct, by design — nothing downstream is trusted against an unvalidated config. Fix the listed errors; the exit code is non-zero. |
| `behavior.attach must be one of ["if_terminal","never"]` | The enum is `if_terminal` \| `never`. `"prompt"` is not valid (it came from an early schema draft). |
| `behavior.default_start_target must be "all" or one of sessions[].id` | Same origin. Use `"all"` or a real session id. |
| `start` reports a slot `failed` with adoption guidance | An unmanaged pane/session holds the slot. Adopt it, don't force it: `workspace reconcile --adopt --confirmed` previews, and adding `--apply` claims it. |
| `start` exits non-zero but most panes came up | At least one slot genuinely failed. Read the per-slot lines; tmux's own stderr (e.g. "no space for new pane") is the useful part. |
| `plugins.<name>` WARN about cache/source drift | The installed and source versions differ. Check both versions and confirm which release the workspace should use. |
| No compatible plugin install found | Both caches were searched for one printing `session-workspace-cli 1` and none matched. Install the plugin, or point `SESSION_WORKSPACE_PLUGIN_ROOT` at a checkout. |
| `command not found: workspace` | The `install` verb has not been run on this machine, or `~/.local/bin` is not on your `PATH` — `install` reports which. |
| Ledger files in a base the config doesn't use | `doctor`'s coordination-base drift warning. Reconcile them by hand — usually a leftover `tmp/` vs `.tmp/` split. |

**Config discovery order**, when you're unsure which file is in play:
`--config PATH` → `$SESSION_WORKSPACE_CONFIG` → upward walk from `$PWD` for
`.agent-workspace/workspace.json`. The machine-wide `workspace` command sets
none of these — it leaves discovery to the engine, which is exactly why one
copy can serve every project.

Because of that upward walk, **neither entry point is strictly required**: the
plugin's commands and skills resolve the config the same way, so an agent
session inside a configured project works with nothing installed on `PATH` at
all. What `workspace` adds is a workspace launchable by a human, a shell
script, or CI with no provider CLI in the loop.

The older per-project shim (`templates/workspace.sh`) is still supported and
does one thing the dispatcher deliberately does not: it pins
`SESSION_WORKSPACE_CONFIG` to its own directory, so it targets its project
regardless of `$PWD`. Reach for it only when that pinning matters, or when a
relative `./workspace.sh` path must keep working.

## 8. Example configurations

See the [layout](../plugins/session-workspace/templates/workspace-layout.json),
[shared-root](../plugins/session-workspace/templates/workspace-shared-root.json) and
[multi-environment](../plugins/session-workspace/templates/workspace-multi-environment.json) templates.
The [fleet guide](dual_harness_fleet.md) explains the provider roles.

## 9. Known gaps

See [Known limitations](../plugins/session-workspace/README.md#known-limitations).
