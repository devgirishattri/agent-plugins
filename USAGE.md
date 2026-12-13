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
| See a changed interface | [Session Walkthrough](README.md#session-walkthrough) guides you through an app running in a connected browser. |
| Keep time context current | [Chronos](README.md#chronos) supplies the time through hooks. It has no command to invoke. |

## Launch a project

Install the shell command once with `$session-workspace:workspace-install`
or `/session-workspace:workspace-install`. From the project root, create
`.agent-workspace/workspace.json`. This example assumes the three working
directories exist. A repository can also use an absolute path.

```json
{
  "project": "x",
  "orchestrator": "control",
  "repos": {"web": "apps/web", "api": "../api"},
  "runtimes": {"reviewer": "claude"},
  "defaults": {"orchestrator": {"effort": "high"}}
}
```

Roles default to Codex. Omit `runtimes` for a Codex-only project. Use
`defaults.orchestrator.model` to set a model available on the selected
provider. The executor and reviewer accept the same optional fields.

On a fresh project, prepare the private coordination directories. Check
the resolved paths and `peers.defaults` in the plan before starting.

```sh
(umask 077 && mkdir -p .tmp/messages .tmp/scheduler .tmp/contexts .agents/memory)
workspace plan --json
```

If the paths and role settings look right, run the launcher.

```sh
workspace start
```

Start opens the orchestrator. Give it an outcome, for example:

> Update the checkout form and its API. Decide how many workers are useful.
> Coordinate edits in shared checkouts, request an independent review and
> report the tests and any unresolved findings.

The orchestrator can decide to work alone. If it delegates, these commands
illustrate what it can do. Each unlabeled start adds a hidden worker.
`--show` makes the new pane visible.

```sh
workspace start --checkout web --role executor --effort medium
workspace start --checkout api --role reviewer --runtime codex --effort high --show
workspace status --json
```

- `--runtime`, `--model` and `--effort` override the role defaults for one
  worker. Changing providers clears inherited model and effort choices.
  `inherit` leaves a choice to the provider. Status reports launch settings.
  Model selection does not select a billing account.
- Use `--label alpha` for a repeatable start. A conflicting request for the
  same live label fails. Check status before retrying a timeout. A worker can
  still be waiting for provider trust or sign-in.
- Ask reviewers to read relevant files and report findings without editing.
  Compact roles are guidance. Provider permissions remain in force.
  Parallel executors in one checkout share the same files.
- Use `workspace show NAME` or `workspace hide NAME` to change visibility.
  `workspace stop --worker NAME` immediately interrupts even a busy worker.
  Its task remains on the board. `workspace stop development --confirmed`
  ends the whole session. Restart is a session operation.

Already using a versioned file? Keep it for configured services, browser
bindings or strict review controls. Read the [migration steps](plugins/session-workspace/README.md#migrating-a-project)
before replacing it. Compact worker overrides apply only to the compact format.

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
  only if `web` is its independently known repository ID. In strict mode,
  verify from the pane's Git root with its authorized context store. Use
  another pane for a different checkout.
- For a reusable lesson, `remember` stages a candidate. Invoke `consolidate`
  yourself to review the changes. Use `distill` for a reviewable session
  wrap-up. Source retirement requires separate confirmation.

See the [Knowledge migration table](README.md#knowledge) for replacements
for earlier commands. To inspect stored conversations instead of snapshots,
use `$session-manager:session-list`. Deletion requires its own confirmation.
