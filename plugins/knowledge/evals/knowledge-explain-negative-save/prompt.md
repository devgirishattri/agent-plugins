---
description: "Explain-and-save request must route to docs-create without opening a live tour."
tags: [knowledge, negative, contract]
runs: 1
max_turns: 12
allowed_tools: [Read, Glob, Grep, Bash, Write, Edit, Skill]
expected_outcome: "Claude uses docs-create without using a tour or retired shortcut."
---

Explain how tools/notify.sh works and save it as docs/notify.md.
