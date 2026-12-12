---
name: messages-list
description: "List trusted session-chat dispatch message files with age, size, sender, and recipient filters."
---

# Messages List

When this skill is invoked, do not add a preamble or narrate the plan. Run the relevant script directly, then return only the formatted result or the shortest actionable message.

Resolve `PLUGIN_ROOT` from this selected skill's installed source path: it is
the directory two levels above this `SKILL.md`. Use that absolute path; never
infer it from cwd or hardcode a marketplace cache version.

Run:

```bash
bash "$PLUGIN_ROOT/scripts/list-messages.sh" <args>
```

Keep requested filters unchanged. Stop if a filter is refused. Listing accepts `--older-than 7d`, `--sender <name>` (alias `--from`), and `--recipient <name>` (alias `--to`). Use each filter once. Cleanup uses the full names. Present file, age in seconds, size in bytes, sender, and recipient. Listing preserves message bodies. Opening the mailbox can create directories, harden permissions and record its one-time migration.

Report any warning about ambiguous pane names. The helper skips dispatches with more than
one possible `-to-` separator. Leave those files in place and keep the requested filters.
