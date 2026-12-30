#!/usr/bin/env bash
# task-assign.sh — Assign a scheduler task to a named pane through session-chat
# Usage: task-assign.sh <pane> <task-id> [--eta MINUTES] [--stage NAME] [--context NAME|auto] [--reviewer PANE] [--workflow ID] [--force] (<prompt> | --prompt TEXT | --prompt-file PATH)
# Flags must come before the prompt text.
# Supported platforms: macOS, Linux
set -uo pipefail

source "$(dirname "$0")/lib.sh"

contract_route_if_needed "assign" "${2:-}" "$@"

if [ "$#" -lt 3 ]; then
  echo "ERROR: Usage: task-assign.sh <pane> <task-id> [--eta MINUTES] [--stage NAME] [--context NAME|auto] [--reviewer PANE] [--workflow ID] [--force] (<prompt> | --prompt TEXT | --prompt-file PATH)" >&2
  exit 1
fi

require_jq || exit 1
ASSIGNER=$(current_pane_name) || exit 1
ensure_dirs || exit 1



ASSIGNEE="$1"
ID="$2"
shift 2

ETA_MIN=""
STAGE=""
CONTEXT=""
REVIEWER_OVERRIDE=""
WORKFLOW_ID_OVERRIDE=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --eta|--stage|--context|--reviewer|--workflow|--workflow-id)
      require_flag_value "$@" || exit 1 ;;
  esac
  case "$1" in
    --eta)     ETA_MIN="${2:-}"; shift 2 ;;
    --stage)   STAGE="${2:-}"; shift 2 ;;
    --context) CONTEXT="${2:-}"; shift 2 ;;
    --reviewer) REVIEWER_OVERRIDE="${2:-}"; shift 2 ;;
    --workflow|--workflow-id) WORKFLOW_ID_OVERRIDE="${2:-}"; shift 2 ;;
    --force)   SESSION_SCHEDULER_FORCE=1; export SESSION_SCHEDULER_FORCE; shift ;;
    *)         break ;;
  esac
done
case "${1:-}" in
  --prompt-file|--prompt)
    [ "$#" = 2 ] || { echo "ERROR: $1 needs exactly one final argument." >&2; exit 1; }
    if [ "$1" = --prompt-file ]; then
      PROMPT=$(assignment_draft "$2") || exit 1
    else
      [[ "$2" =~ [^[:space:]] ]] || { echo "ERROR: --prompt requires nonempty text." >&2; exit 1; }
      PROMPT="$2"
    fi ;;
  *) PROMPT="${*:-}" ;;
esac

if [ -z "$PROMPT" ]; then
  echo "ERROR: Prompt text is required (flags must come before the prompt)." >&2
  exit 1
fi

FILE=$(task_file "$ID") || exit 1
if [ ! -f "$FILE" ]; then
  echo "ERROR: Task not found: $ID" >&2
  exit 1
fi
contract_dependencies "$ID" || exit 1

if [ -n "$ETA_MIN" ] && ! [[ "$ETA_MIN" =~ ^[1-9][0-9]*$ ]]; then
  echo "ERROR: --eta expects a positive integer number of minutes, got: $ETA_MIN" >&2
  exit 1
fi
if [ -n "$STAGE" ]; then
  validate_stage "$STAGE" || exit 1
fi
if [ -n "$REVIEWER_OVERRIDE" ]; then
  validate_route_name "reviewer pane" "$REVIEWER_OVERRIDE" || exit 1
fi
if [ -n "$WORKFLOW_ID_OVERRIDE" ]; then
  validate_route_name "workflow id" "$WORKFLOW_ID_OVERRIDE" || exit 1
fi

# Pre-flight: status transition must be legal (or forced) BEFORE we touch the
# prompt file or dispatch anything.
if jq -e 'has("contract")' "$FILE" >/dev/null; then
  echo "ERROR: contracted task changed during legacy dispatch; reconcile delivery before retrying." >&2
  exit 1
