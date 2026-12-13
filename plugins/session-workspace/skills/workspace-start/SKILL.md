---
name: workspace-start
description: "Start a workspace or launch additional executor and reviewer panes on demand."
---

# workspace-start

When the plan reports `peers.advisory: true`, `workspace start` opens the
orchestrator. Without `repos` the checkout ID is `main`. Start workers as needed
with `workspace start --checkout ID --role executor` or `--role reviewer`.
Each unlabeled call creates another worker with a random six-letter suffix.
Add `--show` for visibility or `--label L` to address a stable worker.
No owner flag or worker quota applies. Report the returned name and check
`workspace status --json` before retrying an uncertain launch.

Managed apps and Chrome DevTools start separately. Check `workspace plan --json`
for session and pane names. Start one with `workspace start SESSION --pane NAME
--no-attach` or a repo group with `workspace start --environment ID --services`.
A group can open Chrome. Select only the requested panes.

On-demand project workers accept `--runtime codex` or `--runtime claude`, `--model MODEL`
and `--effort LEVEL`. Each flag overrides its role default in `peers.defaults`.
Changing provider drops both implicit settings. `--model inherit` or
`--effort inherit` uses the provider default. A retry with a conflicting
choice for a live label fails. Use a fresh worker for different settings.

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
a worker’s visibility. A worker is ready for a packet after `[ready]`.
On `[not ready]` inspect the existing pane and report any provider trust prompt.
An agent can still be running after a timeout.
