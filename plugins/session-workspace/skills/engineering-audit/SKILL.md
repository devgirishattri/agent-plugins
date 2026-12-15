---
name: engineering-audit
description: "Audit a repository, harness or subsystem for recurring engineering problems and ways to prevent them. Skip routine edits, test runs and diff reviews."
---

# Engineering audit

Find the change that would make the next mistake less likely or easier to detect.
Use the requested scope, depth, examples and pain points. No Workspace setup is required.

## Respect the request

Default to an audit only. For a plan request, propose the changes and checks, then wait.
For both modes, use read-only inspection and answer in chat. Leave files, memory, queues,
messages and running services untouched. Describe any check that could change state
instead of running it. Auditing a harness, plugin or method never authorizes
changes to an example application.

Implement only improvements the user explicitly authorizes within the target.
Skill selection grants no permission. Preserve ownership, review and release boundaries.

## Follow the evidence

Choose the questions that matter. A single finding can be enough.

- **What encourages the mistake?** Trace a regression or repeated correction through
  callers, copied examples, suppressions, workarounds and relevant Git history.
  Prefer an API that rules out the mistake. Use `design-sketch` for competing interfaces.
  If the mistake remains possible, consider a type, lint rule, test or CI check.
  Reserve instructions for judgment. Repeated review comments can reveal a missing constraint.
- **Can a newcomer verify it?** Map setup, readiness, a public action and its
  observable result. Use existing commands and isolated data.
  Choose useful evidence, such as a trace, fixture diff or database assertion.
  Adapt [verification-recipe](../verification-recipe/SKILL.md) within scope. Reserve
  Session Walkthrough for a requested live tour.
- **Which failures can ordinary tests miss?** For complex inputs, consider
  property-based tests. For retries or races, consider a
  [bounded state check](../verification-recipe/references/bounded-state-check.md).
  Name the invariant, a counterexample and a valid control. Skip modeling for simple behavior.
  Justify statecharts or formal tools by the failures they could expose.
- **Which instructions still earn their place?** Compare applicable guides, skills and
  configuration with actual enforcement. Trace duplicates and contradictions to their
  source. Suggest what to remove or consolidate. When unsure, propose
  [equivalent tasks](../verification-recipe/references/behavioral-eval.md) with and without the advice.
  Preserve authorization. Compare correctness, regressions, scope, verification,
  time and cost where available. Paid evaluations need explicit approval and a spending ceiling.
- **What would catch a recurrence?** Connect a reproduction to a reviewed fix
  and a release check. Reuse existing evidence, Scheduler review notes or handoffs
  when available. For repeated corrections in the current task, consider `knowledge:reflect`.

Prioritize by consequence and effort. Cite relevant paths, counts, history or examples.
Distinguish observations from hypotheses and unrun checks. Name what would change
your recommendation.

## For authorized changes

Define the expected evidence first. Reproduce the original failure where practical.
Fix the cause in small reviewable changes. Pair negative checks with passing controls.
Resolve affected violations in scope and connect new checks to the usual workflow.
Cold-start new verification tools against the actual behavior. Report results and limits.
