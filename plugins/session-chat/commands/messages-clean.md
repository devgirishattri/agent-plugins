---
description: Delete old dispatched message files (dry-run by default; pass --apply to actually delete)
argument-hint: "[--older-than DAYS] [--from NAME] [--to NAME] [--apply]"
allowed-tools: Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/messages-clean.sh" *)
---

## Instructions

Lead with the result. Add text only for errors or the follow-ups below. This command is destructive. Deletion needs an explicit user confirmation. The helper excludes queued files and unresolved managed dispatches.

1. **Always run the dry-run FIRST**, even when the user passed `--apply`. Run the script with `--apply` and any `--preview-sha256 HASH` stripped from `$ARGUMENTS`:
   ```
   bash "${CLAUDE_PLUGIN_ROOT}/scripts/messages-clean.sh" <ARGUMENTS without --apply and --preview-sha256>
   ```
   Relay the dry-run output. The user must see the exact candidate files that deletion would remove.

2. **If the dry-run lists zero candidates**, report that nothing matches and stop. Do not prompt.

3. **If (and only if) `--apply` was in `$ARGUMENTS`** and there is at least one candidate, use **AskUserQuestion** to confirm. Offer the options **"No, cancel" (default)** and **"Yes, delete"**. State how many files the command will delete permanently.
   - On **No/cancel** (or any non-Yes answer): report that deletion was cancelled. Do not run with `--apply`.
   - On **Yes**: re-run with the same filters plus the hash that the dry-run printed:
     ```
     bash "${CLAUDE_PLUGIN_ROOT}/scripts/messages-clean.sh" <ARGUMENTS without --apply and --preview-sha256> --apply --preview-sha256 <HASH>
     ```
     `<HASH>` is the 64-character value on the `Preview SHA256` line of the dry-run that the user confirmed. Then relay the result.
   - If the helper reports that the cleanup selection changed (the list or a file in it), it deleted nothing. Run the dry-run again, show the new preview, and ask again with **AskUserQuestion**.
   - If the dry-run prints no `Preview SHA256` line, do not run with `--apply`. Report that and stop.

4. If `--apply` was NOT passed, the run is a plain preview. After the dry-run, tell the user to re-run with `--apply` to delete. That run still asks for confirmation. Never add `--apply` yourself.
