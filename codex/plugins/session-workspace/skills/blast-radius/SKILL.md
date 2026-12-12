---
name: blast-radius
description: Review a proposed change for indirect breakage and test the assumptions that make it safe. Use for impact analysis, risky diffs, or an explicit blast-radius review.
---

# Blast-radius review

Review the exact change against its requirements and affected callers.
Choose the evidence that would expose a consequential failure. Follow relevant
assumptions across versions, stored state, interfaces, retries or concurrency.
Use a positive control for a negative test. Route restricted checks to the executor.
Keep within authorized paths. Do not use live stores, credentials or wider privileges.

Report the location, failure mechanism, affected caller and severity of actionable findings.
Distinguish source inspection, executed tests, observed behavior and unresolved assumptions.
Reopen affected checks if the subject changes. Attach the result to the existing review.
Preserve independent approval. This review grants no edit, task closure or release authority.

For changes to this marketplace's contracts, use [plugin checks](references/plugin-changes.md).
