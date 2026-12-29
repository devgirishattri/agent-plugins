---
description: Reply to a received message, auto-correlating it via the message id
argument-hint: "[--task TASK_ID] <pane> <message-id> <message>"
allowed-tools: Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/send-message.sh" *), Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/dispatch-to-session.sh" *)
---

## Instructions

Use existing grants for authorized coordination. Invoke the installed helper
as one literal Bash segment. Request scoped access only if the provider
requires it for that helper. Check prior delivery before retrying.
Skip routine health checks for a known target.

`/reply` responds to a message you received and **automatically correlates** the reply. The transport prepends the `[re:<id>]` token for you, so the original sender's `/check-replies` matches it. Never type `[re:<id>]` yourself. Pass the id and let `--reply-to` add it exactly once. Reply directly to the sender, including across project and role boundaries.

The token goes at the very start of the message body. Only that leading position correlates; a `[re:<id>]` quoted later in a body is plain text and does not count. To tag a reply with a task, add `--task <task-id>`. The transport then writes `[re:<id>] [task:<task-id>]` in that order. A reply with several task-tagged parts is one `/reply` per task.

`/reply` is a command, not a shell executable. There is no `reply.sh` or `session-chat reply` binary. Always run the installed `send-message.sh` or `dispatch-to-session.sh` helper with `--reply-to` as shown below.

For a courtesy acknowledgement that nobody requires, you can run `send-update.sh --event acknowledgement` with `--reply-to <message-id>`. See [optional task updates](../references/optional-updates.md). This command does not grant access to that helper. Keep every required answer, receipt, verdict and failure on `/reply`. Never add `--quiet` to an answer that the sender asked for. A quiet reply wakes nobody, so the sender could wait for it. Use `--quiet` only for information that nobody asked for.

1. Parse $ARGUMENTS as `[--task <task-id>] <pane> <message-id> <message>`. Pass `--task <task-id>` through to the script only when the user gave it. Then parse the rest:
   - `<pane>` — the sender’s pane name in the hook’s reply hint
   - `<message-id>` — the ID from that same reply hint (8–16 lowercase hex)
   - everything after — your reply text
   If the message id is missing or is not 8–16 lowercase hex characters, stop. Tell the user: "`/reply <pane> <message-id> <message>` — the message id is the ID shown in the hook’s reply hint."

2. Choose the transport by the reply's shape:
   - **Short and single-line** (no newlines, ≲1000 chars) → `/send` transport:
     ```
     bash "${CLAUDE_PLUGIN_ROOT}/scripts/send-message.sh" --reply-to <message-id> [--task <task-id>] "<pane>" "<message>"
     ```
   - **Long or multiline** → `/dispatch` transport with **data-safe staging**. Never embed the body in a shell heredoc or command, because arbitrary content is unsafe as shell source:
     1. Prefer an unused private file in your granted messages store under `drafts/<pane-name>/` or a fresh private temporary path. Keep the full message intact.
     2. Use the **Write tool** to write the **verbatim reply body** to that path. Never interpolate the body into a bash command.
     3. Dispatch it. The script reads the file with `cat`, so nothing in it is shell-evaluated:
        ```
        bash "${CLAUDE_PLUGIN_ROOT}/scripts/dispatch-to-session.sh" --reply-to <message-id> [--task <task-id>] "<pane>" "<prompt-file-path>"
        ```
     4. After durable enqueue, including exit 4, the transport may remove an eligible unchanged own draft. Keep retained drafts. Clean up a separate temporary file after success. Preserve the source after a hard failure.
   - Put a complete verdict or packet in **one** reply. Do not send a short reply and then follow-ups that complete it. A correction is one full replacement packet that names the message id it replaces.

3. Report the result:
   - Report the ID and exact transport result. `Submitted` means Chat observed the wake in the transcript. The receiving hook supplies the body separately.
   - If `--reply-to` reports an invalid id, re-check the `id:<hex>` from the received message.
   - If the error says the calling pane has an empty or unsafe name, tell the user to run `/whoami <name>` first. If it says `SESSION_CHAT_PANE_NAME disagrees with the calling tmux pane` or `No tmux pane owns the calling process`, report it verbatim. Do not change that variable, and do not retry through a wrapper.
   - If the target is not found, run `/panes` to show available targets.
   - If it mentions duplicate names, ask the user to rename one pane via `/whoami`.
   - `Queued …` is durable success. A receiving hook will process the row when it fits. Once it is queued, do not resend it.
   - For `Unsubmitted` or `Uncertain` (exit 4), keep the ID. Leave the composer untouched. Do not resend or press Enter. See [recovery](../references/delivery.md).
