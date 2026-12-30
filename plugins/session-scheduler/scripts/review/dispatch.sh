#!/usr/bin/env bash
# One writer for the shared review packet, independent of the short-lived
# ledger lock. Only task-review uses this namespace. Verdicts, assignment,
# cleanup and owner recovery remain free to take the actual task lock.
review_dispatch_begin() {
  local id="$1" file="$2" dir="$LOCKS_DIR/review"
  if [ ! -d "$dir" ]; then
    mkdir -m 700 "$dir" 2>/dev/null || [ -d "$dir" ] || return 1
  fi
  [ ! -L "$dir" ] && [ -O "$dir" ] || return 1
  if declare -F task_lock >/dev/null; then
    LOCKS_DIR="$dir" SESSION_SCHEDULER_LOCK_TIMEOUT_SECS=0 task_lock "$id" || return 1
  else
    LOCKS_DIR="$dir" SESSION_SCHEDULER_LOCK_TIMEOUT_SECS=0 acquire_task_lock "$id" || return 1
  fi
  REVIEW_DISPATCH_LOCK="$dir/$id.lock"
  trap '_scheduler_release_lock "$REVIEW_DISPATCH_LOCK" || echo "WARN: review dispatch lock release failed. Check status and locks before retrying." >&2' EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  # The submission's position in append-only history distinguishes a later
  # review of the same task even when actor, note and timestamp are identical.
  REVIEW_ROUND=$(jq -er '(.history | length) + (if .status == "review" then 0 else 1 end)' "$file")
}

# Capture the prompt before the transition or a dispatch-only retry. The
# packet must use these checked bytes even if the path is later replaced.
# Only records without a binding use the provider's legacy prompt reader.
review_assignment_snapshot() {
  local file="$1" status="$2" prompt="$PROMPTS_DIR/$ID.md" expected actual
  expected=$(jq -er --argjson round "$REVIEW_ROUND" --arg status "$status" \
    --arg reviewer "$REVIEWER" --arg path "$prompt" '
      select(.status == $status and (.reviewer // "") == $reviewer and
             (.history | length) + (if .status == "review" then 0 else 1 end) == $round)
      | if (.meta | type) == "object" and (.meta | has("assignment_prompt_sha256")) then
          select(.prompt_file == $path) | .meta.assignment_prompt_sha256
          | select(type == "string" and length == 64 and test("^[a-f0-9]{64}$"))
        else "" end' "$file") || return 1
  REVIEW_ASSIGNMENT_SHA="$expected"
  REVIEW_ASSIGNMENT=""
  [ -n "$expected" ] || return 0
  [ -f "$prompt" ] && [ ! -L "$prompt" ] || return 1
  if declare -F trusted_recorded_prompt_file >/dev/null; then
    trusted_recorded_prompt_file "$ID" "$prompt" >/dev/null || return 1
  fi
  # Keep the final newline through command substitution and the digest check.
  REVIEW_ASSIGNMENT=$(cat "$prompt" && printf .) || return 1
  REVIEW_ASSIGNMENT=${REVIEW_ASSIGNMENT%.}
  actual=$(printf '%s' "$REVIEW_ASSIGNMENT" | assignment_prompt_digest) || return 1
  [ "$actual" = "$expected" ] && [ -n "$REVIEW_ASSIGNMENT" ]
}

review_assignment_error() {
  echo "ERROR: cannot verify the assignment prompt for $ID. Check task-status $ID and Chat delivery. Ask the assigner to reconcile the exact prompt. Do not resend." >&2
}

# A reassignment appends history, even when the assignee stays the same.
# Check under the transition lock and again before sending a prepared packet.
review_round_current() {
  local file="$1" status="$2" offset="$3"
  jq -e --argjson round "$REVIEW_ROUND" --argjson offset "$offset" \
    --arg reviewer "$REVIEWER" --arg status "$status" --arg digest "$REVIEW_ASSIGNMENT_SHA" '
      .status == $status and (.history | length) + $offset == $round and
      (.reviewer // "") == $reviewer and
      (.meta.assignment_prompt_sha256 // "") == $digest' "$file" >/dev/null
}

# Both writers evaluate the predicate against the current file while locked.
# A late transport result must never replace a newer stamp or clear an old
# request after a verdict, reassignment or explicit owner supersession.
review_dispatch_stamp() {
  local filter="$1" guard
  shift
  guard='if .status == "review" and (.history | length) == $round and
            .reviewer == $recipient and .meta.review_supersession == null and
            ((.meta.review_dispatched_at // "") == "")
         then . else error("review changed during dispatch. Inspect task status. Do not resend") end'
  if declare -F task_update >/dev/null; then
    task_update "$ID" "$guard | $filter" --argjson round "$REVIEW_ROUND" --arg recipient "$REVIEWER" "$@"
  else
    task_jq_update "$FILE" --argjson round "$REVIEW_ROUND" --arg recipient "$REVIEWER" "$@" "$guard | $filter"
  fi
}
