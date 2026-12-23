---
name: workspace-reconcile
description: "Reconcile drifted tmux state against config; recommended preview-first path for adopting unmanaged panes. Use when the user asks to reconcile, repair, or adopt workspace panes."
---

# workspace-reconcile

When this skill is invoked, run the script below and report its result,
leading with the outcome.

Resolve `PLUGIN_ROOT` from this selected skill's installed source path: it
is the directory two levels above this `SKILL.md`. Use that absolute path;
never infer it from cwd or hardcode a marketplace cache version.

Run:

```bash
bash "$PLUGIN_ROOT/scripts/workspace.sh" reconcile $ARGUMENTS
```

Real flags:
- `TARGET|all`: optional `sessions[].id` filter; default is `all`.
- `--config PATH`: use a specific workspace config instead of discovery.
- `--apply`: perform repairs. Without it, reconcile is a dry run.
- `--adopt --confirmed`: allow an occupied unmanaged pane to be claimed.

Under schema 6 with `peers`, `reconcile all` skips orchestrator copies that are
not running. `reconcile --apply` of an orchestrator session is the user's; an
orchestrator pane gets `orchestrator.peer_lifecycle`.

In a project layout, `--apply` checks the caps in `lead` and the lists `models` and
`efforts` before it starts an agent. A refusal starts nothing. Report it.
`reconcile lead` covers only the lead session. `reconcile all` includes it.

Safety gates: dry-run mode mutates nothing; applying takes the project lock;
unknown targets fail; adoption is refused unless both `--adopt` and
`--confirmed` are present. Applying repairs missing or unhealthy managed slots
without restarting healthy panes. When applying adoption, occupant details are
printed before the pane is claimed.

For a repository, use `--environment ID --services` to select the
service group. In schemas 5 and 6, `--environment ID` selects an environment.
Limit it with `--services` or `--development`. Omit positional targets and
`--all` for group operations. Read
`../session-workspace/references/environments.md` for scope and partial-failure
behavior. Existing stop confirmation requirements still apply.
