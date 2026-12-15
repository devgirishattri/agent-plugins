---
name: blast-radius
description: Review a proposed change for indirect breakage and test the assumptions that make it safe. Use for impact analysis, risky diffs, or an explicit blast-radius review.
---

# Blast-radius review

Review an exact diff or revision for breakage beyond its direct callers. Record
the base and head revisions and any uncommitted changes. If the target changes
during review, invalidate the affected findings.

Follow the changed contract to the consumers it can break. Examples are stored
data, wire formats, other providers or languages, installed versions,
configuration, lifecycle order, concurrent actors, and retry or partial failure.
Choose the boundaries that matter for this change. A grep result alone does not
establish compatibility.

Name the assumptions on which safety depends. For each important one, find a
counterexample and the cheapest useful check. Prefer existing tests and real
public entry points. A negative check needs a positive control, so that a broken
environment cannot look like a correct rejection.

Stay within the caller's role, permitted paths and task authorization. A
read-only reviewer routes prohibited execution to the configured executor. Never
loosen a harness, use live stores, or acquire credentials to complete a review.

Report findings by severity with the failure mechanism, source location, affected
consumer and evidence. Distinguish source inspection, an executed isolated test
and observed runtime behavior. State what you cleared and why. List unresolved
assumptions and unavailable checks as unverified, with the next check to run.

Attach the report or its reference to the existing review packet. Preserve the
configured independent reviewer and current approval requirements. Agreement
between models, absence of findings, and a task's `done` state are not proof of
correctness. This review does not edit product code, close scheduler tasks,
authorize commit, push or deployment, or create another approval ledger.

When reviewing the agent-plugins source repository, include provider parity,
launch-inherited stores, packaged helpers, skill/script argument compatibility,
and mixed-version behavior when the diff touches those contracts. Do not run
unrelated suites just to enlarge the report.