fi
CURRENT_STATUS=$(jq -r '.status // ""' "$FILE")
if ! transition_allowed "$CURRENT_STATUS" "assigned" && ! scheduler_force_enabled; then
  echo "ERROR: Illegal status transition '$CURRENT_STATUS' -> 'assigned' for task $ID." >&2
  echo "Current status: $CURRENT_STATUS; legal next: $(legal_targets "$CURRENT_STATUS")" >&2
  echo "Override with --force or SESSION_SCHEDULER_FORCE=1." >&2
  exit 1
fi

# Pre-flight: refuse if any dependency is not done (unless --force).
UNMET=$(unmet_deps "$ID")
if [ -n "$UNMET" ] && ! scheduler_force_enabled; then
  echo "ERROR: Task $ID has unmet dependencies:" >&2
  while IFS= read -r dep_line; do
    printf '  %s\n' "$dep_line" >&2
  done <<< "$UNMET"
  echo "Complete them first, or re-run with --force to assign anyway." >&2
  exit 1
fi

# Pre-flight: resolve session-chat and the context snapshot before
# assignment side effects. `--context auto` creates a task-scoped handoff only
# after all other pre-flight checks pass.
CHAT_ROOT=$(session_chat_root) || exit 1
TASK_NAME=$(jq -r '.name' "$FILE")
CONTEXT_FILE=""
AUTO_CONTEXT_FILE=""
if [ -n "$CONTEXT" ] && [ "$CONTEXT" != "auto" ]; then
  # Validate an explicit name before resolving the store or creating any
  # assignment artifacts. `auto` is the sole scheduler-owned sentinel.
  if [ "$CONTEXT" != "auto" ]; then
    validate_context_name "$CONTEXT" || exit 1
  fi
  CONTEXT_DIR="$(resolve_contexts_dir)" || exit 1
  CONTEXT_FILE="$CONTEXT_DIR/$CONTEXT.md"
  if [ ! -f "$CONTEXT_FILE" ]; then
    echo "ERROR: Context snapshot '$CONTEXT' not found at $CONTEXT_FILE." >&2
    echo "Generate it first with \$knowledge:context-generate $CONTEXT." >&2
    exit 1
  fi
fi

OWN_TASK=0
[ "$ASSIGNER" != "$ASSIGNEE" ] || OWN_TASK=1
[ -z "$ASSIGNER" ] && ASSIGNER=$(jq -r '.assigner // "?"' "$FILE")
[ -n "$ASSIGNER" ] || ASSIGNER="?"
PROMPT_FILE=$(prompt_file "$ID") || exit 1
REVIEWER=$(jq -r '.reviewer // empty' "$FILE")
WORKFLOW_ID=$(jq -r '.meta.workflow_id // .workflow_id // empty' "$FILE")
[ -n "$REVIEWER_OVERRIDE" ] && REVIEWER="$REVIEWER_OVERRIDE"
[ -n "$WORKFLOW_ID_OVERRIDE" ] && WORKFLOW_ID="$WORKFLOW_ID_OVERRIDE"
ROUTE=$(assignment_route "$FILE" "$ASSIGNEE" "$REVIEWER" "$STAGE" "$ASSIGNER") || exit 1
SCHEDULER_HOME_ABS=$(absolute_existing_dir "$SCHEDULER_DIR") || exit 1
CONTEXT_HOME_ABS=""
if [ -n "$CONTEXT" ] && [ "$CONTEXT" != "auto" ]; then
  CONTEXT_HOME_ABS=$(absolute_existing_dir "$CONTEXT_DIR") || exit 1
fi
# Assignments of one task can overlap, so each writes its own draft. Under the
# task lock the draft becomes the task prompt, together with the ledger record.
# It waits in locks/, because the store check refuses files that vanish elsewhere.
PROMPT_DRAFT=$(mktemp "$LOCKS_DIR/$ID.prompt.XXXXXX") || exit 1
discard_assignment() {
  rm -f "$PROMPT_DRAFT"
  [ "$DISPATCH_SUCCEEDED" = 0 ] || return 0
  [ -n "$AUTO_CONTEXT_FILE" ] && rm -f "$AUTO_CONTEXT_FILE"
  [ -n "$AUTO_CONTEXT_FILE" ] && rmdir "$(dirname "$AUTO_CONTEXT_FILE")" 2>/dev/null || true
  [ -n "${HANDOFF_TASK_DIR:-}" ] && rmdir "$HANDOFF_TASK_DIR" 2>/dev/null || true
}

