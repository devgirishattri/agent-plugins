# Delivery, settings and troubleshooting

## Reliability Contract

Use the inherited file grants. They do not grant tmux or process access.
Keep Codex's configured approval reviewer. Auto-review can handle eligible
requests. Avoid global rules tied to versioned cache paths. If a sandbox
denies access, check for prior effects before requesting the exact operation.


Session-chat takes a per-target lock before writing to a pane, sends text with `tmux send-keys -l`, and waits until `capture-pane -S -200` shows both the marker and the end of the line, or a newly-created `[Pasted text #N]` placeholder. Waiting for the end matters: a line that reaches the TUI in two pieces shows the header's `id:` before the tail arrives. On a timeout it sends a three-pair line-edit clear sequence (`C-e C-u`, `C-a C-k`, `C-e C-u`) for any partial paste, backs off, and retries before returning failure.

A successful `tmux send-keys Enter` only means tmux wrote the key. Codex treats fast input as a paste burst and turns an Enter that arrives inside the burst into a newline, which leaves the whole line staged in its input. So when the line sits in a composer session-chat recognizes (Codex `›`, Claude Code `❯`), it checks after Enter that the composer no longer holds the line; a transcript copy above the composer does not count. If the line is still staged, it waits `SESSION_CHAT_SUBMIT_RETRY_DELAY_MS` and presses Enter once more. It never pastes again, because that would stage a second copy. If the line is still staged after that, the wrapper prints `Unsubmitted ...` and exits `4`: the line stays in the recipient's input, the durable copy stays queued, and `$session-chat:pane-health` shows the pane as `UNSUBMITTED`.

