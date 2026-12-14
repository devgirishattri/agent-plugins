---
description: Dry-run or delete trusted session-chat dispatch message files
argument-hint: "[--older-than 7d] [--sender name] [--recipient name] [--apply]"
---

## Instructions

1. Resolve `PLUGIN_ROOT` from the installed plugin source containing this
   command reference. Do not infer it from cwd or hardcode a cache version.

2. Use explicit positive durations such as `7d`, `12h`, `30m` or `60s`. The
   default is `7d`. Never drop a filter or unit. If the user supplied a bare
   number, clarify the intended unit before applying.
3. Preview first. Strip `--apply` and any prior digest from `$ARGUMENTS`. Show
   the normalized age, the filters and the exact candidates. If the preview
   has no candidates, report that and stop.

   ```bash
   bash "$PLUGIN_ROOT/scripts/clean-messages.sh" <preview filters>
   ```

4. If (and only if) `--apply` was in the user's original arguments, ask for
   explicit Yes/No confirmation using structured `request_user_input` when
   available in the current mode, or a direct blocking question otherwise.
   Put cancellation first and mark it recommended; default, missing, or
   ambiguous answers cancel.
5. Only after that explicit Yes, run the exact preview filters with the
   printed digest:

   ```bash
   bash "$PLUGIN_ROOT/scripts/clean-messages.sh" <preview filters> --apply --preview-sha256 "<printed digest>"
   ```

6. If the digest is missing or the selection changed, stop. Preview again and
   get fresh confirmation.
7. If the original arguments did not contain `--apply`, stop after the preview,
   tell the user how to request deletion, and never add `--apply` yourself.
8. Never infer confirmation from the original `--apply`. Report cancellation or the deleted count and bytes.
