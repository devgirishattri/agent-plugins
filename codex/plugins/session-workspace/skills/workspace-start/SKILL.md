---
name: workspace-start
description: "Start a workspace or launch additional executor and reviewer panes on demand."
---

# workspace-start

When the plan reports `peers.advisory: true`, `workspace start` opens the
orchestrator. With a `lead` block it opens the lead session, `<project>-lead`,
and no orchestrator. Without `repos` the checkout ID is `main`. Start workers as needed
with `workspace start --checkout ID --role executor` or `--role reviewer`.
Each unlabeled call creates another worker with a random six-letter suffix.
Add `--show` for visibility or `--label L` to address a stable worker. If
`workers.show` makes new workers visible, `--hide` hides one. The plan shows it in `peers.workers`.
No owner flag applies. Only the caps in `lead` limit the number of workers. Report the returned name and check
`workspace status --json` before retrying an uncertain launch.
As orchestrator, reuse or start workers under [Manage workers](../workspace-orchestrator/SKILL.md#manage-workers).

New agents use the [project recall settings](../session-workspace/SKILL.md#project-setup) in `peers.knowledge`.
The same launch applies the optional Chat preferences in `peers.notifications`.
Reattaching keeps the original settings. Restart affected sessions and relaunch workers to pick up changes.

In that layout the first orchestrator has pane `<project>-orchestrator-1` in
tmux session `<project>-development-1`. `development-1` means `development`.
When a user runs `workspace start` or `workspace start development` in a
terminal, start picks or creates a numbered orchestrator:

- Outside tmux: the lowest-numbered one that is not running or has no client.
  Otherwise a new one.
- Inside tmux: `development` if it is not running. Otherwise a new one.

This default creates a new orchestrator, with its own model usage, each time
every existing one is in use. To reattach, name it: `workspace start development-N`.

With a `lead` block, `workspace start` without a target never numbers. Use
`workspace start development` for an orchestrator. An automatic start by the user
never opens an orchestrator that the lead started.

Your tool call has no terminal, so it never numbers. It starts or keeps exactly
the session you name, or `development`. The lead is the exception: for
`<project>-lead`, `workspace start development --no-attach` picks an orchestrator
that is not running and prints its name. A start of `lead`, `development` or
`development-N` then waits for each agent pane it launched. On `[not ready]`
it exits 1 and leaves the pane running.

If start says that tmux did not answer, it left the session or pane that it names
as it was. Report it. Run the command again when tmux answers.

If a failed worker start says that it left a pane open and kept the worker
record, an agent can be running in that pane. Report the pane ID. Do not close
the pane without authorization.

If start refuses because the old `<project>-development` session is running,
relay the printed steps. Do not stop that session without authorization. Never
stop it if it holds your own pane. The upgrade steps are in the
[session-workspace guide](../session-workspace/SKILL.md#project-setup).

Managed apps and Chrome DevTools start separately. Check `workspace plan --json`
for session and pane names. Start one with `workspace start SESSION --pane NAME
--no-attach` or a repo group with `workspace start --environment ID --services`.
A group can open Chrome. Select only the requested panes.

Workers and orchestrators of a project layout accept `--runtime codex` or `--runtime claude`,
`--model MODEL` and `--effort LEVEL`. Each flag overrides its role default in `peers.defaults`.
Changing provider drops both implicit settings. `--model inherit` or
`--effort inherit` uses the provider default. A retry with a conflicting
choice for a live label or a running orchestrator fails. Use a fresh worker or
another number for different settings.

The lead takes its settings only from the `lead` block. Start refuses these flags
for it. It also refuses a worker start by the lead. The lead gives that work to an
orchestrator.

If the plan has `peers.models` or `peers.efforts`, choose only from those lists.
A model selects its provider. Start refuses any other value and names the allowed
ones. It refuses `inherit` only for a field that has a list.

If start names `lead.max_agents` or `lead.max_orchestrators`, a cap is reached and
nothing was started. Do not work around it. Finish with the running agents, stop
a worker of your own under [Manage workers](../workspace-orchestrator/SKILL.md#manage-workers),
or tell the user. Only the user can start more, in a terminal of their own.

Resolve `PLUGIN_ROOT` from this selected skill's installed source path: it
is the directory two levels above this `SKILL.md`. Use that absolute path;
never infer it from cwd or hardcode a marketplace cache version.

For versioned workspaces, consult the [versioned start guide](references/versioned-start.md)
for session and service selection, adoption, ownership and readiness behavior.
Check the actual target before using `--adopt --confirmed`.

Run the selected start command.

```bash
bash "$PLUGIN_ROOT/scripts/workspace.sh" start $ARGUMENTS
```

Use `--config PATH` to pick a project file and `--no-attach` to stay in the
current session. Use `workspace show NAME` or `workspace hide NAME` to change
a worker’s visibility. A `[ready]` result means the agent showed an empty input line through the configured settle window.
On `[not ready]`, check Workspace status. Report setup and trust prompts to the user.
Leave choices and drafts untouched. An agent can still be running after a timeout.
