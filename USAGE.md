# Using the seven plugins

After [installation](README.md#installation), open a fresh agent session. In Codex
type `$plugin:skill`. In Claude Code use `/plugin:skill`. Run shell examples in
a terminal. Replace example pane names, repository IDs and model names with
values from your project.

## Choose a starting point

| Goal | First action |
| --- | --- |
| Bring up a project | [Session Workspace](#launch-a-project) starts the orchestrator and manages workers. |
| Contact another agent | [Session Chat](#send-a-request) delivers a message or task prompt to one pane. |
| Track work through review | [Session Scheduler](#track-an-assignment) records the task, assignee and reviewer. |
| Save a handoff or recall a decision | [Knowledge](#preserve-project-context) manages context, memory and docs. |
| Resume a conversation | [Session Manager](README.md#session-manager) lists session names and IDs. Use the provider's resume action for the chosen session. |
| Understand code or get a progress update | Ask in chat. Request sources or verified results as needed. |
| Try a changed interface | Ask [Session Walkthrough](README.md#session-walkthrough) for a live tour of the changed controls in a running app. |
| Check a change | Request verification and its evidence. Ask separately for a guided tour. |
| Prevent recurring engineering mistakes | Request an [engineering audit](#engineering-audits) of the affected project or subsystem. |
| Keep time context current | [Chronos](README.md#chronos) supplies the time through hooks. It has no command to invoke. |

For example, “Walk me through the parser” calls for a written explanation.
“Give me a clickable tour of the new filter in the running app” uses a new
tab in an authorized browser. Keep your working tabs open. Use Next and
Previous to navigate and Close to finish. See
[live tours](README.md#session-walkthrough) for reload and sign-in behavior.

## Engineering audits

Workspace 0.28.0 adds `$session-workspace:engineering-audit` on Codex and
`/session-workspace:engineering-audit` on Claude. You can also ask in plain language.
Use it when you want to improve the environment that future contributors inherit.
Routine changes and test runs can proceed directly.

| Request | Expected result |
| --- | --- |
| “Audit the import API. Two callers suppress the same type error.” | Findings in chat, with evidence and a way to prevent recurrence. |
| “Audit our test harness. The dashboard is just an example. Propose a plan and wait.” | A verification path and proposed checks. No files, queues or services change. |
| “Audit page sizing. Fix only the zero-size check in `app/pages.py` and verify the valid range.” | A bounded fix with before-and-after evidence. Other findings remain proposals. |

Existing projects need no setup or migration. Keep project-specific invariants,
launch commands, approval rules and CI checks. Remove duplicate advice only
after checking what covers it. An audit needs no running workspace or extra plugins.
Use your existing review process for changes.

## Launch a project

Install the shell command once with `$session-workspace:workspace-install`
or `/session-workspace:workspace-install`. From the project root, create
`.agent-workspace/workspace.json`. For a single repository, use `{"project":"x"}`
with a unique project ID. The orchestrator and `--checkout main` use the
project root by default. There is no mode to select. With multiple repositories,
provide the complete `repos` map. It replaces the default checkout. The paths
below must already exist. Absolute paths work too.

```json
{
  "project": "x",
  "orchestrator": "control",
  "repos": {"web": "apps/web", "api": "../api"},
  "runtimes": {"reviewer": "claude"},
  "defaults": {"orchestrator": {"effort": "high"}}
}
```

The launcher defaults each role to Codex. If you leave the reviewer
provider unspecified, a Codex orchestrator prefers Claude for review and a
Claude orchestrator prefers Codex. Set `runtimes.reviewer` to `codex` to
choose a Codex reviewer explicitly. Use `defaults.orchestrator.model` to set an
available model. The executor and reviewer accept the same optional fields.

To let agents choose from fixed lists, use `models` and `efforts` in place of
`runtimes` and `defaults`. The first entry is the default. `lead` can cap the
number of agents. See [allowed models and efforts](plugins/session-workspace/README.md#allowed-models-and-efforts).

Workspace supplies grants for all three roles. Omit `stores` to use the
directories below. For [custom paths](plugins/session-workspace/README.md#coordination-stores),
set `stores.base` or `stores.overrides` and prepare the corresponding directories.
Check the resolved paths and `peers.defaults` in the plan before starting.

```sh
(umask 077 && mkdir -p .tmp/messages .tmp/scheduler .tmp/contexts .agents/memory)
workspace plan --json
```

If the paths and role settings look right, run the launcher.

```sh
workspace start
```

In a terminal, start opens an orchestrator. It creates a new one, with its own
model usage, when every existing one is in use. To reattach to a particular
one, run `workspace start development-N`. See
[orchestrator sessions](plugins/session-workspace/README.md#orchestrator-sessions).
After an upgrade from 0.29, follow the
[upgrade steps](plugins/session-workspace/README.md#upgrade-from-029-and-earlier).
Give the orchestrator an outcome, for example:

> Update the checkout form and its API. Decide how many workers are useful.
> Coordinate edits in shared checkouts, request an independent review and
> report the tests and any unresolved findings.

The orchestrator can decide to work alone. If it delegates, these commands
illustrate what it can do. Each unlabeled start adds a hidden worker.
`--show` makes the new pane visible. With `"workers": {"show": true}` new workers
are visible, and `--hide` hides one.

```sh
workspace start --checkout web --role executor --effort medium
workspace start --checkout api --role reviewer --effort high --show
workspace status --json
```

- `--runtime`, `--model` and `--effort` override the role defaults for one
  worker or orchestrator. Changing providers clears inherited model and effort choices.
  `inherit` leaves a choice to the provider. Status reports launch settings.
  Model selection does not select a billing account.
- Use `--label alpha` for a repeatable start. A conflicting request for the
  same live label fails. Check status before retrying a timeout. A worker can
  still be waiting for provider trust or sign-in.
- Ask reviewers to read relevant files and report findings without editing.
  Workspace treats worker roles as guidance. Provider permissions remain in force.
  Parallel executors in one checkout share the same files.
- Use `workspace show NAME` or `workspace hide NAME` to change visibility.
  `workspace stop --worker NAME` immediately interrupts even a busy worker.
  Its task remains on the board. `workspace stop development --confirmed`
  ends the first orchestrator's whole session. Restart is a session operation.
- A stop that tmux cannot confirm reports `[unknown]` and exits 1. Check
  status before you retry.

### Start an app or a managed browser

Use the [managed project example](plugins/session-workspace/templates/workspace-managed.json)
for both providers. Change its paths, executable, port numbers, command
and exact MCP package version for your project. A normal start opens
development. Apps and browsers are shared across orchestrators.

```sh
workspace plan --environment web --services --json
workspace start web-services --pane x-service-web --no-attach
workspace browser-config --json
workspace start web-services --pane x-devtools --no-attach
workspace status web-services --json
workspace stop web-services --pane x-devtools --confirmed
```

The browser command opens Chrome. The client preview writes nothing. To start
the entire group, use `workspace start --environment web --services`.
To stop it, use `workspace stop --environment web --services --confirmed`.
See [resource configuration](plugins/session-workspace/README.md#managed-services-and-chrome-devtools)
for idle stop, multiple browsers and global browser sessions.

Give the compact orchestrator an objective, such as “Fix pagination and verify
the delivered revision.” Define the authorized repositories, branch and
operations in project instructions. The orchestrator chooses workers, tests
and recovery. It can dispatch, commit and push normally to a work branch
when those actions are already authorized.

Use [`reviewed_git`](plugins/session-workspace/README.md#optional-reviewed-git)
to require independent review of the change. Reviewers can return findings.
The orchestrator can request corrections, obtain fresh evidence and verify CI
for the pushed commit. Releases retain separate authorization.
See [provider access](plugins/session-workspace/README.md#coordination-permissions)
if the sandbox blocks coordination.

Keep a versioned file for custom pins or grants, secret delivery or fixed panes.
Schemas 1–6 require `stores.pin`. Each role's `grants` list is optional. All layouts leave
reads and tool decisions to the provider. Reviewers can inspect related
repositories without Workspace directory grants. The provider's Auto mode,
sandbox, trust settings and the project's own rules still apply.

[Upgrade both Workspace copies](plugins/session-workspace/README.md#migrating-a-project)
together and restart existing panes. An older configuration can keep its role
map and review windows. Remove obsolete `harness.profile`, `harness.mode` and `read_paths`
from the role map and pane definitions. Deleting a session still needs your
confirmation.

## Send a request

Starting a pane makes an agent available. It still needs a task. Use
`$session-chat:panes` to find the actual name. For a short message use
`$session-chat:send x-web-executor-abcdef Are the form tests passing?`.
For a direct assignment without a task record, use
`$session-chat:dispatch x-web-executor-abcdef Check the validation tests and report failures.`
Use `pane-health` if delivery stalls. See [shared store requirements](README.md#session-chat).

## Track an assignment

For a tracked task, use Scheduler to create and dispatch it in one step.
Use the real names of two ready panes. Run these lines in Codex, or replace
the initial `$` with `/` in Claude.

```text
$session-scheduler:task-new form_checks --stage execute --reviewer x-api-reviewer-ghijkl --assign x-web-executor-abcdef --prompt "Update validation and run its tests."
$session-scheduler:task-status --board
```

For a verification contract, create without `--assign`, attach the checks with
`task-contract` and then assign. If delivery is uncertain, inspect `task-status ID`
and check the recipient's queue. Retry only after confirming the assignment
was neither queued nor received. Reuse the ID with `task-assign`.
The executor submits for review with `task-review`.
The designated reviewer closes with `task-done` or reports problems with
`task-block`. Use `task-status --doctor` for diagnostics. A review verdict
does not authorize publication. See the [Scheduler workflow](plugins/session-scheduler/references/workflow.md).

## Preserve project context

- Use `$knowledge:find checkout` for a project-wide search. Use `recall`
  when you need a prior decision. Initialize a new memory store explicitly
  with `$knowledge:init`. An empty memory directory has no index yet.
- Save current work with `$knowledge:context-generate checkout_form --handoff`.
  A receiving pane using the same context store can run
  `$knowledge:context-load checkout_form`. Check evidence from the intended
  repository with `$knowledge:doctor --verify checkout_form --repository-id web`
  only if `web` is its independently known repository ID. Use `--repo PATH`
  to verify a different checkout.
- For a reusable lesson, `remember` stages a candidate. Invoke `consolidate`
  yourself to review the changes. Use `distill` for a reviewable session
  wrap-up. Source retirement requires separate confirmation.

See the [Knowledge migration table](README.md#knowledge) for replacements
for earlier commands. To inspect stored conversations instead of snapshots,
use `$session-manager:session-list`. Deletion requires its own confirmation.
