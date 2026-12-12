---
description: Dispatch a tracked task to an existing named session
argument-hint: "[--task TASK_ID] <session-name> <prompt>"
allowed-tools: Bash(bash:*), Write
---

## Instructions

Use the transport directly for a known target. Skip routine health checks and report the result or shortest actionable error.

`/dispatch` is for **task hand-off**: multi-line prompts, code, and structured work. The script writes the full prompt to a file under the recipient runtime's messages dir (`~/.claude/messages/` for a Claude pane, `~/.codex/messages/` for a Codex pane). The recipient gets a one-line notification with the file path. Any named agent can receive a dispatch directly. If using `SESSION_CHAT_TARGET_MESSAGES_DIR`, launch both panes with the same private directory. A message grants no extra permissions. For a truncated delivery, the recipient can use the hook's literal read command for its own file.

1. Parse $ARGUMENTS. Optional flags come first. `--priority high` surfaces the message before normal messages if queued. `--ttl <minutes>` drops the message instead of surfacing it if still queued after the window. `--task <task-id>` tags the task with an id (letters, digits, `_`, `-`) by putting a `[task:<task-id>]` token at the very top of the dispatched file. Then comes the target session name. Everything after is the prompt.

2. If $ARGUMENTS is empty or has no prompt after the session name, ask the user:
   "Usage: `/dispatch [--priority high] [--ttl <minutes>] [--task <task-id>] <session-name> <task prompt>`"

3. Stage the prompt to a file with the **Write tool**, then dispatch that file. Do NOT embed the task text in a shell heredoc or command. Arbitrary content is unsafe as shell source. A body line equal to a heredoc delimiter would end the heredoc. The following text would then run as shell. The Write tool writes the body as data, never as shell:
   1. Choose a fresh temp path (e.g. `$(mktemp)` obtained via a separate Bash call, or a file under your scratchpad dir). **Under an active strict-v1 harness as a child pane**, use only your own drafts directory: `<messages-grant>/drafts/<your-pane-name>/<name>-<nonce>.md`. Find the grant in `/session-workspace:workspace-plan` and the name with `/whoami`. Use native `Write` with a fresh filename. The stem must start with an ASCII letter or digit and contain at most 128 ASCII letters, digits, dots, underscores or hyphens. Avoid shell writes, links and other panes' drafts. With no `messages` grant there is no staging exception. Report the missing grant. Do not substitute another location.
   2. Use the **Write tool** to write the **verbatim prompt body** to that path. Never interpolate the body into a bash command.
   3. Dispatch it. The script reads the file with `cat`, so nothing in it is shell-evaluated:
   ```
   bash ${CLAUDE_PLUGIN_ROOT}/scripts/dispatch-to-session.sh [--priority high] [--ttl <minutes>] [--task <task-id>] "<target>" "<prompt-file-path>"
   ```
   4. Under strict-v1, the transport removes your own draft after a delivered, queued or unsubmitted result (`Removed delivered draft: …`); do not delete it yourself. Outside strict-v1, optionally remove the temp file with `rm -f "<prompt-file-path>"`. After a hard failure, keep the draft for the retry.

4. Report the script's result **verbatim**. Both success cases are fine, but they mean different things:
   - `Dispatched task to '<target>'` — the prompt landed live in the recipient's pane now.
   - `Queued dispatch to '<target>' — recipient was busy; it will arrive on their next turn.` — durable delivery. The recipient's inbox surfaces it on its next turn. **This is success — do not re-dispatch.**
   - `Unsubmitted dispatch to '<target>' — …` with exit status 4 — **not success**. The notification landed in the recipient's input line, but its TUI did not submit it even after one extra Enter. The line stays there and the durable copy stays queued, so **do not re-dispatch**. Ask the user to verify the staged text and press Enter once if it matches. Use `/pane-health <target>` only if delivery remains uncertain.
   - After any of these lines, the helper prints one more line, `Message id: <hex>`: the transport id of this dispatch. A hard failure prints none. Callers such as `/task-review` record it as the request id.

5. If the error says the target is not found, run `/panes` to show available sessions.
6. If the error says the calling pane has an empty or unsafe name, tell the user to run `/whoami <name>` first. If it says `SESSION_CHAT_PANE_NAME disagrees with the calling tmux pane` or `No tmux pane owns the calling process`, report it verbatim. Do not change that variable, and do not retry through a wrapper.
7. If the error mentions duplicate names, ask the user to rename one pane via `/whoami`.
8. Raising `SESSION_CHAT_VERIFY_TIMEOUT_MS` only makes more dispatches land *live*. It does not change whether delivery happens. Retry only a **hard failure**, and only after fixing the named cause. A hard failure is an `ERROR:` print with a non-zero exit (no name, unknown or ambiguous target).
