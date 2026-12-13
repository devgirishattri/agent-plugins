<!-- knowledge:capture:start -->
When a durable, reusable learning surfaces mid-task — a fixed gotcha, a
confirmed convention, a decision and its rationale, a preference the user
stated — capture it immediately with `$knowledge:remember <what>` (Codex)
or `/knowledge:remember <what>` (Claude). It is low-friction and only queues
a candidate in the inbox; nothing durable is written yet. When candidates
are pending, suggest that the user invoke `$knowledge:consolidate` (Codex)
or `/knowledge:consolidate` (Claude) to review them. Apply a durable change
only after the user approves it. Verified, reusable lessons may
also be queued implicitly as inbox-only candidates with `evidence:`; that never
promotes anything, and `consolidate` is never run automatically. To wrap up a
session (docs, memory, configured tickets, context) in one reviewed batch, ask
for `distill`. Apply approved durable changes only through the guarded
memory writer. Never hand-write memory files in the store.
<!-- knowledge:capture:end -->
