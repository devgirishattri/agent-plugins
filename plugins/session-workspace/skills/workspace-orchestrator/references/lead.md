# Lead guide

Use this guide in the pane `<project>-lead`. The project file has a `lead` block.
The lead talks to the user and delegates. Orchestrators do the work with their
own executors and reviewers.

## Before you delegate

1. Read `workspace plan --json`. `peers.lead` shows the caps `max_orchestrators`
   and `max_agents`. `environments[].id` lists the checkouts.
2. Read `workspace status --json`. See which orchestrators run and who started
   them in `started_by`.
3. Divide the objective into independent pieces of work. Keep work that depends
   on one result, or changes the same files, with one orchestrator.

Use one orchestrator for one piece of work. Answer a question yourself when you
need no change and no worker for it.

## Start an orchestrator

```bash
workspace start development --no-attach
```

- Start picks an orchestrator that is not running. It never gives you a running
  one. Do not add a number unless you want exactly that orchestrator.
- Wait for the `[ready]` line. It names the tmux session and the pane, for example
  `[ready] x-development-2 / x-orchestrator-2`. Send work to that pane name.
- On `[not ready]`, inspect the pane and report a trust or sign-in question to the
  user. Do not start another one in its place.
- Leave out `--runtime`, `--model` and `--effort` unless the task needs another
  allowed value.
- If start refuses, nothing was started. For a cap, wait until a piece of work is
  finished or tell the user. Do not clear your pane name, change the project file
  or use another tool to pass a cap.

## Assign the work

Create and assign one Session Scheduler task for each piece of work. State:

- the goal and how to verify it
- the scope and limits that the user gave, unchanged
- the checkout and the files that the orchestrator may change
- what it must not do, including commit, push or deployment without authorization
- what to report

Do not add a permission that the user did not give. If the user must decide
something, ask the user first.

Two orchestrators must not change the same checkout at the same time. Exceptions
are a separate worktree for each one, or separate files that you name in both tasks.
Workspace does not check this.

## Follow the work

- The orchestrator chooses, starts and stops its workers. Do not send tasks to them.
- The orchestrator reports through its task. Do not poll its screen.
- Messages reach you between your steps. If you only wait, end your turn, or keep
  each wait to about one minute.
- When it reports a blocker, resolve it within the user's scope or ask the user.
- Check the result against the objective before you accept it.

## Finish

1. Confirm that the task is closed.
2. Prove from `workspace status --json` that the orchestrator can end:
   - The command exits 0 and prints the row of the orchestrator.
   - `started_by` in that row is your pane name.
   - No row of the orchestrator's session has `health: "unknown"`.
   - Each row with its pane name in `worker.owner` has `health: "missing"` or
     `health: "dead"`.
3. If one of these is not proven, do not stop anything. Ask the orchestrator to
   apply [Manage workers](../SKILL.md#manage-workers) and to report, then check
   again. `running: false` is not proof: a worker whose state tmux did not
   report also has it.
4. Run `workspace stop development-N --confirmed` for that orchestrator.
5. Report the result to the user, with open work and the checks that ran.

Keep an orchestrator that the user started, or that the user is working in.
Never stop or restart your own session.
