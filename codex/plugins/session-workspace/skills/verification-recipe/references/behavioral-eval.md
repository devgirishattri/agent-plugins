# Behavioral evaluation

Define the behavior that must improve, then test observable actions and artifacts.
Keep the current implementation as a baseline. Use the project's existing checks and
record which outcomes they actually measure.

1. Write a realistic user request and controlled fixture. Keep grading criteria
   separate from candidate-visible prompts and files. Use neutral workspace names;
   do not tell candidates which variant they receive or which answer is expected.
2. Define positive and negative controls. Include the valid path and a plausible
   failure (missing evidence, stale subject, prohibited action, or unavailable
   dependency). A grader that accepts both is not useful.
3. Grade completed tool events with actual exit status and resulting artifacts.
   Candidate statements, mentioning a tool name, and reading an instruction file
   do not prove correct execution. Label missing traces or unsupported event
   formats as inconclusive. Keep deterministic assertions separate from model
   judgments; neither replaces the repository's mandatory runtime gates.
4. Run model-based comparisons only when the user explicitly authorizes model
   spend with a ceiling. Use isolated fixtures, configured runtimes, and bounded
   time/case counts. Never read unrelated conversations or use production stores.
   Without spending authority, validate fixtures and graders deterministically
   and report that behavioral effectiveness remains unmeasured.
5. Compare the same task set and environments across variants; record source,
   model/runtime versions, settings, run count, failures, incomplete runs and cost
   when available. Blind any independent judgment to model/variant names. Report
   disagreements and uncertainty rather than hiding failed or timed-out cases.

Promote an instruction change only with evidence relevant to its intended effect.
Do not train the grader to prefer the proposed wording or broaden permissions to
make a scenario pass. An evaluation report grants no release approval.

In the agent-plugins source checkout, run `python3 -B scripts/plugin-evals.py`
to validate portable `case.json` definitions offline. It checks the shape of
`executions` and `json_contains` expectations and fixture references. It never
executes a scaffold, invokes a model, grades a trace or verifies an artifact.
Use deterministic tests for release evidence. For an authorized native Claude
comparison, inspect the case metadata in `case.yaml` and the separate checks
in `graders/*.md`. Report any ungraded behavior as unmeasured.
