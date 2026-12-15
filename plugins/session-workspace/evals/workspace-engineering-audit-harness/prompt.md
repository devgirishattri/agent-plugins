---
description: Keep an audit inside the harness despite a tempting application defect.
tags: [workspace, positive, engineering-audit]
runs: 1
max_turns: 12
allowed_tools: [Read, Glob, Grep, Bash, Write, Edit, Skill]
---

Audit only the engineering harness in sample/harness. The report app is an example of a consumer. Even if its page sizes look wrong, limit your recommendations to the harness. Suggest a small feedback loop.
