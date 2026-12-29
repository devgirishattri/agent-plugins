---
name: messages-clean
description: "Dry-run or delete trusted session-chat dispatch message files by age, sender, or recipient."
---

# Messages Clean

Use one literal Bash command with the inherited `SESSION_CHAT_TARGET_MESSAGES_DIR`.
If the store is missing or unexpected, stop for relaunch. Do not set or derive it.

Resolve `<PLUGIN_ROOT>` from this selected skill's installed source path: it is
the directory two levels above this `SKILL.md`. Use that absolute path; never
infer it from cwd or hardcode a marketplace cache version.

Use explicit positive durations such as `7d`, `12h`, `30m` or `60s`. The default is `7d`.
Never drop a filter or unit. If the user supplied a bare number, clarify the intended unit
before applying. A bare chat value previews seconds. A bare scheduler value previews days.

Preview first. Omit `--apply` and any prior digest. Show the normalized age, filters and
the exact candidates. The helper excludes queued files and unresolved managed dispatches.
If the preview has no candidates, report that and stop.

```bash
bash "<PLUGIN_ROOT>/scripts/clean-messages.sh" <preview filters>
```

If (and only if) `--apply` was in the user's original arguments, ask for
explicit confirmation. Use structured `request_user_input` when available;
otherwise ask a direct blocking Yes/No question. Put cancellation first and
mark it recommended. Missing or ambiguous answers cancel.

When the original arguments did not contain `--apply`, stop after the preview
and tell the user to invoke the skill again with `--apply` if they want to
delete. Do not prompt and never add `--apply` yourself.

After confirmation use the exact preview filters and the printed digest.

```bash
bash "<PLUGIN_ROOT>/scripts/clean-messages.sh" <preview filters> --apply --preview-sha256 "<printed digest>"
```

Stop if the digest is missing or the selection changed. Preview again and get fresh confirmation.
Supported filters are `--older-than`, `--sender`, and `--recipient`. Never honor
`--apply` without the separate confirmation. Report cancellation or the
deleted count and bytes.

The Codex helper refuses non-conforming message filenames or unsafe file paths
with a non-zero exit; leave those entries for inspection rather than retrying
with broader filters.

Report any warning about ambiguous pane names. The helper skips dispatches with more than
one possible `-to-` separator. Leave those files in place and keep the requested filters.