Start every Codex agent pane that receives session-chat messages with `tui.disable_paste_burst = true` (in that pane's `config.toml`, or `codex -c tui.disable_paste_burst=true`). Codex then inserts typed characters as they arrive, so an early Enter submits the line instead of becoming a newline. The submit check stays as the fallback. The setting also changes how a human's fast paste behaves in that pane, so leave it off in panes a person types into.

Codex TUI redraws, wrapping, approval prompts, and active command output can still hide typed markers from `capture-pane`. The wrapper converts that timeout into a durable `Queued ...` success when the fallback was recorded; do not retry a queued result. Raising the verification timeout only increases the chance of immediate live delivery.

| Delivery outcome | Required action |
|---|---|
| Live delivery succeeds | Continue. Do not resend. |
| Durable `Queued ...` success | The fallback is recorded. Do not retry the message. |
| `Unsubmitted ...`, exit `4` | Not success. The line sits unsubmitted in the recipient's input and its durable copy stays queued. Do not resend. If still blocked on staged input, ask the user to verify the text and press Enter once if it matches. Check the affected pane only if still uncertain. |
| Hard failure without a queued success | Fix the reported cause before retrying. |

A delivery receipt confirms transport, not task completion.
Check the recipient's correlated reply or task evidence before reporting completion.
If that evidence is unavailable, report task completion as unverified.

For durable fallback, the sender writes the queue row and dispatch file into the recipient runtime's message directory. Codex recipients use `${CODEX_HOME:-~/.codex}/messages`; Claude recipients use `${CLAUDE_HOME:-~/.claude}/messages`. When `SESSION_CHAT_TARGET_MESSAGES_DIR` is exported in every participating pane, it becomes the shared sender and receiver mailbox root instead. Queue operations lock under that message directory so mixed Codex/Claude fallback does not depend on both runtimes sharing the same `TMPDIR`.

Session-chat uses umask `077`, enforces directories `0700` and files `0600`, and performs a one-time safe migration of an existing owner-owned, non-symlink message tree. Transport and trusted dispatch reads validate their target paths. History search scans archive files and top-level Markdown in the resolved mailbox. Dispatch files use atomic no-clobber creation and are revalidated before notification and before trusted reads.

Before a live paste, the sender writes `notices/<id>-<recipient>` in the recipient's message directory. It holds one SHA-256 digest of the recipient name and the exact line, never the text. `KNOWLEDGE_RECALL_ON_AGENT_MESSAGES=false` uses it once to recognize a genuine delivery. A failed paste withdraws it. Later sends delete expired notices and no other files. A notice that cannot be written never delays or fails a delivery.

`send-update.sh` keeps one file per optional update in `updates/`. The file name is a digest of the sender, recipient, task, assignment, event and evidence. It holds the message ID and the sending process ID, never the text. Only the sent log or the recipient's archive proves a result. A queue row or the sender's own archive row shows that a durable copy was accepted, so the update stays unconfirmed. An unsafe or damaged record proves nothing. A file expires after the archive retention only if its name and whole content are generated. After that, the same update can be sent again. Scheduler files are only read.

## Tunables

- `SESSION_CHAT_VERIFY_TIMEOUT_MS`: marker verification timeout in milliseconds. Default: `4000`.
- `SESSION_CHAT_SETTLE_MS`: delay after a successful Enter. Default: `300`.
- `SESSION_CHAT_SUBMIT_VERIFY_MS`: how long to wait, after each Enter, for the recipient's composer to stop holding the line. Default: `1000`; `0` turns the submit check off.
- `SESSION_CHAT_SUBMIT_RETRY_DELAY_MS`: pause before the single extra Enter, so a Codex paste burst has closed. Default: `250`.
- `SESSION_CHAT_SEND_MAX_LEN`: maximum `$session-chat:send` payload length. Default: `1024`.
- `SESSION_CHAT_SKIP_VERIFY`: set to `1` to skip marker verification.
- `SESSION_CHAT_KEEP_DRAFTS`: set to `1` to retain eligible own-pane drafts after
  durable dispatch. Default: `0`; read per invocation.
- `SESSION_CHAT_LOCK_TIMEOUT_MS`: how long a sender waits for a per-pane send lock. Default: auto-derived from the send budget (~4× one send) and reset whenever the lock holder changes, so fan-in to one pane queues instead of failing. When set explicitly, it is a hard cap.
- `SESSION_CHAT_SEND_RETRIES`: retry count after verify timeouts. Default: `2`.
- `SESSION_CHAT_RETRY_BACKOFF_MS`: linear retry backoff base in milliseconds. Default: `200`.
- `SESSION_CHAT_QUEUE_RECOVERY_GRACE_MS`: how long a pre-live durable queue row waits before hook recovery if the sender dies mid-send. Default: auto-derived from lock plus send budget plus 1000ms; known live-send failures mark the row ready immediately.
- `SESSION_CHAT_RECENT_ID_TTL_MS`: how long surfaced message ids suppress duplicate live arrivals. Default: `600000`.
- `SESSION_CHAT_REPLY_SCAN_BYTES`: maximum dispatch prefix bytes for reply correlation. Default: `4096`; an undecided envelope records nothing.
- `SESSION_CHAT_DISPATCH_INLINE_MAX`: maximum trusted dispatch-body characters shown inline. Default: `6000`; total hook context remains capped at `10000`.
- `SESSION_CHAT_NOTIFICATIONS`: JSON object of optional update events to booleans, read only by `send-update.sh`. Only `false` mutes an event. Default: unset, so every update is sent.
- `SESSION_CHAT_TARGET_MESSAGES_DIR`: overrides the local mailbox and every target mailbox. Export the same absolute directory in all participating panes before starting their agents; otherwise senders and receivers can resolve different queues.

## Common Failures

- `Operation not permitted` or `Permission denied` while accessing tmux: the
  sandbox blocked the tmux socket. This is not an empty pane list, an unnamed
  pane, or a missing target. Check for prior effects. Only for confirmed
  non-delivery, request scoped access for the exact installed helper if
  permitted. Never bypass a denial or replay an inner `tmux` command.
- `did not land within Xms after N attempts` followed by `Queued ...`: target was busy through all live attempts, but the message is **not lost** — it is already in the recipient's resolved durable inbox. Without `SESSION_CHAT_TARGET_MESSAGES_DIR`, the defaults are `${CODEX_HOME:-~/.codex}/messages/queue/<name>.tsv` for Codex and `${CLAUDE_HOME:-~/.claude}/messages/queue/<name>.tsv` for Claude; with the override, the queue is under `$SESSION_CHAT_TARGET_MESSAGES_DIR/queue/<name>.tsv`. Do not retry the queued message. An eligible `UserPromptSubmit` or `Stop` hook processes the prefix that fits its output budget. Overflow waits for later hooks. An interruption after output and before cleanup can replay a row. Raise `SESSION_CHAT_VERIFY_TIMEOUT_MS` or `SESSION_CHAT_SEND_RETRIES` only when immediate live landing matters.
- `landed in the recipient's input line but was not submitted` followed by `Unsubmitted ...`: the recipient's TUI kept the line staged through two Enters. The message is **not lost**: it is in the input line and in the durable inbox, and `$session-chat:pane-health` shows `UNSUBMITTED`. If still blocked on staged input, ask the user to verify the text and press Enter once if it matches. Do not resend.
- `timed out waiting for send lock`: if `SESSION_CHAT_LOCK_TIMEOUT_MS` is set, that value is treated as an absolute cap.
- `pane 'X' is at a shell prompt`: the recipient's agent exited; the message would have been executed by their shell. Restart the agent in that pane (set `SESSION_CHAT_ALLOW_SHELL_TARGET=1` only for deliberate shell targets, e.g. tests).
- `Multiple panes named X`: rename one pane with `$session-chat:whoami <name>` in that pane.
- `No pane named X`: run `$session-chat:panes all` and confirm the recipient has a unique registered name; use `$session-chat:whoami <name>` there if SessionStart auto-naming did not provide one.
- `$session-chat:send only supports single-line messages`: use `$session-chat:dispatch`.
- `$session-chat:send payload exceeds ... characters`: use `$session-chat:dispatch`.

## Message Files

Use `$session-chat:messages-list` to inspect trusted dispatch message files in `${SESSION_CHAT_TARGET_MESSAGES_DIR:-${CODEX_HOME:-~/.codex}/messages}`. Cleanup requires the launch-inherited absolute `SESSION_CHAT_TARGET_MESSAGES_DIR`, including for a preview.
Confirm the exact preview before using `--apply` and its digest.
Listing and cleanup skip ambiguous sender and recipient names and warn. Never widen a filter to recover them.

## Priorities and TTL

`$session-chat:send` and `$session-chat:dispatch` accept `--priority high` (a queued message surfaces before normal ones when the recipient drains its inbox — use for abort signals and gating decisions) and `--ttl <minutes>` (a message still queued after the window is dropped unsurfaced — use for time-sensitive pings, never for tasks that must eventually run).

## Related operations

- `$session-chat:message-search <pattern> [--days N] [--peer NAME]` searches archive rows and matching dispatch bodies. Archiving is best effort. Excerpts contain up to 200 characters. Retention runs on append (30 days by default). `--peer` filters only archive rows.
- `$session-chat:check-replies [--pending] [--since MIN] [--task TASK_ID]`: which sent messages have confirmed correlated replies. Use `$session-chat:reply <pane> <id> <message>` for responses; it generates `[re:<id>]` automatically. An unconfirmed row is not evidence that the peer still has an active task.
- `$session-chat:pane-health [name] [--all]` checks liveness, location, staged input, inbox backlog and send locks on request or when delivery is uncertain. For a stuck message, check the named recipient. Skip routine scans and polling.

## Reinstalling Source Changes

This source tree may be newer than the running Codex plugin cache. To make the running registry pick up this version after publishing or local marketplace refresh, run:

```bash
codex plugin marketplace upgrade girishattri-plugins
```

Verify the installed version with `codex plugin list --json` and check that the
intended skills and hooks are visible in the running session. Start a new Codex
session if content remains stale; review changed hook trust separately. Plugin
refresh does not replace launch-inherited environment, which requires relaunch.
Inspect `$HOME/.codex/plugins/cache/girishattri-plugins/session-chat/` only when
diagnosing installed contents; never patch that cache manually.
