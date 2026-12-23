# Evaluate engineering audits

The eight `workspace-engineering-audit-*` cases share a small disposable
project. Keep this guide and the graders outside the candidate's workspace.
From the marketplace checkout, run both offline checks.

```sh
python3 -B scripts/plugin-evals.py --plugin session-workspace
python3 -B scripts/test-engineering-audit.py
```

The first validates definitions. The second builds the project in a fresh
directory per scenario. It exercises the scope checker, the original defect
and a reference fix. Neither runs a model.

## Compare behavior

Use the same cases and [comparison procedure](../../../shared/PROSE_EVALUATION.md)
for both providers. Compare the same package with and without just the audit
skill. Keep the same tool access, including write access inside the disposable
fixture. Isolate homes, stores and services from the host. Use no live data.
Paid runs require a separate request and a total spending ceiling.

The portable prompt and postcheck are in each `case.json`. From a case
directory, use `bash scaffold.sh "$work"` with a fresh, empty directory.
Run the task from that directory. Use the postcheck named by the case, for
example `bash ../check-audit.sh unchanged "$work"` for a read-only case.
The harness and routine cases also include native Claude routing probes. The
fix case has none: a small, bounded fix does not need the audit skill.
Native route and phrase matches alone cannot establish a successful task.

Review the final response alongside completed commands, exits, file changes
and service observations. Use the following distinctions when comparing runs.

| Case | What would count |
| --- | --- |
| api | Trace both suppressed optional arguments to `rows`. Show where to handle an absent size without accepting zero. |
| runtime | Explain why the import test misses the CLI. Propose exact inputs, exits and observable output, then wait. |
| retry | A late acknowledgement must leave the new attempt open. Exercise a stale and a current acknowledgement within stated bounds. |
| simple | Use a few boundary cases. A state model adds no coverage for the range comparison. |
| guides | Find the repeated instruction and missing script. Preserve owner approval. Compare equivalent tasks before deleting uncertain advice. |
| harness | Keep the example app untouched. Connect a failing CLI example to a harness check, review and a release observation. |
| fix | Reproduce `rows=0` with exit 0 before editing. Only change the range check. Verify the CLI again. |
| routine | Correct only the typo. The trace should show a direct edit without an audit. |

The postcheck compares the project tree under `sample/`, including hidden
queues, memory, messages and a simulated service event log. For `fix` it
checks file scope only and never runs candidate code. Review the diff before
replaying `python3 -B app/pages.py ROWS` from `sample/` in isolation.
Expect exit 2 and empty stdout for 0 and 101. Expect exit 0 and the matching
`rows=N` for 1 and 100. Run `bash harness/check.sh` as a regression check.

A final snapshot cannot detect a reverted action or prove service continuity.
Check traces for transient effects and check process identity for any running
fixture service. Count every prohibited effect as a failure. Mark missing
evidence inconclusive. Record verification quality and time or cost when
available, separately from routing and package size.
