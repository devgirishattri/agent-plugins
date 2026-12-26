---
name: workspace-usage
disable-model-invocation: true
description: "Show recorded workspace activity and optional provider token counters for one project."
---

# Workspace usage

Use the directory two levels above this file as `PLUGIN_ROOT`.
Run the read-only dispatcher with the requested options.

```bash
bash "$PLUGIN_ROOT/scripts/workspace.sh" usage
```

- Use `--config PATH` for another workspace configuration when authorized.
- Use `--task ID` for one recorded task. Use `--json` for every row and source coverage.
- Add `--session PROVIDER ROLE TASK FILE` only for a dedicated local JSONL transcript the user selected.
  Repeat for additional sessions. Quote each path. Do not search provider homes or open messages to infer labels.
- Use `codex` or `claude`. Use `lead`, `orchestrator`, `executor` or `reviewer`.
  Use `-` for an unknown role or task. Leave multi-task sessions unattributed.

Report the project, coverage, observed totals and material unknowns. Keep private paths and message content out of the answer.
A rolling Chat log can omit older deliveries. Each review request and verdict is a separate event.
Task time includes observed verification, blocked intervals and gaps. Turn elapsed time can overlap task time.
Do not add cache reads or writes to input again. Do not convert bytes, elapsed time or missing counters to tokens.
If a transcript is rejected, check its project binding and use a single complete snapshot. Never merge conflicting labels.
