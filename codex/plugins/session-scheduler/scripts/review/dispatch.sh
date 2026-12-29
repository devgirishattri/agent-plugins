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
