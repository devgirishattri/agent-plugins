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

Use `/send` for a new single-line message to one named agent on this tmux server. Any role can contact any other role directly. Use `/panes all` to find peers across sessions and `/reply` to answer an existing message. Use `/dispatch` for multiline or long content. The default send limit is 1024 characters. The complete payload cannot exceed 9000 bytes.

If the recipient is working, its hook delivers the message after the current step. Internally that returns 3. The public `/send` and `/dispatch` wrappers translate that to a normal success exit. Check the receipt before reporting live delivery.

1. Parse $ARGUMENTS. Optional flags come first. `--priority high` surfaces the message before normal messages if queued. `--ttl <minutes>` blocks delivery after the window. Expired rows remain available for reconciliation. `--quiet` is for information that needs no action and that nobody asked for. It wakes nobody and never continues a turn. The recipient sees it with its next message or prompt. `--task <task-id>` tags the message with a task (letters, digits, `_`, `-`) by putting a `[task:<task-id>]` token at the very start of the message. `/check-replies --task <task-id>` then lists the tagged requests and replies. Then comes the target pane name. Everything after is the message.
2. Run the send script with properly quoted arguments:
   ```
   bash "${CLAUDE_PLUGIN_ROOT}/scripts/send-message.sh" [--quiet] [--priority high] [--ttl <minutes>] [--task <task-id>] "<target-name>" "<message>"
   ```
3. Report the ID and exact transport result. `Submitted` means Chat observed the wake in the transcript. The receiving hook supplies the body separately. For `Unsubmitted` or `Uncertain` (exit 4), keep the ID. Leave the composer untouched. Do not resend or press Enter. See [recovery](../references/delivery.md).
4. If the error mentions newlines or length, retry with `/dispatch <target> <message>`.
5. If the error says the calling pane has an empty or unsafe name, tell the user to run `/whoami <name>` first. If it says `SESSION_CHAT_PANE_NAME disagrees with the calling tmux pane` or `No tmux pane owns the calling process`, report it verbatim. Do not change that variable, and do not retry through a wrapper.
6. If the target is not found, run `/panes` to show available targets.
7. If the error mentions duplicate names, ask the user to rename one pane via `/whoami`.
8. `Queued` means the request is durable. To avoid duplicate work, do not retry it. Retry only after confirming a failure before enqueue and fixing the cause.

For a copy that the recipient can do without, such as routine progress or a courtesy acknowledgement, see [optional task updates](../references/optional-updates.md). Its separate helper can mute and deduplicate. This command does not grant access to that helper.
