---
name: workspace-orchestrator
description: "Coordinate executor and reviewer panes, managed services and optional reviewed Git workflows in a workspace."
---

# Workspace Orchestrator

## Default project workflow

Use this section when `workspace plan --json` reports
`peers.advisory: true`. Use the installed `workspace` dispatcher or the selected plugin’s
`scripts/workspace.sh`. When `reviewed_git` is configured, verify the target in
`orchestration.targets`. Follow the [reviewed Git guide](references/reviewed-git.md)
and the [lifecycle](references/lifecycle.md) using the plan’s `orchestration.gates`.
Worker review is advisory. Keep independent review, scheduler evidence and
separate approval for each Git action.

Use `workspace plan --json` for repository IDs and `workspace status --json`
for running pane names. Decide how many executors and reviewers the work needs.
Coordinate concurrent writes in a shared checkout. Ask reviewers to inspect
relevant files anywhere they can read and report findings without editing.
These are role guidelines. Workspace adds no role or path restrictions here.

For managed resources, read `environments[].services` and `browsers` in the
plan. Use `workspace start SESSION --pane NAME --no-attach` for a needed
app or browser. Check `workspace status SESSION --json` before restarting
a shared service. Preview DevTools client entries with `workspace browser-config
--json`. Applying client changes requires an explicit request.

### Choose workers

Honor explicit runtime, model and effort choices. Check `runtimes` and
`defaults` in the file at the plan's `config_path`. The plan's `peers.defaults`
shows `codex` even for an omitted runtime. Choose unspecified executor
settings based on task complexity and risk.

If neither the user nor `runtimes.reviewer` specifies a reviewer provider,
prefer cross-provider review. Base the choice on your own runtime as the
orchestrator, regardless of the executor.

- As a Claude orchestrator, start the reviewer with `--runtime codex`.
- As a Codex orchestrator, start the reviewer with `--runtime claude`.

Use only authorized providers and available models. Switching providers
clears implicit model and effort settings. Pass compatible choices with
`--model MODEL` and `--effort LEVEL`. Keep the configured provider if switching
would lose a requested setting. Use `inherit` to leave either choice to the provider.

If the preferred provider is unavailable, tell the user why before using a
separate reviewer on your own provider. Never substitute for a required provider.
A running worker keeps its settings. Use a new worker for a different choice.

### Manage workers

- Start with `workspace start --checkout ID --role executor` or
  `workspace start --checkout ID --role reviewer`. Each unlabeled call creates a new
  hidden worker with a random six-letter suffix. Add `--show` to make it visible.
  Use `--label L` for a stable name. Check status before retrying an uncertain start.
- Use `workspace show NAME` or `workspace hide NAME` to change visibility.
- Use `workspace stop --worker NAME` to stop a worker immediately, including
  a busy one. No confirmation or owner check applies to this operation.
  Consider unfinished work before stopping it. Use the returned name verbatim.

Whole-session stop and restart have wider effects. Keep normal provider
permissions and separate approval for publication or deployment.

## Versioned projects with reviewed Git

For schema versions 4, 5 or 6 with `orchestration` enabled, follow the
[reviewed Git guide](references/reviewed-git.md) and the [lifecycle](references/lifecycle.md).
Verify the target and live identity. Preserve configured ownership, independent
review and release approvals. Direct chat does not grant task authority.
For versioned peers use `workspace show NAME` or `workspace hide NAME`.
Use `workspace stop --worker NAME --confirmed` when idle. Leave a busy worker
running until the reported condition changes.
