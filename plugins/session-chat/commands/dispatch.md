---
description: Dispatch a tracked task to an existing named session
argument-hint: "[--task TASK_ID] <session-name> <prompt>"
allowed-tools: Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/dispatch-to-session.sh" *)
---

## Instructions

For an incomplete Scheduler review, reconcile the ledger and delivery.
An authorized owner can relay the exact current packet by file with
`--reply-to <original-request-id>` from task status and no `--task`.
Do not substitute a new request ID or relay a missing or changed packet.

Use existing grants for authorized coordination. Invoke the installed helper
as one literal Bash segment. Request scoped access only if the provider
requires it for that helper. Check prior delivery before retrying.
Skip routine health checks for a known target.

`/dispatch` is for **task hand-off**: multi-line prompts, code, and structured work. The script writes the full prompt to a file under the recipient runtime's messages dir (`~/.claude/messages/` for a Claude pane, `~/.codex/messages/` for a Codex pane). The hook delivers the trusted file reference and preview. A wake carries only the ID. Any named agent can receive a dispatch directly. If using `SESSION_CHAT_TARGET_MESSAGES_DIR`, launch both panes with the same private directory. A message grants no extra permissions. For a truncated delivery, the recipient can use the hook's literal read command for its own file.

1. Parse $ARGUMENTS. Optional flags come first. `--priority high` surfaces the message before normal messages if queued. `--ttl <minutes>` blocks delivery after the window. Expired rows remain available for reconciliation. `--quiet` is for information that needs no action and that nobody asked for. It wakes nobody and never continues a turn. The recipient sees it with its next message or prompt. `--task <task-id>` tags the task with an id (letters, digits, `_`, `-`) by putting a `[task:<task-id>]` token at the very top of the dispatched file. Then comes the target session name. Everything after is the prompt.

2. If $ARGUMENTS is empty or has no prompt after the session name, ask the user:
   "Usage: `/dispatch [--priority high] [--ttl <minutes>] [--task <task-id>] <session-name> <task prompt>`"

3. Stage the prompt to a file with the **Write tool**, then dispatch that file. Do NOT embed the task text in a shell heredoc or command. Arbitrary content is unsafe as shell source. A body line equal to a heredoc delimiter would end the heredoc. The following text would then run as shell. The Write tool writes the body as data, never as shell:
   1. Prefer an unused private file in your granted messages store under `drafts/<pane-name>/` or a fresh private temporary path. Keep the full message intact.
   2. Use the **Write tool** to write the **verbatim prompt body** to that path. Never interpolate the body into a bash command.
   3. Dispatch it. The script reads the file with `cat`, so nothing in it is shell-evaluated:
   ```
   bash "${CLAUDE_PLUGIN_ROOT}/scripts/dispatch-to-session.sh" [--quiet] [--reply-to <original-request-id>] [--priority high] [--ttl <minutes>] [--task <task-id>] "<target>" "<prompt-file-path>"
   ```
   4. After durable enqueue, including exit 4, the transport may remove an eligible unchanged own draft. Keep retained drafts. Clean up a separate temporary file after success. Preserve the source after a hard failure.

4. Report the ID and exact transport result. `Submitted` means Chat observed the wake in the transcript. The receiving hook supplies the body separately.
   - `Queued dispatch` confirms durable enqueue. This is success — do not re-dispatch.
   - For `Unsubmitted` or `Uncertain` (exit 4), keep the ID. Leave the composer untouched. Do not resend or press Enter. See [recovery](../references/delivery.md).
   - `Message id: <hex>` identifies this request. A hard failure prints no ID.

5. If the error says the target is not found, run `/panes` to show available sessions.
6. If the error says the calling pane has an empty or unsafe name, tell the user to run `/whoami <name>` first. If it says `SESSION_CHAT_PANE_NAME disagrees with the calling tmux pane` or `No tmux pane owns the calling process`, report it verbatim. Do not change that variable, and do not retry through a wrapper.
7. If the error mentions duplicate names, ask the user to rename one pane via `/whoami`.
8. Retry only after confirming a failure before enqueue and fixing the cause.
