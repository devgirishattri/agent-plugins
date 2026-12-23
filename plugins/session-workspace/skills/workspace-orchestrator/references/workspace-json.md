# Reviewed Git by repository

Add `"reviewed_git":{"targets":{"web":{"remote":"origin","work_branch":"topic","release_branch":"main"}}}`
to a layout with one unambiguous `web` checkout. Optional `reviewed_git.gates`
sets `plan_review_ttl_minutes` and `audit_ttl_minutes` (1–1440, default 60 each).
The plan uses `reviewed-git-v1`, `merge-no-ff-v1` and optional per-target
`align_work_after_release` (default false). Workers remain on demand and
reviewer roles advisory. Check `orchestration.advisory`. The audit covers
the actual change. The plan window limits a plan approval when used.
Keep authorization and required procedures in project instructions.

# Schema-v4 Orchestration Configuration

`orchestration` is accepted with `schema_version: 4`, `5` or `6`. Under schema 6 with `peers`, a target's `executor`, `reviewer` and `orchestrator` are null in the plan: the orchestrator uses its own workers on the target's checkout. Version 4 otherwise
retains schema-v3 role mapping and optional notifications.

```json
{
  "schema_version": 4,
  "harness": {
    "enabled": true,
    "roles": {
      "orchestrator": "master",
      "executor": "executor",
      "reviewer": "reviewer"
    },
    "gates": {
      "plan_review_ttl_minutes": 60,
      "audit_ttl_minutes": 60
    }
  },
  "orchestration": {
    "enabled": true,
    "profile": "reviewed-git-v1",
    "targets": [
      {
        "id": "component",
        "cwd": "component-a",
        "remote": "origin",
        "work_branch": "main",
        "release_branch": "production",
        "deploy": {
          "strategy": "merge-no-ff-v1",
          "align_work_after_release": true
        }
      }
    ]
  }
}
```

The omitted project/runtimes/roles/stores/sessions fields remain required. In
particular, `stores.pin` must include `messages` and `scheduler`.

Each target id is unique. Its safe relative `cwd` must meet four conditions.
Without `peers`, it must exactly equal one configured executor pane cwd and its
one matching reviewer cwd. With `peers`, it must equal an environment `cwd`.
It must resolve to an existing distinct child inside the project root. It must
be unique after physical path resolution. Remote names cannot be URLs.
Work/release refs are distinct, safe literal Git refs.

The profile and deployment strategy are fixed enums. The alignment flag
defaults to false and can authorize only a post-release fast-forward. There are
no command, script, regex, free-form prompt, custom gate, or permission-bypass
fields. Use repository `AGENTS.md` for product-specific checks; use another
future reviewed profile when a different Git strategy is required.

A target's executor or reviewer pane may set `"launch": "on_demand"` (schema
2-6 with an enabled role map, standard layout only). A full `workspace start`
then leaves that pane down, and the orchestrator starts and closes it with
`--pane` as in [lifecycle.md](lifecycle.md) "On-demand workers":

```json
{ "name": "${PROJECT_ID}-component-executor", "role": "executor", "cwd": "component-a", "launch": "on_demand" }
```
