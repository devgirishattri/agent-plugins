#!/usr/bin/env bash
# task-review.sh — Move an assigned scheduler task to review
# The assigned executor calls this when work is ready for audit, with
# a note such as a commit SHA. The reviewer then runs task-done (approve) or
# task-block (reject).
# Usage: task-review.sh <task-id> [--force] <note>
# Supported platforms: macOS, Linux
set -uo pipefail

source "$(dirname "$0")/lib.sh"

contract_route_if_needed "review" "${1:-}" "$@"

if [ "$#" -lt 2 ]; then
  sched_diag_emit reason=sched.argv.usage task="${1:-}" lib=0
  echo "ERROR: Usage: task-review.sh <task-id> [--force] <note>   (note required, e.g. a commit SHA)" >&2
  exit 1
fi

require_jq || exit 1
ACTOR=$(resolve_pane_actor) || exit 1
sched_diag_reset
ensure_dirs || { sched_diag_emit; exit 1; }



ID="$1"
shift
if [ "${1:-}" = "--force" ]; then
  SESSION_SCHEDULER_FORCE=1; export SESSION_SCHEDULER_FORCE
  shift
fi
NOTE="$*"
if [ -z "$NOTE" ]; then
  sched_diag_emit reason=sched.argv.usage task="${1:-}" lib=0
  echo "ERROR: Usage: task-review.sh <task-id> [--force] <note>   (note required, e.g. a commit SHA)" >&2
  exit 1
fi
validate_task_id "$ID" || { sched_diag_emit task="$ID"; exit 1; }
FILE=$(task_file "$ID") || exit 1
[ -f "$FILE" ] || { echo "ERROR: Task not found: $ID" >&2; sched_diag_emit reason=sched.task.not_found task="$ID" lib=0; exit 1; }

source "$SCHEDULER_SCRIPTS_DIR/review/dispatch.sh" || exit 1
if ! review_dispatch_begin "$ID" "$FILE"; then
  echo "ERROR: review dispatch busy or unavailable. Check task status and delivery. Do not resend." >&2
  exit 1
fi

REVIEWER=$(jq -r '.reviewer // empty' "$FILE")
CURRENT_STATUS=$(jq -r '.status // ""' "$FILE")
if [ "$CURRENT_STATUS" = review ] && [ "$(jq -r '.stage // empty' "$FILE")" = execute ] &&
    [ -n "$REVIEWER" ] && [ "$ACTOR" != "$(jq -r '.assignee // empty' "$FILE")" ]; then
  echo "ERROR: only the assigned executor may retry reviewer delivery." >&2
  exit 1
