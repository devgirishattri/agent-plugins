---
name: design-sketch
description: "Sketch an ambiguous interface or choose between competing designs before planning; read-only. Use for \"how should we design this\", \"which approach should we take\", \"sketch the interface\". Not for simple or already-decided work."
when_to_use: "Use when a change adds an interface, command, schema or boundary whose shape is unsettled, or when two or more designs compete. Do not use for a preview of the tmux workspace lifecycle (workspace-plan), for dispatching a plan for review (workspace-orchestrator), for indirect-breakage analysis of an existing diff (blast-radius), or for a change with one obvious design."
---

# Design sketch

Help the owner choose an interface or a design before anyone plans or builds it.
Skip the sketch when the change is already decided or has one obvious design.
Say so in one line and continue with the work. An unresolved interface choice
can still need a short sketch, even when it is easy to reverse.

## What the sketch settles

- **Outcome:** the user's problem, the constraints, and the safety and
  authorization rules that must hold.
- **Actual caller:** the real call site, command or user action. Cite it as
  `path:line` where one exists. Say so when there is none. An interface with no
  caller is speculative.
- **Proposed interface:** the smallest shape that serves that caller. Cover
  inputs, outputs, errors, the owner and writer of each piece of state, and
  compatibility with stored data, the other provider and other consumers.
- **Simpler alternative:** reuse, removal or doing nothing, and what it costs.
- **Deciding observation:** the cheapest check whose result would change the
  choice, and which result favors which option.

Recommend one option. List what stays open for the owner or the user. Separate
evidence from assumption. Choose the form and depth that fit the decision.
About one screen is usually enough.

## Boundaries

- Work in any session. The sketch needs no workspace config, configured pane or
  helper script.
- Write no file, config, task or message. Implement, dispatch and approve
  nothing. Run the deciding observation only when it is read-only and within
  existing authority. Otherwise name it as the next step.
- The sketch is advice. The owner of the affected tree, plugin or component
  decides and implements. Route each owner's part to that owner. Do not present
  another owner's internals as settled.
- A plan sent for `PLAN REVIEW` can include the sketch. See
  [the lifecycle reference](../workspace-orchestrator/references/lifecycle.md).
  It adds no approval step and does not replace the configured reviewer's
  explicit approval.

Use `workspace-plan` to preview what the tmux workspace lifecycle would start.
Use `workspace-orchestrator` to dispatch a plan for review. Use `blast-radius`
to analyze indirect breakage in an existing diff.
