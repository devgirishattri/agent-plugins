---
description: Delete a session and all its related data files (no args = interactive select; --all = wipe current project)
argument-hint: "[session-id-or-name | --all]"
allowed-tools: Bash(bash:*)
---

## Available Sessions

!`bash ${CLAUDE_PLUGIN_ROOT}/scripts/list-sessions.sh`

## Find Session

Target: **$ARGUMENTS**

!`bash ${CLAUDE_PLUGIN_ROOT}/scripts/find-or-skip.sh "$ARGUMENTS"`

## Instructions

0. **If $ARGUMENTS is `--all`**, preview the current project with this command.

   ```bash
   bash "${CLAUDE_PLUGIN_ROOT}/scripts/delete-all-sessions.sh"
   ```

   If the preview fails, lists no sessions or lacks `Preview SHA256`, report the result and stop.
   Show the project directory, eligible IDs, count and hash.
   Warn that this includes the active session and its data may be rewritten when it exits.
   Ask once with AskUserQuestion. Put **"No, cancel (Recommended)"** first as the default, then "Yes, delete all".
   For any other answer, report that deletion was cancelled and stop.

   Only after an explicit "Yes, delete all", pass the 64-character hash from that preview.

   ```bash
   bash "${CLAUDE_PLUGIN_ROOT}/scripts/delete-all-sessions.sh" --confirmed --preview-sha256 <HASH>
   ```

   If the selection changed, the helper deletes nothing. Preview again and ask for fresh confirmation.
   Otherwise report the result. Skip the remaining steps.

1. **If $ARGUMENTS is empty**: Show the available sessions from above as a numbered table. Use AskUserQuestion to let the user pick the session to delete. Include session name and ID in each option. After the selection, show the session details. Then ask for final confirmation with AskUserQuestion. List **"No, cancel (Recommended)"** FIRST as the default, then "Yes, delete it". Any answer other than an explicit "Yes, delete it" cancels.

2. **If no sessions matched**: Report that no session was found and suggest `/session-manager:session-list` to check the full ID.

3. **If multiple sessions matched**: Show the matching sessions in a table. Ask for the full UUID of one session.

4. **If exactly one session matched**: Show the session details (name, ID, project, size). Ask the user for confirmation before deleting. Use AskUserQuestion. List **"No, cancel (Recommended)"** FIRST as the default, then "Yes, delete it". Any answer other than an explicit "Yes, delete it" cancels.

5. **If the user confirms deletion**: Run the delete script with the FULL session UUID and the `--confirmed` capability flag. Pass `--confirmed` ONLY after the explicit "Yes, delete it". Without it, the script refuses (exit 2):
   ```
   bash ${CLAUDE_PLUGIN_ROOT}/scripts/delete-session.sh <full-uuid> --confirmed
   ```
   Then report what was deleted.

6. **If the user cancels**: Report that deletion was cancelled.

Pass only a full 36-character UUID (xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx) to the delete script. It rejects names and partial IDs, so resolve the UUID from the matches or the session list first.