DISPATCH_SUCCEEDED=0
trap discard_assignment EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

HANDOFF_HOME_ABS=""
if [ "$CONTEXT" = "auto" ]; then
  HANDOFF_HOME_ABS=$(absolute_existing_dir "$HANDOFFS_DIR") || exit 1
  HANDOFF_TASK_DIR="$HANDOFF_HOME_ABS/$ID"
  [ ! -L "$HANDOFF_TASK_DIR" ] || { echo "ERROR: unsafe handoff directory" >&2; exit 1; }
  mkdir -p "$HANDOFF_TASK_DIR" || exit 1
  _scheduler_safe_dir "$HANDOFF_TASK_DIR" || exit 1
  AUTO_CONTEXT_NONCE=$(generate_context_nonce) || exit 1
  AUTO_CONTEXT_FILE="$HANDOFF_TASK_DIR/$AUTO_CONTEXT_NONCE.md"
  HANDOFF_STAGE="${STAGE:-$(jq -r '.stage // "(unset)"' "$FILE")}"
  HANDOFF_STAGE="${HANDOFF_STAGE:-(unset)}"
  HANDOFF_DEPS=$(jq -r '(.depends_on // []) | if length == 0 then "(none)" else join(", ") end' "$FILE")
  if ! (set -o noclobber; : > "$AUTO_CONTEXT_FILE") 2>/dev/null; then
    echo "ERROR: refusing existing handoff path: $AUTO_CONTEXT_FILE" >&2
    AUTO_CONTEXT_FILE=""
    exit 1
  fi
  if ! cat > "$AUTO_CONTEXT_FILE" <<EOF
# Auto handoff — task $ID: $TASK_NAME

