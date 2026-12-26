# Scheduler verification pilot

Use only in the agent-plugins source checkout with `scripts/verify-scheduler-workflow.py`
present. It wraps the existing provider smoke suite; it does not introduce a
second scheduler implementation. Inspect that suite for the exact current
coverage before interpreting a result.

From the checkout root, choose a fresh evidence directory. `--output` must
resolve inside this checkout's `.tmp/` directory:

```bash
python3 -B scripts/verify-scheduler-workflow.py run --provider codex --output .tmp/verification/codex-run-1
python3 -B scripts/verify-scheduler-workflow.py check --output .tmp/verification/codex-run-1
```

Use `--provider claude` and a separate output directory for the other provider.
The runner requires Python 3, Bash, tmux, jq, Git and ripgrep. It filters
inherited agent and store variables for its test subprocess. It runs the
scheduler smoke suite with a short private tmux directory and temporary HOME.
The suite covers creation, assignment, review, rejection, reassignment,
completion and transport failures. Some transport cases use deterministic
stubs. A pass cannot confirm live agent delivery or production integration.

The default timeout is 300 seconds. `--timeout` accepts 1 through 600 seconds.
There are no automatic retries. A missing dependency gives `blocked`.
A failed suite gives `failed`. A timeout or input change gives `inconclusive`.
A zero exit without the expected completion summary also gives `inconclusive`.
The runner exits 0 for `passed`, 1 for a nonpassing result and 2 for
invalid input or evidence.
On `check`, changed source is `stale` (exit 1), a recorded nonpass exits 1,
and a missing or changed log is invalid evidence (exit 2).

`manifest.json` and `output.log` survive fixture cleanup. The manifest records
the platform, command, exit code, Git `HEAD`, source inventory and log digest.
`check` reads the record without running its commands. It requires a passing
result, the same `HEAD` and matching source and log hashes. Any change to
`HEAD` invalidates the result, even a commit that changes only unrelated files.

The inventory covers the selected provider's scheduler, chat, knowledge and
chronos trees, the verification recipe directory and the runner itself.
Uncommitted edits outside that inventory leave the source check unchanged.
For example, editing `shared/shell` affects the check only once repackaging
changes an inventoried file or `HEAD` changes. A pass establishes local
consistency. It cannot establish authenticity, independent review, adequate
coverage or permission to release.

The smoke suite cleans its own test home; the runner terminates its subprocess
group and its private tmux server before removing its outer fixture directory.
Evidence contains raw test output; keep it local and inspect it before sharing.
Do not run this recipe from a role that disallows execution or artifact writes.
