---
description: Send a message to another named tmux pane (any session, any repo)
argument-hint: "[--task TASK_ID] <pane-name> <message>"
allowed-tools: Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/send-message.sh" *)
---

## Instructions

Use existing grants for authorized coordination. Invoke the installed helper
as one literal Bash segment. Request scoped access only if the provider
requires it for that helper. Check prior delivery before retrying.
Skip routine health checks for a known target.

Use `/send` for a new single-line message to one named agent on this tmux server. Any role can contact any other role directly. Use `/panes all` to find peers across sessions and `/reply` to answer an existing message. Use `/dispatch` for multiline or long content. The default send limit is 1024 characters.

If the recipient is busy, the helper can queue the message. Internally that returns 3. The public `/send` and `/dispatch` wrappers translate that to a normal success exit. Check the receipt before reporting live delivery.

1. Parse $ARGUMENTS. Optional flags come first. `--priority high` surfaces the message before normal messages if queued. `--ttl <minutes>` drops the message instead of surfacing it if still queued after the window. `--task <task-id>` tags the message with a task (letters, digits, `_`, `-`) by putting a `[task:<task-id>]` token at the very start of the message. `/check-replies --task <task-id>` then lists the tagged requests and replies. Then comes the target pane name. Everything after is the message.
2. Run the send script with properly quoted arguments:
   ```
   bash "${CLAUDE_PLUGIN_ROOT}/scripts/send-message.sh" [--priority high] [--ttl <minutes>] [--task <task-id>] "<target-name>" "<message>"
   ```
3. If the output says "Sent to ..." (delivered live) or "Queued to ..." (recipient busy), report success. "Queued to ..." is durable delivery. It surfaces on the recipient's next turn. "Unsubmitted to ..." (exit status 4) is **not** success: the line sits unsubmitted in the recipient's input. Do not resend. If still blocked on staged input, ask the user to verify the text and press Enter once if it matches. Use `/pane-health <target>` only if delivery remains uncertain.
4. If the error mentions newlines or length, retry with `/dispatch <target> <message>`.
5. If the error says the calling pane has an empty or unsafe name, tell the user to run `/whoami <name>` first. If it says `SESSION_CHAT_PANE_NAME disagrees with the calling tmux pane` or `No tmux pane owns the calling process`, report it verbatim. Do not change that variable, and do not retry through a wrapper.
6. If the target is not found, run `/panes` to show available targets.
7. If the error mentions duplicate names, ask the user to rename one pane via `/whoami`.
8. A busy recipient yields a "Queued to ..." result. That result is durable success, so **do not retry it**. It arrives on the recipient's next turn, and resending duplicates it. Raising `SESSION_CHAT_VERIFY_TIMEOUT_MS` only makes more sends land *live*. It does not affect delivery. Retry only a hard failure (no name, unknown or ambiguous target), and only after fixing the named cause.

For a copy that the recipient can do without, such as routine progress or a courtesy acknowledgement, see [optional task updates](../references/optional-updates.md). Its separate helper can mute and deduplicate. This command does not grant access to that helper.
