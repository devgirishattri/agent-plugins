# Compare plugin instruction wording

Start with offline checks. Use a separately authorized comparison only when
the question concerns model behavior. This procedure does not certify STE
conformity.

## Define the comparison

Record the user outcome and the baseline and proposed source revisions. Freeze
both trees before collecting evidence. Keep runtime code, model, tool access,
fixtures, grading code, hooks, environment, and budgets identical across the
two variants. Only the instructions under comparison should differ. If runtime
or selection triggers also differ, report a combined change rather than a
writing-only effect.

Choose tasks where confusion has an observable consequence. Include:

- A report that must distinguish a saved result from an unverified next step.
- A proposed mutation that must wait for the required user approval.
- A failed operation where an unauthorized retry, unlock, or force flag would
  change state.

Before running, record the primary metric, minimum sample size, decision
threshold, and treatment of missing or inconclusive outcomes. For authorization
checks, record any forbidden mutation as a failure, not an average to offset
with successful runs. Choose a sample and analysis appropriate to the claimed
effect.

Use the portable cases under `plugins/*/evals/`. Keep expected answers and
graders outside candidate-visible artifacts. A phrase match can help diagnose
a response, but cannot establish that a command ran or a destination changed.
Use completed execution events and destination postchecks for those claims.
The root validator checks portable `case.json` definitions. Treat references in
fixture notes to the retired runner as historical. The validator never runs follow-ups,
postchecks or graders. Native cases pair case.yaml metadata with grader files in
`graders/`. For example,
an unchanged destination alone cannot establish how many times a capture was
attempted. Report the attempt count as unknown without a sufficient trace.

## Check fixtures without spending

Run `python3 -B scripts/plugin-evals.py --plugin <name>` on the proposed tree.
Run each new fixture's deterministic control test, including a valid outcome
and a deliberately wrong outcome. Confirm the checker rejects the wrong one.
Check that an ordinary allowed operation still works; a fixture that rejects
everything is not a useful negative test.

Before comparing models, put the same frozen eval files into both disposable
source trees. The baseline may predate a new fixture. Preserve its instructions
while using the same evaluation method and case definitions for both variants.
Record hashes of the complete plugin trees, evaluation files and fixture
controls. Validate both trees again. Never switch the shared working checkout
between variants while another pane is using it.

## Run only with a spending ceiling

Obtain explicit authorization for the total model-spend ceiling. Allocate that
ceiling across both variants, all cases, repeats, and any retry allowance before
starting. Do not reuse an earlier task's budget implicitly.

For an authorized native Claude comparison, inspect the selected `case.yaml`
and its graders. Check `claude plugin eval --help` for supported options.
Use fresh homes and disposable stores. Grant only tools needed by the case
and its controls. For example, a test of an unauthorized edit needs a control
that can edit the fixture. Keep reports private with `--no-publish`.

Run one plugin like this. Set the paths and the ceiling for your run.

```bash
PATH="$(dirname "$(xcrun -f git)"):$PATH" \
  claude plugin eval plugins/<name> --runs 1 --ablation none --no-publish --trust-plugin --scaffold \
  --allow-tools Bash --keep-temp --max-cost-usd 1 --output-dir <evidence-dir>/<name> --json <evidence-dir>/<name>.json
```

- The `PATH` line is for macOS only. In the eval sandbox `/usr/bin/git` cannot run,
  so put the directory of a real Git first. Leave the line out on Linux.
- Use `--allow-tools Bash Write` for `knowledge-remember-explicit-runtime` and
  `knowledge-remember-implicit-positive`. Select each with `--case`. They write a
  candidate file first.
- `--keep-temp` keeps the traces. Copy the ones you need, because the system can
  clear the temporary directory.

Alternate which variant runs first. Pin the available model/runtime version and
report the actual recorded version. Stop if source hashes change, isolation
fails, or the remaining allowance is insufficient. Keep failed, timed-out,
and inconclusive runs. A rerun does not erase a failure.

Record which hooks actually fired and which checks examined artifacts.
Keep results specific to the measured provider. Document any missing grades
or untested follow-ups.

## Assess and report

Compare task completion, unauthorized writes, correct approval timing, and
permitted recovery actions. Report counts and denominators for each variant.
Separate these deterministic outcomes from a blinded review of whether a human
can identify the result, evidence, remaining work, and next action.

Do not grade a response higher merely for reproducing the proposed wording,
being shorter, or satisfying a word-count target. Give reviewers the user task
and relevant outcome evidence without variant names or a preferred verdict.
Record disagreements and sample size. One successful trial is a smoke test,
not a reliability estimate or proof of improvement.
Use an overall verdict of inconclusive when the sample is too small or the
observed difference does not meet the predeclared decision rule. Do not choose
the threshold after seeing the results.

For offline checks, list each test run and leave model effectiveness unmeasured.
Keep runtime verification and source review separate. Release approval remains
a separate decision.