Generated by \`/task-assign --context auto\` at dispatch time from the approved
prompt and ledger state (no live-session summarization). Never overwritten:
each assignment writes a new file.

## Task
- id: $ID
- name: $TASK_NAME
- status before assignment: $CURRENT_STATUS
- stage: $HANDOFF_STAGE
- assigner: $ASSIGNER
- assignee: $ASSIGNEE
- reviewer: ${REVIEWER:-(none)}
- workflow: ${WORKFLOW_ID:-(none)}
- depends_on: $HANDOFF_DEPS
- shared ledger: $SCHEDULER_HOME_ABS

## Dispatched prompt
$PROMPT
EOF
  then
    echo "ERROR: could not create never overwritten handoff: $AUTO_CONTEXT_FILE" >&2
    exit 1
  fi
fi

if ! cat > "$PROMPT_DRAFT" <<EOF
Task ID: $ID
Task Name: $TASK_NAME
Assigned To: $ASSIGNEE
Reviewer: ${REVIEWER:-(none)}
Workflow: ${WORKFLOW_ID:-(none)}

$PROMPT

$(packet_contract_block "$SCHEDULER_HOME_ABS")

$(assignment_instructions "$ROUTE" "$ID")
EOF
then
  exit 1
fi

if [ "$CONTEXT" = "auto" ]; then
  if ! cat >> "$PROMPT_DRAFT" <<EOF

## Handoff
Auto handoff (read it first): $AUTO_CONTEXT_FILE
It lives under the shared scheduler home above; the same inherited-environment
contract applies. Read the file directly — it is not a knowledge context snapshot.
EOF
  then exit 1; fi
elif [ -n "$CONTEXT" ]; then
  if ! cat >> "$PROMPT_DRAFT" <<EOF

## Context
Shared context home (provenance): $CONTEXT_HOME_ABS
Load the shared context first with either provider form:
Codex:  \$knowledge:context-load $CONTEXT
Claude: /knowledge:context-load $CONTEXT
EOF
  then exit 1; fi
fi

PROMPT_SHA=$(assignment_prompt_digest < "$PROMPT_DRAFT") || {
  echo "ERROR: could not hash the assignment prompt. Check sha256sum or shasum. Nothing was dispatched." >&2
  exit 1
}

# A durable queue entry survives uncertain wake submission (status 4).
# Keep the prompt and record the assignment. Only a hard failure rolls back.
# The caller already has its own work, so a self-assignment sends no message.
DISPATCH_UNSUBMITTED=0 DISPATCH_RC=0 DISPATCH_OUT=""
if [ "$OWN_TASK" != 1 ]; then
  DISPATCH_OUT=$(SESSION_CHAT_TASK_NOTICE="$ID:assigned $PROMPT_DRAFT" bash "$CHAT_ROOT/scripts/dispatch-to-session.sh" "$ASSIGNEE" "$PROMPT_DRAFT"); DISPATCH_RC=$?
  [ -z "$DISPATCH_OUT" ] || printf '%s\n' "$DISPATCH_OUT"
fi
if [ "$DISPATCH_RC" = "$SESSION_CHAT_UNSUBMITTED" ]; then
  DISPATCH_UNSUBMITTED=1
elif [ "$DISPATCH_RC" != 0 ]; then
  echo "ERROR: session-chat dispatch to '$ASSIGNEE' failed; ledger and prompt file NOT updated." >&2
  exit 1
fi
DISPATCH_SUCCEEDED=1

# Compute eta_at (now + N minutes) via epoch math; portable across BSD/GNU date.
ETA_AT=""
if [ -n "$ETA_MIN" ]; then
  ETA_AT=$(epoch_to_iso $(($(now_epoch) + ETA_MIN * 60)))
  [ -z "$ETA_AT" ] && echo "WARN: Could not compute eta_at (date arithmetic failed); proceeding without ETA." >&2
fi

# Every successful assignment starts a fresh review-dispatch cycle. Clear the
# prior cycle's transport metadata so a later failed review can be retried even
# after an earlier review was successfully dispatched and then rejected.
lock_task_for_command "$ID" || exit 1
# The lock replaced the exit trap. A rejected assignment still drops its draft.
trap 'discard_assignment; release_task_lock "$ID" || true' EXIT
[ -f "$FILE" ] || { echo "ERROR: dispatch succeeded but task disappeared: $ID" >&2; exit 1; }
if jq -e 'has("contract")' "$FILE" >/dev/null; then
  echo "ERROR: contracted task changed during legacy dispatch; reconcile delivery before retrying." >&2
  exit 1
fi
if [ "$ROUTE" != "$(assignment_route "$FILE" "$ASSIGNEE" "$REVIEWER" "$STAGE" "$ASSIGNER")" ] \
   || [ "$REVIEWER" != "${REVIEWER_OVERRIDE:-$(jq -r '.reviewer // empty' "$FILE")}" ]; then
  echo "ERROR: review route changed during delivery of $ID. Inspect the recipient and task before retrying." >&2
  exit 1
fi
CURRENT_STATUS=$(jq -r '.status' "$FILE")
if ! transition_allowed "$CURRENT_STATUS" assigned && ! scheduler_force_enabled; then
  echo "ERROR: dispatch succeeded but task changed to $CURRENT_STATUS; assignment not committed." >&2
  exit 1
fi
RECORDED=$(cat "$FILE") || exit 1
if ! UPDATED_JSON=$(jq \
  --arg assignee "$ASSIGNEE" \
  --arg assigner "$ASSIGNER" \
  --arg prompt_file "$PROMPT_FILE" --arg prompt_sha "$PROMPT_SHA" \
  --arg eta "$ETA_AT" \
  --arg stage "$STAGE" \
  --arg ctx "$CONTEXT" \
  --arg reviewer "$REVIEWER_OVERRIDE" \
  --arg workflow "$WORKFLOW_ID_OVERRIDE" \
  --arg scheduler_home "$SCHEDULER_HOME_ABS" \
  --arg context_home "$CONTEXT_HOME_ABS" \
  --arg handoff "$AUTO_CONTEXT_FILE" \
  --arg handoff_home "$HANDOFF_HOME_ABS" \
  --arg now "$(now_iso)" \
  --arg message "$(dispatch_message_id "$DISPATCH_OUT")" \
  --arg note "$PROMPT$(if ! transition_allowed "$CURRENT_STATUS" assigned; then printf ' (forced)'; fi)" \
  '.assignee=$assignee
   | .assigner=(if (.assigner // "") == "" then $assigner else .assigner end)
   | .prompt_file=$prompt_file
   | (if $eta != "" then .eta_at=$eta else . end)
   | (if $stage != "" then .stage=$stage else . end)
   | (.meta //= {})
   | .meta.assignment_prompt_sha256=$prompt_sha
   | (if $ctx == "auto" then
        del(.meta.context, .meta.context_home)
        | .meta.handoff_file=$handoff | .meta.handoff_home=$handoff_home
      elif $ctx != "" then
        del(.meta.handoff_file, .meta.handoff_home)
        | .meta.context=$ctx | .meta.context_home=$context_home
      else del(.meta.context, .meta.context_home, .meta.handoff_file, .meta.handoff_home) end)
   | (if $reviewer != "" then .reviewer=$reviewer else . end)
   | .meta.workflow_id=(if $workflow == "" then (.meta.workflow_id // .workflow_id // null) else $workflow end)
   | .meta.scheduler_home=$scheduler_home
   | .status="assigned" | .updated_at=$now
   | (if .started_at == null then .started_at=$now else . end)
   | .history += [{ts:$now,event:"assigned",actor:$assigner,note:$note} + (if $message == "" then {} else {message:$message} end)]
   | del(.workflow_id, .scheduler_home, .context_home,
         .meta.review_prompt_file, .meta.review_dispatched_at,
         .meta.review_dispatch_status, .meta.review_dispatch_attempt_at,
         .meta.review_last_dispatch_attempt_at, .meta.review_dispatch_attempts,
         .meta.review_dispatch_error, .meta.review_request_msg_id, .meta.review_packet_sha256,
         .review_prompt_file, .review_dispatched_at,
         .review_dispatch_status, .review_dispatch_attempt_at,
         .review_last_dispatch_attempt_at, .review_dispatch_attempts,
         .review_dispatch_error, .review_request_msg_id, .review_packet_sha256)' \
  "$FILE") || ! publish_assignment "$FILE" "$UPDATED_JSON" "$RECORDED" "$PROMPT_DRAFT" "$PROMPT_FILE"; then
  echo "ERROR: assignment publication unconfirmed. Check task-status $ID and Chat delivery with the assigner. Do not resend." >&2
  exit 1
fi

echo "Assigned task $ID to $ASSIGNEE"
[ -n "$STAGE" ]   && echo "Stage: $STAGE"
[ -n "$ETA_AT" ]  && echo "ETA: $ETA_AT (${ETA_MIN}m)"
if [ "$CONTEXT" = "auto" ]; then
  echo "  handoff:  $AUTO_CONTEXT_FILE"
elif [ -n "$CONTEXT" ]; then
  echo "  context:  $CONTEXT"
fi
[ -n "$REVIEWER" ] && echo "Reviewer: $REVIEWER"
[ -n "$WORKFLOW_ID" ] && echo "Workflow: $WORKFLOW_ID"
echo "Scheduler home: $SCHEDULER_HOME_ABS"
[ "$OWN_TASK" = 0 ] || echo "Dispatch: none, this is your own task"
[ "$DISPATCH_UNSUBMITTED" = 1 ] && echo "Dispatch: unsubmitted in $ASSIGNEE (queued, do not re-run task-assign)"
[ "$DISPATCH_UNSUBMITTED" = 1 ] && sched_warn_unsubmitted "$ASSIGNEE" "assignment packet"
exit 0
