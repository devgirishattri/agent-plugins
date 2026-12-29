#!/usr/bin/env bash
# task-block.sh — Mark a scheduler task blocked
# Usage: task-block.sh <task-id> [--force] <reason>
# Also accepts <task-id> [--generation N] --note-file <own draft>.
# Supported platforms: macOS, Linux
set -uo pipefail

source "$(dirname "$0")/lib.sh"

require_jq || exit 1
ACTOR=$(resolve_pane_actor) || exit 1
sched_diag_reset
ensure_dirs || { sched_diag_emit; exit 1; }

ID="${1:-}"
# This is a ledger-only owner decision, independent of ordinary and
# contracted reviewer verdicts. Do not let misplaced flags become a reason.
for arg in "$@"; do
  if [ "$arg" = --supersede-review ]; then
    if [ "$#" != 6 ] || [ "$2" != --supersede-review ] || scheduler_force_enabled ||
       ! validate_task_id "$ID" || ! validate_task_id "$4" || [ "$ID" = "$4" ] ||
       ! [[ "$3" =~ ^[a-f0-9]{8,16}$ && "$5" =~ ^[a-f0-9]{8,16}$ ]]; then
      echo "Usage: task-block.sh ID --supersede-review OLD_REQUEST NEW_TASK NEW_REQUEST 'reason'" >&2
      exit 2
    fi
    KEYS=$(printf '%s\n' "$ID" "$4" | LC_ALL=C sort) || exit 1
    lock_task_batch_for_command "$KEYS" || exit 1
    STAMP=$(now_iso) || exit 1
    [ "$(resolve_pane_actor)" = "$ACTOR" ] || exit 1
    UPDATED=$(printf '%s' "$6" | python3 -I -B "$SCHEDULER_SCRIPTS_DIR/review/evidence.py" \
      --supersede-review "$ACTOR" "$ID" "$3" "$4" "$5" "$STAMP") || exit 1
    if ! write_json_atomic "$(task_file "$ID")" <<< "$UPDATED"; then
      sched_diag_emit committed="$(sched_commit_state)" task="$ID"
      exit 1
    fi
    echo "Blocked $ID. Review request $3 superseded by task $4 request $5. No approval granted."
    exit 0
  fi
done

# --note-file is parsed first (leading option only). Without it, a contracted
# task is handed to task-contract.sh with the original arguments before any
# write; it never returns in that case.
NOTE_FILE_SET=0
if [ "$#" -ge 1 ]; then
  verdict_split_args "${@:2}" || { sched_diag_emit; exit 1; }
fi
if [ "$NOTE_FILE_SET" = 1 ]; then
  validate_task_id "$ID" || { sched_diag_emit task="$ID"; exit 1; }
  [ -f "$(task_file "$ID")" ] || { echo "ERROR: task '$ID' not found." >&2; sched_diag_emit reason=sched.task.not_found task="$ID" lib=0; exit 1; }
  task_has_contract "$ID" && verdict_contract_route block "$ID"
  verdict_refuse_generation_without_contract "$ID" || { sched_diag_emit task="$ID" generation="$SCHED_DIAG_GENERATION"; exit 2; }
  set -- "$ID" ${LEAD_ARGS[@]+"${LEAD_ARGS[@]}"} ${NOTE_WORDS[@]+"${NOTE_WORDS[@]}"}
else
  contract_route_if_needed block "$ID" "$@"
fi
shift 2>/dev/null || true
if [ "${1:-}" = "--force" ]; then
  SESSION_SCHEDULER_FORCE=1; export SESSION_SCHEDULER_FORCE
  shift
fi
REASON="${*:-}"

if [ -z "$ID" ] || { [ -z "$REASON" ] && [ "$NOTE_FILE_SET" != 1 ]; }; then
  sched_diag_emit reason=sched.argv.usage task="$ID" lib=0
  echo "ERROR: Usage: task-block.sh <id> [--force] <reason>   (or --note-file <own-draft>)" >&2
  exit 1
fi

validate_task_id "$ID" || { sched_diag_emit task="$ID"; exit 1; }
[ -f "$(task_file "$ID")" ] || { echo "ERROR: task '$ID' not found." >&2; sched_diag_emit reason=sched.task.not_found task="$ID" lib=0; exit 1; }

FILE=$(task_file "$ID") || exit 1

HIST_NOTE="$REASON"
VERDICT_ARG="null"
if [ "$NOTE_FILE_SET" = 1 ]; then
  # Validate and copy the verdict BEFORE any transition (exits on refusal).
  verdict_note_prepare "$ID" "$NOTE_FILE" "$REASON" || { sched_diag_emit task="$ID"; exit 1; }
  HIST_NOTE="$VERDICT_NOTE"
  VERDICT_ARG=$(verdict_event_arg)
