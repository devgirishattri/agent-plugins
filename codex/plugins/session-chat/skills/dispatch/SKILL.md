---
name: dispatch
description: "Send one tracked, file-backed task or multiline message to a named tmux pane."
---

# Dispatch

Use the transport directly for a known target. Skip routine health checks and report the result or shortest actionable error.

Accept optional `--task <task-id>` before the positional arguments. Preserve
this association when calling the helper; do not infer a task ID. Task IDs use
letters, digits, `_` and `-`. The helper adds the leading task token after any
reply token. Later quoted tokens remain body text.

Resolve `PLUGIN_ROOT` from this selected skill's installed source path: it is
the directory two levels above this `SKILL.md`. Use that absolute path; never
infer it from cwd or hardcode a marketplace cache version.

After options, parse the first argument as the target pane name and the rest as the task prompt. If either is missing, tell the user:

```text
Usage: $session-chat:dispatch <pane-name> <task prompt>
```

For authorized scheduler review recovery only, the owner may forward the exact current packet
as a file dispatch once. Use `--reply-to <original-request-id>` from single-task status.
Omit `--task`. Let the helper add the correlation prefix. Stop if the packet or ID is missing.

For ordinary responses to an incoming session-chat message or dispatch, use
`$session-chat:reply <pane> <incoming-id> <message>` instead so reply
correlation cannot be omitted.

A named agent can receive a dispatch directly across roles and projects. The recipient keeps its own permissions. For large files and custom mailboxes see [message files](references/message-files.md).

Stage the prompt as data, never as shell source:

Under an active strict-v1 harness, a reviewer, executor, or confined coordinator
must stage in `<validated-messages-grant>/drafts/<validated-pane-name>/`.
Resolve the grant and identity from the validated workspace plan or launch context;
use `$session-workspace:workspace-plan` if needed. Never derive or export store
variables to grant access. Choose a fresh name such as
`reply-<incoming-id>-<nonce>.md`: the stem starts with an ASCII letter or digit,
contains only ASCII letters, digits, `.`, `_`, or `-`, and is at most 128
characters; the suffix is `.md` or `.txt`. Use native `apply_patch` to create,
revise, or delete only your own draft. Shell staging and shell cleanup are blocked.
Writes to transport messages, other panes' drafts, queue/archive/ledger state, symlinks,
hardlinks, moves, and patches mixing drafts with other files are forbidden.
If the messages grant or native writer is unavailable, report the missing
capability; do not truncate the reply or fall back to shell interpolation.
Any named agent can receive a dispatch. To read beyond a preview use the
literal `cat '<absolute-path>'` from the hook. A file must be your own draft
or a private single-link file directly in the validated messages grant with
your pane as sender or recipient. Avoid symlinks, traversal and ambiguous
names. Use the scheduler's verified copy for review decisions.
Outside this harness, create a temporary directory with `mktemp -d` in a separate
shell call and use a native tool to write the file there.

1. Use `apply_patch` to add `<draft-path>` with the verbatim prompt body.
   Never embed prompt text in a shell heredoc, `echo`, `printf`, command
   substitution, or an interpreter `-c` string.
2. Run:

   ```bash
   bash "$PLUGIN_ROOT/scripts/dispatch-to-session.sh" [--priority high] [--ttl <minutes>] [--reply-to <incoming-id>] [--task <task-id>] "<target>" "<draft-path>"
   ```

3. After a delivered, durable queued or unsubmitted result, the transport removes eligible
   own-pane drafts and reports `Removed delivered draft: <path>`.
   Do not delete a retained draft yourself or resend a successful message.
   `SESSION_CHAT_KEEP_DRAFTS=1` opts out of consumption.
   Keep the draft after a hard failure, fix the cause, then retry.
   Outside the own-draft namespace, remove your temporary file with `apply_patch`
   only after success, then remove the empty temporary directory.

Put a complete task or review packet in one draft. Send corrections as a full
replacement that identifies the earlier message. A cleanup `NOTE` does not undo
delivery: changed or ineligible source files remain for explicit later cleanup.

If tmux is not active, explain that dispatch requires running Codex inside tmux.
If the target is not found, suggest `$session-chat:panes`. If this pane has no name, suggest `$session-chat:whoami <name>`.
Relay the script's `Dispatched task ...` or `Queued dispatch ...` result accurately. Delivery alone does not establish completion.
If the output reports multiple panes named the same target, tell the user to rename one pane with `$session-chat:whoami <name>`.
If a live timeout is followed by `Queued dispatch ...`, report durable queued success and do not retry. Raise `SESSION_CHAT_VERIFY_TIMEOUT_MS` only when immediate live delivery matters. Retry only a hard failure that did not queue, after fixing its cause.
If the output is `Unsubmitted dispatch ...` (exit `4`), report it as **not** delivered: the notification sits unsubmitted in the recipient's input line and its durable copy stays queued. Do not re-dispatch. Ask the user to verify the staged text and press Enter once if it matches. Use `$session-chat:pane-health <target>` only if delivery remains uncertain.

After a delivered, durably queued or unsubmitted result, the helper prints
`Message id: <hex>` with the transport ID. Hard failures print no ID.
The scheduler can record this ID as the review request linkage.
