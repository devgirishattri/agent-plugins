# Message files, correlations and drafts

## Recipient Format

Direct messages are submitted as:

```text
[from:<sender> pane:<pane-id> id:<id>] <message> [id:<id>]
```

Dispatch notifications are submitted as:

```text
[from:<sender> pane:<pane-id> msg:<message-file> id:<id>] dispatch (<line-count> lines) — read msg file for full task id:<id>
```

The trailing ID keeps the verification marker visible at the end of a long line.
The hook checks the path, ownership, permissions, links and delivery envelope.
For ordinary dispatches it shows `cat '<absolute-path>'` before the inline
body. `SESSION_CHAT_DISPATCH_INLINE_MAX` defaults to 6000 characters and
limits only the preview. Verify scheduler reviews with the scheduler helper.

Strict workspaces allow a literal read of a private, single-link regular file
directly in the messages grant, without symlinks or traversal. The transport
names it `<epoch>-<pid>-<id>-<sender>-to-<recipient>.md`. Your pane must
be one endpoint. The other can be outside the plan. If the separator occurs
more than once, only a unique pair of plan names qualifies. Drafts stay
under `drafts/<own-pane>/`. Own existing drafts are readable too; unrelated
messages, peer drafts, queue/archive/ledger state, subdirectories and ungranted
provider inboxes are denied. Reviewers lose their former broad store reads.
Use one literal read command, without pipes, redirection, expansion, globs,
`sed` or symlink-follow options. Recursive ancestor searches into the store are
denied; name explicit safe subdirectories. Writes still use native tools only
for own drafts. Coordinator behavior and Claude's ungated native Read remain
unchanged. Update both plugins and restart affected panes.

## Reply envelopes and task association

New message IDs use 16 lowercase hexadecimal characters from OS randomness.
Existing 8–16 character IDs remain readable. Missing or failed randomness
aborts the send or dispatch before creating its payload.

The body can start with `[re:<id>]`, then `[task:<task-id>]`, separated by one
space. Either token is optional. Task IDs contain letters, digits, `_` and `-`.
Only this leading run is interpreted; quoted tokens later in the body stay
unchanged. Repeated identical tokens collapse. Conflicting IDs or a reply
token after a task token are refused. Use the helpers to compose the envelope.

Pass `--task <task-id>` to `send-message.sh` or `dispatch-to-session.sh` to
record task association. This metadata grants no authority or task completion.
Sent-log column 8 holds the task ID. Reply-log columns 4–6 hold the task ID,
receiving pane and incoming message ID. Legacy rows remain readable.

Live sender, ID and body come from one leading transport header in the raw
prompt or decoded hook JSON `prompt`. Other JSON fields cannot supply identity.
Live JSON prompt correlation requires jq or Python. Without either decoder,
a registered prompt submission can still deliver queued messages. For a Stop
event, Perl's core JSON::PP can check re-entry. If no decoder can read the
Stop flag, queued messages remain available for the next prompt.
The file parser reads at most `SESSION_CHAT_REPLY_SCAN_BYTES`
(default 4096). If the complete envelope cannot be decided within that prefix,
it records nothing. Glued or malformed tokens end the run only when their
boundary is known.

`check-replies.sh --task ID` filters associations. One request can show several
replies with different task IDs. `verified` requires the expected sender and
recipient; legacy rows show `replied (recipient-unknown)`. Unexpected senders,
wrong recipients or missing new-row recipient context never count as answers.
Every matching row is checked, so an unexpected reply cannot hide a valid one.
An unconfirmed row does not establish task progress or liveness.

Message listing supports `<epoch>-<pid>-<id>-<from>-to-<to>.md` and the legacy
`<epoch>-<from>-to-<to>.md` format. Sender prefixes are preserved. Codex cleanup
retains its stricter admission: only the current dispatch filename format is
eligible for deletion.

## Staging files under a strict-v1 harness

Under an active strict-v1 harness, a reviewer, executor, or confined coordinator
must stage in `<validated-messages-grant>/drafts/<validated-pane-name>/`.

1. Resolve the grant and identity from the validated workspace plan or launch context.
   Use `$session-workspace:workspace-plan` if needed. Never derive or export store variables to grant access.
2. If the messages grant or native writer is unavailable, stop and report the missing capability.
   Do not truncate the reply or fall back to shell interpolation.
3. Choose a fresh filename, such as `reply-<incoming-id>-<nonce>.md`.
   The stem starts with an ASCII letter or digit and contains only ASCII letters, digits, `.`, `_`, or `-`.
   Its maximum length is 128 characters. Use the suffix `.md` or `.txt`.
4. Use native `apply_patch` to create, revise, or delete only your own draft.
   Shell staging and shell cleanup are blocked.
   Never write transport messages, other panes' drafts, or queue/archive/ledger state.
   Symlinks, hardlinks, moves, and patches mixing drafts with other files are forbidden.

Outside this harness, create a temporary directory with `mktemp -d` in a separate
shell call and use a native tool to write the file there.

Use file dispatch for multiline, long, or command-containing/quoting-sensitive
messages. For replies, always pass the incoming id through `--reply-to`. The
helper creates a separate durable transport copy. After delivery, durable queueing or
an unsubmitted result (exit 4), it can remove an eligible, unchanged own-pane draft and print
`Removed delivered draft: <path>`. Do not delete a retained draft or resend a
successful message. Set `SESSION_CHAT_KEEP_DRAFTS=1` to keep eligible drafts.

Consumption requires an owned regular single-link file with a valid draft name
and no group/other write bits. The source store, drafts parent and own directory
must be owned, non-symlink directories without group/other write permission.
The source identity and SHA-256 must remain unchanged across the checks.
These sequential checks do not isolate concurrent changes by the same user.
A `NOTE: kept draft` or cleanup warning does not change successful delivery.
Failed reads send nothing and preserve the source. After another hard failure,
keep the draft and fix the reported cause before retrying.

Temporary files outside the own-draft namespace are not consumed. Remove those
with native tools after success. Older or retained drafts have no automatic
sweep; their cleanup remains an explicit user request.

### One complete packet per reply

- Put each complete verdict, review packet, or multipart answer in one draft.
  Do not send an inline fragment followed by messages that complete it.
- Send a correction as one full replacement, naming the earlier message id.
- Keep separate short sends for distinct events: STOP, scope changes, or later
  state changes such as completed CI.