fi
# Check before even migrating an earlier failed attempt. A completed delivery
# needs no prompt and still follows the duplicate-suppression path below.
REVIEW_FROM_STATUS="$CURRENT_STATUS"
REVIEW_DISPATCHED_AT=$(jq -r '
  if (.meta | type) == "object" and (.meta | has("review_dispatched_at"))
  then .meta.review_dispatched_at else .review_dispatched_at end // empty' "$FILE") || exit 1
if { [ "$CURRENT_STATUS" != review ] || [ -z "$REVIEW_DISPATCHED_AT" ]; } &&
    ! review_assignment_snapshot "$FILE" "$REVIEW_FROM_STATUS"; then
  review_assignment_error
  exit 1
fi

# Canonical review-delivery state lives under .meta so Claude and Codex can
# safely retry one another's hand-offs. Older Codex releases wrote these keys
# at the task root. Migrate those aliases only when the canonical key is
# absent (an explicit canonical null means a newer assignment cleared it),
# then remove every legacy alias in the same atomic rewrite.
sched_diag_reset
# A current record needs no migration. A refused review must leave it intact.
if jq -e '(.meta | type != "object") or (.meta | has("review_last_dispatch_attempt_at"))
    or (keys | any(test("^review_(prompt_file|dispatched_at|dispatch_status|dispatch_attempt_at|last_dispatch_attempt_at|dispatch_attempts|dispatch_error)$")))' "$FILE" >/dev/null; then
  task_jq_update "$FILE" '
    if .meta.review_supersession != null then error("a superseded review is terminal") else . end
    | (.meta | if type == "object" then . else {} end) as $meta
    | .meta = $meta
    | .meta.review_prompt_file =
        (if (.meta | has("review_prompt_file")) then .meta.review_prompt_file
         else (.review_prompt_file // null) end)
    | .meta.review_dispatched_at =
        (if (.meta | has("review_dispatched_at")) then .meta.review_dispatched_at
         else (.review_dispatched_at // null) end)
    | .meta.review_dispatch_attempt_at =
        (if (.meta | has("review_dispatch_attempt_at")) then .meta.review_dispatch_attempt_at
         elif (.meta | has("review_last_dispatch_attempt_at")) then .meta.review_last_dispatch_attempt_at
         else (.review_dispatch_attempt_at // .review_last_dispatch_attempt_at // null) end)
    | .meta.review_dispatch_attempts =
        (if (.meta | has("review_dispatch_attempts")) then .meta.review_dispatch_attempts
         else (.review_dispatch_attempts // null) end)
    | .meta.review_dispatch_error =
        (if (.meta | has("review_dispatch_error")) then .meta.review_dispatch_error
         else (.review_dispatch_error // null) end)
    | .meta.review_dispatch_status =
        (if (.meta | has("review_dispatch_status")) then .meta.review_dispatch_status
         elif (.review_dispatch_status // "") != "" then .review_dispatch_status
         elif (.meta.review_dispatched_at // "") != "" then "delivered"
         else null end)
    | del(.meta.review_last_dispatch_attempt_at,
          .review_prompt_file, .review_dispatched_at,
          .review_dispatch_status, .review_dispatch_attempt_at,
          .review_last_dispatch_attempt_at, .review_dispatch_attempts,
          .review_dispatch_error)
  ' || {
    echo "ERROR: Could not normalize review dispatch metadata for task $ID." >&2
    sched_diag_emit committed=false task="$ID"
    exit 1
  }
fi
sched_diag_residual committed=false task="$ID"

RETRY_REVIEW_DISPATCH=0
RV_COMMITTED=true
REVIEW_REQUEST_NOTE="$NOTE"

# A failed automatic reviewer dispatch happens after the legal assigned->review
# transition. Permit a later task-review call to retry only that missing
# dispatch, without inventing a review->review transition or duplicate history
# event. A task that was already dispatched remains protected by the normal
# lifecycle check.
if [ "$CURRENT_STATUS" = "review" ]; then
  if [ -n "$REVIEW_DISPATCHED_AT" ]; then
    echo "Task $ID is already in review and was dispatched to its reviewer at $REVIEW_DISPATCHED_AT."
    echo "Not re-dispatching because that would duplicate reviewer delivery."
    exit 0
  elif [ -n "$REVIEWER" ] && [ "$REVIEWER" != "$ACTOR" ]; then
    RETRY_REVIEW_DISPATCH=1
    RV_COMMITTED=false
    STORED_REVIEW_NOTE=$(jq -r '[.history[]? | select(.event == "review")][-1].note // empty' "$FILE")
    [ -n "$STORED_REVIEW_NOTE" ] && REVIEW_REQUEST_NOTE="$STORED_REVIEW_NOTE"
  else
    echo "ERROR: Task $ID is already in review and has no pending external reviewer dispatch." >&2
    echo "Resolve it with task-done/task-block instead of creating another review event." >&2
    sched_diag_emit reason=sched.transition.illegal committed=false task="$ID" lib=0
    exit 1
  fi
fi
if [ "$RETRY_REVIEW_DISPATCH" = 0 ]; then
  sched_diag_reset
  append_history_update "$FILE" "review" "review" "$ACTOR" "$NOTE" || {
    if [ "$SCHED_WRITE_UNCERTAIN" = 1 ]; then sched_transition_failed "$ID" ""; fi
    sched_diag_emit committed="$(sched_commit_state)" task="$ID"
    exit 1
  }
  sched_diag_residual task="$ID"
fi

# With the request at the reviewer, the assigner has nothing to do until the
# verdict, which notifies them. The ledger already shows the review. Tell them
# only when no reviewer has the request and the task is still in review.
tell_assigner() {
  [ "$RETRY_REVIEW_DISPATCH" -eq 0 ] && [ "$REVIEW_DISPATCHED" -eq 0 ] && [ -n "$ASSIGNER" ] && [ "$ASSIGNER" != "?" ] &&
    [ "$ASSIGNER" != "$ACTOR" ] && [ "$(jq -r .status "$FILE" 2>/dev/null)" = review ] || return 0
  TASK_NAME=$(jq -r '.name // ""' "$FILE")
  ACK_FIRST_LINE="task $ID ($TASK_NAME) ready for REVIEW by $ACTOR: $NOTE"
  if ! session_chat_ack "$ASSIGNER" "$ID" "review" "$ACK_FIRST_LINE"; then
    echo "WARN: Durable assigner notification failed after task $ID reached review; reviewer routing proceeds independently (task remains in review)." >&2
    echo "Do NOT rerun task-review or use --force to repair the assigner notification." >&2
  fi
  sched_diag_reset
  # shellcheck disable=SC2034  # consumed by sched_diag_ack_report
  SCHED_LAST_ACK_RECORD=ok
  record_last_ack "$FILE" "review" "$ASSIGNER" "$SESSION_CHAT_ACK_STATUS" "$SESSION_CHAT_ACK_FILE" || {
    # shellcheck disable=SC2034  # consumed by sched_diag_ack_report
    SCHED_LAST_ACK_RECORD=failed
  }
  sched_diag_ack_report "$RV_COMMITTED" "$ID"
}

ASSIGNER=$(jq -r '.assigner // ""' "$FILE")
REVIEW_DISPATCHED=0
RV_RECOVERY="Check task-status $ID and Chat delivery. Recipient receipt is unconfirmed. Do not resend."
if [ -n "$REVIEWER" ] && [ "$REVIEWER" != "$ACTOR" ]; then
  CHAT_ROOT=$(session_chat_root 2>/dev/null || true)
  if [ -n "$CHAT_ROOT" ]; then
    REVIEW_PROMPT="$PROMPTS_DIR/${ID}-review.md"
    ORIGINAL_PROMPT=$(jq -r '.prompt_file // empty' "$FILE")
    TRUSTED_ORIGINAL_PROMPT=$(trusted_recorded_prompt_file "$ID" "$ORIGINAL_PROMPT" 2>/dev/null || true)
    TASK_NAME=$(jq -r '.name // ""' "$FILE")
    SCHEDULER_HOME_RECORDED=$(jq -r '.meta.scheduler_home // .scheduler_home // empty' "$FILE")
    [ -n "$SCHEDULER_HOME_RECORDED" ] || SCHEDULER_HOME_RECORDED=$(absolute_existing_dir "$SCHEDULER_DIR")
    CONTEXT_HOME_RECORDED=$(jq -r '.meta.context_home // .context_home // empty' "$FILE")
    CONTEXT_NAME=$(jq -r '.meta.context // empty' "$FILE")
    HANDOFF_FILE=$(jq -r '.meta.handoff_file // empty' "$FILE")
    CONTEXT_NAME_ARG=""
    if [ -n "$CONTEXT_NAME" ]; then
      CONTEXT_NAME_ARG=$(printf '%q' "$CONTEXT_NAME")
    fi
    KIND=$(review_packet_kind "$FILE" "$ACTOR")
    umask 077
    {
      if [ "$KIND" = feedback ]; then
        printf 'Ordinary feedback for task %s (no independent approval)\n' "$ID"
      else
        printf 'Review task ID: %s\n' "$ID"
      fi
      printf 'Task name: %s\n' "$TASK_NAME"
      printf 'Reviewer: %s\n' "$REVIEWER"
      if [ -n "$CONTEXT_NAME" ]; then
        printf 'Shared context home (provenance): %s\n\n' "$CONTEXT_HOME_RECORDED"
      fi
      printf 'Review request: %s\n' "$REVIEW_REQUEST_NOTE"
      printf '\nAudit the completed work independently.\n'
      packet_contract_block "$SCHEDULER_HOME_RECORDED"
      if [ "$KIND" = git ]; then
        printf '%s\n' 'Verify the reviewed Git change independently. Approve only with APPROVE <subject> <current-request-id> <evidence> using the request from task-status.'
      fi
      printf '\nApprove with either provider form:\n'
      printf 'Codex:  $session-scheduler:task-done %s <audit note>\n' "$ID"
      printf 'Claude: /session-scheduler:task-done %s <audit note>\n' "$ID"
      printf '\nReject with either provider form:\n'
      printf 'Codex:  $session-scheduler:task-block %s <reason>\n' "$ID"
      printf 'Claude: /session-scheduler:task-block %s <reason>\n' "$ID"
      if [ -n "$CONTEXT_NAME_ARG" ]; then
        printf '\nLoad the shared context with either provider form:\n'
        printf 'Codex:  $knowledge:context-load %s\n' "$CONTEXT_NAME_ARG"
        printf 'Claude: /knowledge:context-load %s\n' "$CONTEXT_NAME_ARG"
      fi
      if [ -n "$HANDOFF_FILE" ]; then
        printf '\n## Handoff\nAuto handoff (read it first): %s\n' "$HANDOFF_FILE"
        printf 'It lives under the shared scheduler home above; the same inherited-environment\n'
        printf 'contract applies. Read the file directly — it is not a knowledge context snapshot.\n'
      fi
      if [ -n "$REVIEW_ASSIGNMENT" ]; then
        printf '\n## Original assignment\n\n%s' "$REVIEW_ASSIGNMENT"
      elif [ -n "$TRUSTED_ORIGINAL_PROMPT" ]; then
        printf '\n## Original assignment\n\n'
        cat "$TRUSTED_ORIGINAL_PROMPT"
      elif [ -n "$ORIGINAL_PROMPT" ]; then
        printf '\n## Original assignment\n\n(unavailable: stored prompt_file failed safety checks)\n'
      fi
    } > "$REVIEW_PROMPT"; PACKET_RC=$?
    if [ "$PACKET_RC" -ne 0 ]; then
      rm -f "$REVIEW_PROMPT" 2>/dev/null || true
      echo "WARN: could not write the review packet; no reviewer dispatch was attempted. Task is in review; do not replay the transition. Fix the cause and retry reviewer dispatch only." >&2
      sched_diag_emit reason=sched.review.packet_write_failed committed="$RV_COMMITTED" nfor=reviewer_request task="$ID" lib=0
    else
    # Record the exact normalized packet with the request. Without a digest,
    # ordinary dispatch can still proceed but supersession is disabled.
    REVIEW_SHA=$(python3 -I -B "$SCHEDULER_SCRIPTS_DIR/review/evidence.py" --packet-digest "$REVIEW_PROMPT" 2>/dev/null) || REVIEW_SHA=""
    review_round_current "$FILE" review 0 || { review_assignment_error; exit 1; }
    DISPATCH_OUTPUT=$(SESSION_CHAT_TASK_NOTICE="$(notice_mark "$FILE" "$ID" review) $REVIEW_PROMPT" bash "$CHAT_ROOT/scripts/dispatch-to-session.sh" "$REVIEWER" "$REVIEW_PROMPT")
    DISPATCH_RC=$?
    REVIEW_REQUEST_ID=""
    if [ "$(printf '%s\n' "$DISPATCH_OUTPUT" | grep -cE '^Message id: [a-f0-9]{8,16}$')" = "1" ]; then
      REVIEW_REQUEST_ID=$(printf '%s\n' "$DISPATCH_OUTPUT" | grep -E '^Message id: [a-f0-9]{8,16}$' | sed 's/^Message id: //')
    fi
    # Status 4 (unsubmitted) is recorded as queued: its durable copy is queued,
    # and a retry would duplicate it.
    if [ "$DISPATCH_RC" -eq 0 ] || [ "$DISPATCH_RC" -eq 3 ] || [ "$DISPATCH_RC" -eq "$SESSION_CHAT_UNSUBMITTED" ]; then
      REVIEW_DISPATCHED=1
      NOW=$(now_iso)
      [ "$DISPATCH_RC" -eq "$SESSION_CHAT_UNSUBMITTED" ] && sched_warn_unsubmitted "$REVIEWER" "review packet"
      case "$DISPATCH_RC:$DISPATCH_OUTPUT" in
        3:*|4:*) REVIEW_DISPATCH_STATUS="queued" ;;
        *"Queued dispatch"*|*"Queued to "*|*"Submitted dispatch wake"*) REVIEW_DISPATCH_STATUS="queued" ;;
        *) REVIEW_DISPATCH_STATUS="delivered" ;;
      esac
      sched_diag_reset
      review_dispatch_stamp \
        '(.meta //= {})
         | .meta.review_prompt_file=$prompt
         | .meta.review_dispatched_at=$now
         | .meta.review_dispatch_status=$status
         | .meta.review_dispatch_attempt_at=$now
         | .meta.review_dispatch_attempts=(if (.meta.review_dispatch_attempts | type) == "number" then .meta.review_dispatch_attempts + 1 else 1 end)
         | .meta.review_dispatch_error=null
         | .meta.review_packet_sha256=(if $rid == "" or $sha == "" then null else $sha end)
         | .meta.review_request_msg_id=(if $rid == "" then null else $rid end)
         | (if $rid == "" then . else .meta.sent_review_requests+=[$rid] end)
         | del(.meta.review_last_dispatch_attempt_at,
               .review_prompt_file, .review_dispatched_at,
               .review_dispatch_status, .review_dispatch_attempt_at,
               .review_last_dispatch_attempt_at, .review_dispatch_attempts,
               .review_dispatch_error)' --arg prompt "$REVIEW_PROMPT" --arg now "$NOW" --arg status "$REVIEW_DISPATCH_STATUS" --arg rid "$REVIEW_REQUEST_ID" --arg sha "$REVIEW_SHA" || {
        echo "ERROR: recording review_dispatched_at FAILED for task $ID. $RV_RECOVERY" >&2
        sched_diag_emit reason=sched.review.record_failed committed="$RV_COMMITTED" nfor=reviewer_request nobs="$REVIEW_DISPATCH_STATUS" npers=unknown task="$ID" request="$REVIEW_REQUEST_ID"
        exit 1
      }
      [ -n "$DISPATCH_OUTPUT" ] && printf '%s\n' "$DISPATCH_OUTPUT"
    else
      NOW=$(now_iso)
      DISPATCH_ERROR="session-chat dispatch failed (rc=$DISPATCH_RC)"
      sched_diag_reset
      review_dispatch_stamp \
        '(.meta //= {})
         | .meta.review_prompt_file=$prompt
         | del(.meta.review_dispatched_at)
         | .meta.review_dispatch_status="failed"
         | .meta.review_dispatch_attempt_at=$now
         | .meta.review_dispatch_attempts=(if (.meta.review_dispatch_attempts | type) == "number" then .meta.review_dispatch_attempts + 1 else 1 end)
         | .meta.review_dispatch_error=$error
         | del(.meta.review_packet_sha256) | .meta.review_request_msg_id=null
         | del(.meta.review_last_dispatch_attempt_at,
               .review_prompt_file, .review_dispatched_at,
               .review_dispatch_status, .review_dispatch_attempt_at,
               .review_last_dispatch_attempt_at, .review_dispatch_attempts,
               .review_dispatch_error)' --arg prompt "$REVIEW_PROMPT" --arg now "$NOW" --arg error "$DISPATCH_ERROR" || {
        echo "ERROR: Could not record the failed review dispatch for task $ID. $RV_RECOVERY" >&2
        sched_diag_emit reason=sched.review.dispatch_failed committed="$RV_COMMITTED" nfor=reviewer_request nobs=failed npers=unknown task="$ID" lib=0
        sched_diag_emit reason=sched.bookkeeping.reviewer_metadata_failed committed="$RV_COMMITTED" nfor=reviewer_request nobs=failed npers=unknown task="$ID"
        tell_assigner
        exit 1
      }
      [ -n "$DISPATCH_OUTPUT" ] && printf '%s\n' "$DISPATCH_OUTPUT" >&2
      echo "WARN: Task moved to review, but automatic dispatch to '$REVIEWER' failed." >&2
      sched_diag_emit reason=sched.review.dispatch_failed committed="$RV_COMMITTED" nfor=reviewer_request nobs=failed npers=failed task="$ID" lib=0
    fi
    sched_diag_residual committed="$RV_COMMITTED" task="$ID"
    fi
  else
    NOW=$(now_iso)
    sched_diag_reset
    review_dispatch_stamp \
      '(.meta //= {})
       | del(.meta.review_dispatched_at)
       | .meta.review_dispatch_status="failed"
       | .meta.review_dispatch_attempt_at=$now
       | .meta.review_dispatch_attempts=(if (.meta.review_dispatch_attempts | type) == "number" then .meta.review_dispatch_attempts + 1 else 1 end)
       | .meta.review_dispatch_error="session-chat unavailable"
       | del(.meta.review_packet_sha256) | .meta.review_request_msg_id=null
       | del(.meta.review_last_dispatch_attempt_at,
             .review_prompt_file, .review_dispatched_at,
             .review_dispatch_status, .review_dispatch_attempt_at,
             .review_last_dispatch_attempt_at, .review_dispatch_attempts,
             .review_dispatch_error)' --arg now "$NOW" || {
      echo "ERROR: Could not record the unavailable reviewer transport for task $ID. $RV_RECOVERY" >&2
      sched_diag_emit reason=sched.review.dispatch_failed committed="$RV_COMMITTED" nfor=reviewer_request npers=unknown task="$ID" lib=0
      sched_diag_emit reason=sched.bookkeeping.reviewer_metadata_failed committed="$RV_COMMITTED" nfor=reviewer_request npers=unknown task="$ID"
      tell_assigner
      exit 1
    }
    echo "WARN: Task moved to review, but session-chat is unavailable for reviewer dispatch." >&2
    sched_diag_emit reason=sched.review.dispatch_failed committed="$RV_COMMITTED" nfor=reviewer_request npers=failed task="$ID" lib=0
    sched_diag_residual committed="$RV_COMMITTED" task="$ID"
  fi
fi
tell_assigner

if [ "$RETRY_REVIEW_DISPATCH" -eq 1 ] && [ "$REVIEW_DISPATCHED" -eq 1 ]; then
  echo "Retried review dispatch for task $ID to $REVIEWER."
elif [ "$RETRY_REVIEW_DISPATCH" -eq 1 ]; then
  echo "Review dispatch retry for task $ID failed; task remains in review."
else
  echo "Marked task $ID review."
fi
if [ "$RETRY_REVIEW_DISPATCH" -eq 1 ]; then
  printf '  note: %s (original review note reused on retry)\n' "$REVIEW_REQUEST_NOTE"
fi
if [ "$REVIEW_DISPATCHED" -eq 1 ] && [ "$RETRY_REVIEW_DISPATCH" -eq 0 ]; then
  echo "Dispatched independent review to $REVIEWER."
elif [ "$RETRY_REVIEW_DISPATCH" -eq 0 ]; then
  echo "Reviewer: approve with \$session-scheduler:task-done $ID <note>, or reject with \$session-scheduler:task-block $ID <reason>."
fi