fi

sched_diag_reset
if ! append_history_update "$FILE" "blocked" "blocked" "$ACTOR" "$HIST_NOTE" "$VERDICT_ARG"; then
  [ "$NOTE_FILE_SET" = 1 ] && verdict_discard_unreferenced "$ID" "$VERDICT_EVENT"
  if [ "$SCHED_WRITE_UNCERTAIN" = 1 ]; then sched_transition_failed "$ID" ""; fi
  sched_diag_emit committed="$(sched_commit_state)" task="$ID" event="${VERDICT_EVENT:-}"
  exit 1
fi
sched_diag_residual task="$ID" event="${VERDICT_EVENT:-}"

ASSIGNER=$(jq -r '.assigner // ""' "$FILE")
if [ "$NOTE_FILE_SET" = 1 ]; then
  # One notification for this event after the transition; outcome recorded on
  # that event only (a crash before the record leaves it "pending").
  EVENT_STATE=$(jq -r '.meta.verdict_events["'"$VERDICT_EVENT"'"].notification.state // empty' "$FILE")
  if [ "$EVENT_STATE" = "pending" ]; then
    verdict_notify_typed "$ID" "$VERDICT_EVENT"
    sched_diag_reset
    VERDICT_RECORD=ok
    verdict_record_outcome "$ID" "$VERDICT_EVENT" "$VERDICT_OUTCOME" || {
      if [ "$SCHED_WRITE_UNCERTAIN" = 1 ]; then
        VERDICT_RECORD=unconfirmed
        echo "WARN: could not confirm the notification outcome ($VERDICT_OUTCOME) for event $VERDICT_EVENT; its recorded state is unknown - inspect task-status before any retry." >&2
      else
        VERDICT_RECORD=failed
        echo "WARN: could not record the notification outcome ($VERDICT_OUTCOME) for event $VERDICT_EVENT; it stays 'pending' (unconfirmed)." >&2
      fi
    }
    if [ "$VERDICT_OUTCOME" = "failed" ]; then
      echo "WARN: partial success — the ledger transition to blocked succeeded, but the verdict notification to '$ASSIGNER' failed." >&2
      echo "  Task $ID is already blocked and the full verdict is saved: $VERDICT_ARTIFACT. Do NOT rerun task-block and do NOT use --force." >&2
      echo "  Report this partial success; the assigner can read the verdict with task-status $ID." >&2
    fi
    sched_diag_verdict_report "$ID" "$VERDICT_EVENT" "$VERDICT_OUTCOME" "$VERDICT_RECORD" "$VERDICT_ATTEMPT"
  elif [ -z "$EVENT_STATE" ]; then
    sched_diag_emit reason=sched.notify.state_unreadable subject=verdict_event committed=true nfor=verdict_event npers=unknown task="$ID" event="$VERDICT_EVENT" lib=0
  fi
elif [ -n "$ASSIGNER" ] && [ "$ASSIGNER" != "?" ] && [ "$ASSIGNER" != "$ACTOR" ]; then
  TASK_NAME=$(jq -r '.name // ""' "$FILE")
  ACK_FIRST_LINE="task $ID ($TASK_NAME) BLOCKED by $ACTOR: $REASON"
  if ! session_chat_ack "$ASSIGNER" "$ID" "blocked" "$ACK_FIRST_LINE"; then
    echo "WARN: Durable assigner ack failed after task $ID reached blocked (partial success)." >&2
    echo "Do NOT rerun task-block or use --force to repair the notification." >&2
    echo "Report the partial success and, only when authorized, send a separate exact session-chat message." >&2
  fi
  sched_diag_reset
  # shellcheck disable=SC2034  # consumed by sched_diag_ack_report
  SCHED_LAST_ACK_RECORD=ok
  record_last_ack "$FILE" "blocked" "$ASSIGNER" "$SESSION_CHAT_ACK_STATUS" "$SESSION_CHAT_ACK_FILE" || {
    # shellcheck disable=SC2034  # consumed by sched_diag_ack_report
    SCHED_LAST_ACK_RECORD=failed
  }
  sched_diag_ack_report true "$ID"
fi

echo "Marked task $ID blocked."

if [ "$NOTE_FILE_SET" = 1 ]; then
  echo "Verdict event: $VERDICT_EVENT (notification: ${VERDICT_OUTCOME:-$EVENT_STATE})"
  verdict_consume_draft "$NOTE_FILE" "$VERDICT_IDENT" "$VERDICT_SHA"
fi
exit 0
