---
description: "Start a workspace or launch additional executor and reviewer panes on demand."
argument-hint: "[TARGET|all] [--config PATH] [--no-agents] [--no-services] [--no-attach] [--adopt --confirmed] | SESSION --pane NAME [--pane NAME...] | SESSION-N | --checkout ID --role executor|reviewer [--label L] [--show] [--owner PANE] [--runtime codex|claude] [--model MODEL] [--effort LEVEL] | --environment ID [--services|--development]"
allowed-tools: Bash(bash:*)
---

When the plan reports `peers.advisory: true`, `workspace start` opens the
orchestrator. Without `repos` the checkout ID is `main`. Start workers as needed
with `workspace start --checkout ID --role executor` or `--role reviewer`.
Each unlabeled call creates another worker with a random six-letter suffix.
Add `--show` for visibility or `--label L` to address a stable worker.
No owner flag or worker quota applies. Report the returned name and check
`workspace status --json` before retrying an uncertain launch.

On-demand project workers accept `--runtime codex` or `--runtime claude`, `--model MODEL`
and `--effort LEVEL`. Each flag overrides its role default in `peers.defaults`.
Changing provider drops both implicit settings. `--model inherit` or
`--effort inherit` uses the provider default. A retry with a conflicting
choice for a live label fails. Use a fresh worker for different settings.

Use `--environment ID --services` for a repository's service group.
This can launch Chrome. Use `SESSION --pane NAME` for one app.

Follow the `session-workspace:workspace-start` skill for the selected scope.
Pass only the requested arguments to the dispatcher after resolving scope.

```bash
bash "${CLAUDE_PLUGIN_ROOT}/scripts/workspace.sh" start $ARGUMENTS
```

Report the result, including any skipped or failed operations.
