# Bounded state check

Use this check from the verification recipe when correctness depends on the order
of events, such as concurrent actors, retries, uncertain delivery or late
results. It explores every ordering of a small set of events within stated
bounds. It is not a proof about the implementation or an approval.

## Model

State one safety invariant in terms a caller can observe. For example: "A result
from an obsolete assignment generation never changes the task."

Build the smallest deterministic model that can break it. Use no clocks,
randomness or network access in the model. Give each real operation an action.
State the bounds, such as actors, generations, steps and retries. Explore all
orderings within them, and count the states and transitions. A search that
explored zero states or zero transitions cannot pass.

Consider a separate checker or diagram only after a small pilot shows coverage
worth maintaining.

Record which function each action and guard stands for, and the revision you
read. When that code changes, the model is stale. Compare it with the code again
before you reuse its result.

## Controls

A check without both controls remains a draft.

- **Mutant control:** remove one guard in a copy of the model. The search must
  report a violation of the same invariant.
- **Legitimate control:** run a valid sequence, such as a result from the current
  generation. The model and the real implementation must both accept it.

## Replay

A violation in the model is a hypothesis. Replay its shortest sequence against
the real implementation, through public entry points in an isolated fixture.
Never replay a mutating action against live stores.

- The real code breaks the invariant: report a product bug with the sequence.
- The real code cannot perform a step, or the code changed: correct the model.
- The fixture or driver cannot reach a step: correct the harness.

Never change product code to make the check pass.

## Report

Report passed, failed, blocked or inconclusive, and what the bounds do not cover.
Keep the evidence another agent needs to repeat the check: the invariant, bounds,
counts, control and replay results, code revision with its dirty state, command,
exit status and platform. Link it from the existing review note or handoff.

## Source-checkout pilot

In the agent-plugins source checkout, session-scheduler owns the first model:
`scripts/test-scheduler-state-model.py`, relative to the checkout root. The
plugin does not install it. Run `python3 -B scripts/test-scheduler-state-model.py`
at the checkout root. Read the script for its bounds and coverage. Before you
maintain it, compare its result with the existing ambiguous-delivery and
late-completion scheduler tests.
