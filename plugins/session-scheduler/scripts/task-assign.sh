#!/usr/bin/env bash
# task-assign.sh — assign a task to a pane and dispatch via session-chat.
# Usage: task-assign.sh <pane> <id> [--eta MINUTES] [--stage NAME] [--context NAME|auto] [--reviewer PANE] [--workflow ID] [--force] (<prompt> | --prompt TEXT | --prompt-file PATH)
# Flags must come before the prompt text.
set -uo pipefail

source "$(dirname "$0")/lib.sh"

require_jq || exit 1
# The assigner is resolved before the first write. A caller with no pane
# identity in its environment is anonymous ('?'); a claimed pane identity is
# verified against the tmux pane that owns this process and a failure stops
# here, changing nothing (see current_pane_name in lib.sh).
ASSIGNER=$(current_pane_name) || exit 1
ensure_dirs || exit 1

USAGE="Usage: task-assign.sh <pane> <id> [--eta MINUTES] [--stage NAME] [--context NAME|auto] [--reviewer PANE] [--workflow ID] [--force] (<prompt> | --prompt TEXT | --prompt-file PATH)"

PANE="${1:-}"
ID="${2:-}"
# A contracted task is handed to task-contract.sh with the original arguments
# before any validation side effect or write; it never returns in that case.
contract_route_if_needed assign "$ID" "$@"
shift 2 2>/dev/null || true

# A value-taking flag with nothing after it must error, not spin: under
# `set -u` a failed `shift 2` leaves "$@" unchanged and the loop never ends.
need_value() {
  if [ "$#" -lt 2 ] || [ -z "$2" ]; then
    echo "ERROR: $1 requires a value. $USAGE" >&2
    exit 1
  fi
}

ETA_MIN=""
STAGE=""
CONTEXT=""
REVIEWER=""
WORKFLOW=""
while [ $# -gt 0 ]; do
  case "$1" in
    --eta)      need_value "$@"; ETA_MIN="$2"; shift 2 ;;
    --stage)    need_value "$@"; STAGE="$2"; shift 2 ;;
    --context)  need_value "$@"; CONTEXT="$2"; shift 2 ;;
    --reviewer) need_value "$@"; REVIEWER="$2"; shift 2 ;;
    --workflow|--workflow-id) need_value "$@"; WORKFLOW="$2"; shift 2 ;;
    --force)    SESSION_SCHEDULER_FORCE=1; export SESSION_SCHEDULER_FORCE; shift ;;
    *)          break ;;
  esac
done
case "${1:-}" in
  --prompt-file|--prompt)
    [ "$#" = 2 ] || { echo "ERROR: $1 needs exactly one final argument." >&2; exit 1; }
    if [ "$1" = --prompt-file ]; then
      PROMPT_TEXT=$(assignment_draft "$2") || exit 1
    else
      [[ "$2" =~ [^[:space:]] ]] || { echo "ERROR: --prompt requires nonempty text." >&2; exit 1; }
      PROMPT_TEXT="$2"
    fi ;;
  *) PROMPT_TEXT="${*:-}" ;;
esac

if [ -z "$PANE" ] || [ -z "$ID" ] || [ -z "$PROMPT_TEXT" ]; then
  echo "ERROR: $USAGE" >&2
  exit 1
fi

validate_task_id "$ID" || exit 1
validate_pane_name "$PANE" "executor pane" || exit 1
[ -n "$REVIEWER" ] && { validate_pane_name "$REVIEWER" "reviewer pane" || exit 1; }
[ -n "$WORKFLOW" ] && { validate_workflow_id "$WORKFLOW" || exit 1; }

if ! task_exists "$ID"; then
  echo "ERROR: task '$ID' not found. Create it first with /task-new." >&2
  exit 1
fi

if [ -n "$ETA_MIN" ] && ! [[ "$ETA_MIN" =~ ^[1-9][0-9]*$ ]]; then
  echo "ERROR: --eta expects a positive integer number of minutes, got '$ETA_MIN'." >&2
  exit 1
fi
if [ -n "$STAGE" ]; then
  validate_stage "$STAGE" || exit 1
fi

# Pre-flight: status transition must be legal (or forced) BEFORE we touch the
# prompt file or dispatch anything. (Re-checked inside the lock at commit time.)
CURRENT_STATUS=$(task_get "$ID" '.status')
if ! transition_allowed "$CURRENT_STATUS" "assigned" && ! scheduler_force_enabled; then
  echo "ERROR: illegal status transition '$CURRENT_STATUS' -> 'assigned' for task $ID." >&2
  echo "  current status: $CURRENT_STATUS; legal next: $(legal_targets "$CURRENT_STATUS")" >&2
  echo "  Override with --force (or SESSION_SCHEDULER_FORCE=1)." >&2
  exit 1
fi

# Pre-flight: refuse if any dependency is not done (unless --force).
UNMET=$(unmet_deps "$ID")
if [ -n "$UNMET" ] && ! scheduler_force_enabled; then
  echo "ERROR: task $ID has unmet dependencies:" >&2
  while IFS= read -r dep_line; do
    printf '  %s\n' "$dep_line" >&2
  done <<< "$UNMET"
  echo "Complete them first, or re-run with --force to assign anyway." >&2
  exit 1
fi

# Pre-flight: a contracted dependency counts only when its done is admitted.
# Not bypassable with --force.
UNADMITTED=$(unadmitted_contract_deps "$ID")
if [ -n "$UNADMITTED" ]; then
  echo "ERROR: task $ID depends on contracted task(s) whose completion is not admitted:" >&2
  while IFS= read -r dep_line; do
    printf '  %s\n' "$dep_line" >&2
  done <<< "$UNADMITTED"
  echo "A done status alone is closure, not acceptance; --force does not override this." >&2
  exit 1
fi

# Pre-flight: resolve the context attachment before any side effects.
#   --context NAME  attaches an existing knowledge context snapshot
#                   ($SESSION_CONTEXT_HOME/NAME.md); the executor loads it with
#                   /knowledge:context-load NAME.
#   --context auto  generates a scheduler-owned handoff derived purely from
#                   data this script already holds (the approved prompt + ledger
#                   state) under $SESSION_SCHEDULER_HOME/handoffs/<id>/<nonce>.md.
#                   It never touches the knowledge context store and does not
#                   need SESSION_CONTEXT_HOME. Written below (after the prompt is
#                   known) and removed on dispatch rollback.
CONTEXT_FILE=""
AUTO_CONTEXT=0
CONTEXT_DIR=""
HANDOFF_FILE=""
HANDOFF_TASK_DIR=""
HANDOFF_DIR_PREEXISTED=0
if [ "$CONTEXT" = "auto" ]; then
  AUTO_CONTEXT=1
  HANDOFF_NONCE=$(generate_context_nonce) || exit 1
  HANDOFF_TASK_DIR=$(handoff_dir "$ID")
  [ -d "$HANDOFF_TASK_DIR" ] && HANDOFF_DIR_PREEXISTED=1
  HANDOFF_FILE="$HANDOFF_TASK_DIR/$HANDOFF_NONCE.md"
  if [ -e "$HANDOFF_FILE" ]; then
    echo "ERROR: handoff file $HANDOFF_FILE already exists; handoffs are never overwritten." >&2
    exit 1
  fi
elif [ -n "$CONTEXT" ]; then
  validate_context_name "$CONTEXT" || exit 1
  CONTEXT_DIR="$(resolve_contexts_dir)" || exit 1
  CONTEXT_FILE="$CONTEXT_DIR/$CONTEXT.md"
  if [ ! -f "$CONTEXT_FILE" ]; then
    echo "ERROR: context snapshot '$CONTEXT' not found at $CONTEXT_FILE." >&2
    echo "  Generate it first with /knowledge:context-generate $CONTEXT," >&2
    echo "  or use --context auto to derive a scheduler-owned handoff from this task." >&2
    exit 1
  fi
fi

NAME=$(task_get "$ID" '.name')
REVIEWER_OVERRIDE="$REVIEWER"
[ -n "$REVIEWER" ] || REVIEWER=$(task_get "$ID" '.reviewer // empty')
ROUTE=$(assignment_route "$(task_path "$ID")" "$PANE" "$REVIEWER" "$STAGE" "$ASSIGNER") || exit 1
PROMPT_FILE=$(prompt_path "$ID")

# Canonical absolute ledger home, embedded in the prompt as PROVENANCE: the
# executor's process must already have this exact value inherited at startup
# (set by the pane launcher). The packet never prints executable export lines —
# if the executor's inherited value is absent or different, it must request a
# relaunch rather than derive another ledger.
SCHED_HOME_ABS=$(abs_dir "$SCHEDULER_DIR")
HANDOFF_HOME_ABS=$(abs_dir "$HANDOFFS_DIR")
CTX_HOME_ABS=""
[ -n "$CONTEXT_DIR" ] && CTX_HOME_ABS=$(abs_dir "$CONTEXT_DIR")
HANDOFF_FILE_ABS=""
[ "$AUTO_CONTEXT" = "1" ] && HANDOFF_FILE_ABS="$HANDOFF_HOME_ABS/$ID/$HANDOFF_NONCE.md"

# Assignments of one task can overlap, so each writes its own draft. Under the
# task lock the draft becomes the task prompt, together with the ledger record.
# It waits in locks/, because the store check refuses files that vanish elsewhere.
PROMPT_DRAFT=$(mktemp "$LOCKS_DIR/$ID.prompt.XXXXXX") || exit 1
DISPATCHED=0
discard_assignment() {
  rm -f "$PROMPT_DRAFT"
  # A handoff generated for THIS assignment is an artifact of a dispatch that
  # never landed; remove it (and the per-task dir if we created it) so a
  # rolled-back assign leaves nothing behind.
  if [ "$DISPATCHED" = 0 ] && [ "$AUTO_CONTEXT" = "1" ]; then
    rm -f "$HANDOFF_FILE" 2>/dev/null
    [ "$HANDOFF_DIR_PREEXISTED" -eq 0 ] && rmdir "$HANDOFF_TASK_DIR" 2>/dev/null
  fi
}
trap discard_assignment EXIT

# Build the executor prompt with task header + reply instructions.
cat > "$PROMPT_DRAFT" <<EOF || exit 1
Task ${ID}: ${NAME}

${PROMPT_TEXT}

---
$(packet_contract_block "$SCHED_HOME_ABS")

$(assignment_instructions "$ROUTE" "$ID")
EOF

if [ -n "$REVIEWER" ]; then
  cat >> "$PROMPT_DRAFT" <<EOF || exit 1

Reviewer: ${REVIEWER} — on /task-review this task is auto-dispatched to them for audit.
EOF
fi

# Generate the auto handoff (derived from the approved prompt + ledger state)
# before dispatch, so a rollback can remove it. The nonce is unique per
# assignment and preflight already refused an existing path, so a prior
# handoff is never overwritten. Body layout is provider-shared (Codex emits the
# identical sections).
if [ "$AUTO_CONTEXT" = "1" ]; then
  if ! mkdir -p "$HANDOFF_TASK_DIR" 2>/dev/null; then
    echo "ERROR: could not create handoff dir $HANDOFF_TASK_DIR." >&2
    exit 1
  fi
  HO_STAGE="$STAGE"
  [ -z "$HO_STAGE" ] && HO_STAGE=$(task_get "$ID" '.stage // empty')
  HO_REVIEWER="$REVIEWER"
  [ -z "$HO_REVIEWER" ] && HO_REVIEWER=$(task_get "$ID" '.reviewer // empty')
  HO_WORKFLOW="$WORKFLOW"
  [ -z "$HO_WORKFLOW" ] && HO_WORKFLOW=$(task_get "$ID" '.meta.workflow_id // empty')
  HO_DEPS=$(task_get "$ID" '(.depends_on // []) | join(", ")')
  if ! cat > "$HANDOFF_FILE" <<EOF
# Auto handoff — task ${ID}: ${NAME}

Generated by \`/task-assign --context auto\` at dispatch time from the approved
prompt and ledger state (no live-session summarization). Never overwritten:
each assignment writes a new file.

## Task
- id: ${ID}
- name: ${NAME}
- status before assignment: ${CURRENT_STATUS}
- stage: ${HO_STAGE:-(unset)}
- assigner: ${ASSIGNER}
- assignee: ${PANE}
- reviewer: ${HO_REVIEWER:-(none)}
- workflow: ${HO_WORKFLOW:-(none)}
- depends_on: ${HO_DEPS:-(none)}
- shared ledger: ${SCHED_HOME_ABS}

## Dispatched prompt
${PROMPT_TEXT}
EOF
  then
    echo "ERROR: could not write handoff file $HANDOFF_FILE." >&2
    exit 1
  fi
  chmod 600 "$HANDOFF_FILE" 2>/dev/null || true

  cat >> "$PROMPT_DRAFT" <<EOF || exit 1

## Handoff
Auto handoff (read it first): ${HANDOFF_FILE_ABS}
It lives under the shared scheduler home above; the same inherited-environment
contract applies. Read the file directly — it is not a knowledge context snapshot.
EOF
fi

if [ -n "$CONTEXT_DIR" ]; then
  cat >> "$PROMPT_DRAFT" <<EOF || exit 1

## Context
Shared context home (provenance): ${CTX_HOME_ABS}
Your process must already have this exact SESSION_CONTEXT_HOME inherited from
startup — the environment contract above applies to it as well. If it is
absent or differs, stop and request a relaunch instead of deriving another
context store.
Load the shared context first (form for your runtime):
  Claude: /knowledge:context-load ${CONTEXT}
  Codex:  \$knowledge:context-load ${CONTEXT}
EOF
fi

PROMPT_SHA=$(assignment_prompt_digest < "$PROMPT_DRAFT") || {
  echo "ERROR: could not hash the assignment prompt. Check sha256sum or shasum. Nothing was dispatched." >&2
  exit 1
}

# A durable queue entry survives uncertain wake submission (status 4).
# Keep the prompt and record the assignment. Only a hard failure rolls back.
# The caller already has its own work, so a self-assignment sends no message.
DISPATCH_UNSUBMITTED=0 DISPATCH_RC=0 DISPATCH_OUT=""
if [ "$PANE" != "$ASSIGNER" ]; then
  DISPATCH_OUT=$(session_chat_dispatch "$PANE" "$PROMPT_DRAFT" "$ID:assigned"); DISPATCH_RC=$?
  [ -z "$DISPATCH_OUT" ] || printf '%s\n' "$DISPATCH_OUT"
fi
if [ "$DISPATCH_RC" = "$SESSION_CHAT_UNSUBMITTED" ]; then
  DISPATCH_UNSUBMITTED=1
elif [ "$DISPATCH_RC" != 0 ]; then
  echo "ERROR: session-chat dispatch to '$PANE' failed; ledger and prompt file NOT updated." >&2
  exit 1
fi
DISPATCHED=1

# Compute eta_at (now + N minutes) via epoch math; portable across BSD/GNU date.
ETA_AT=""
if [ -n "$ETA_MIN" ]; then
  ETA_AT=$(epoch_to_iso $(($(epoch_now) + ETA_MIN * 60)))
  if [ -z "$ETA_AT" ]; then
    echo "WARN: could not compute eta_at (date arithmetic failed); proceeding without ETA." >&2
  fi
fi

# ONE locked mutation: metadata update + status flip. The lock is taken only
# now — after transport — so a busy-pane dispatch never holds the task lock.
if ! task_lock "$ID"; then
  echo "ERROR: dispatch succeeded but the ledger for $ID could not be locked. Inspect $(task_path "$ID")." >&2
  exit 1
fi
CURRENT_JSON=$(cat "$(task_path "$ID")")
if ! contract_legacy_guard "$ID" "$CURRENT_JSON"; then
  task_unlock "$ID"
  echo "ERROR: dispatch already happened but task $ID gained a verification contract; the ledger was NOT updated. Reconcile with task-contract.sh." >&2
  exit 1
fi
if [ "$ROUTE" != "$(assignment_route "$(task_path "$ID")" "$PANE" "$REVIEWER" "$STAGE" "$ASSIGNER")" ] \
   || [ "$REVIEWER" != "${REVIEWER_OVERRIDE:-$(task_get "$ID" '.reviewer // empty')}" ]; then
  task_unlock "$ID"
  echo "ERROR: review route changed during delivery of $ID. Inspect the recipient and task before retrying." >&2
  exit 1
fi
CURRENT_STATUS=$(task_get "$ID" '.status')
if ! transition_allowed "$CURRENT_STATUS" "assigned" && ! scheduler_force_enabled; then
  task_unlock "$ID"
  echo "ERROR: dispatch succeeded but task changed to $CURRENT_STATUS; assignment not committed." >&2
  exit 1
fi
if ! UPDATED_JSON=$(printf '%s' "$CURRENT_JSON" | jq \
  --arg assignee "$PANE" \
  --arg prompt_file "$PROMPT_FILE" --arg prompt_sha "$PROMPT_SHA" \
  --arg eta "$ETA_AT" \
  --arg stage "$STAGE" \
  --arg ctx "$CONTEXT" \
  --arg ctx_home "$CTX_HOME_ABS" \
  --arg handoff_file "$HANDOFF_FILE_ABS" \
  --arg handoff_home "$HANDOFF_HOME_ABS" \
  --arg reviewer "$REVIEWER" \
  --arg workflow "$WORKFLOW" \
  --arg sched_home "$SCHED_HOME_ABS" \
  --arg now "$(iso_now)" --arg assigner "$ASSIGNER" \
  --arg message "$(dispatch_message_id "$DISPATCH_OUT")" \
  --arg note "dispatched to $PANE$(if ! transition_allowed "$CURRENT_STATUS" assigned; then printf ' (forced)'; fi)" \
  '.assignee = $assignee
   | .prompt_file = $prompt_file
   | .meta.assignment_prompt_sha256 = $prompt_sha
   | .status = "assigned" | .updated_at = $now
   | (if .started_at == null then .started_at = $now else . end)
   | .history += [{ts:$now,event:"assigned",actor:$assigner,note:$note} + (if $message == "" then {} else {message:$message} end)]
   | .meta.scheduler_home = $sched_home
   | del(.meta.review_dispatched_at, .meta.review_dispatch_status, .meta.review_dispatch_error, .meta.review_dispatch_attempt_at, .meta.review_last_dispatch_attempt_at, .meta.review_dispatch_attempts, .meta.review_prompt_file, .meta.review_request_msg_id, .meta.review_packet_sha256)
   | .meta |= (if type == "object" then with_entries(select((.key | startswith("review_")) | not)) else . end)
   | with_entries(select((.key | startswith("review_")) | not))
   | (if $eta != "" then .eta_at = $eta else . end)
   | (if $stage != "" then .stage = $stage else . end)
   | (if $handoff_file != ""
      then .meta.handoff_file = $handoff_file | .meta.handoff_home = $handoff_home
           | del(.meta.context, .meta.context_home)
      elif $ctx != ""
      then .meta.context = $ctx | .meta.context_home = $ctx_home
           | del(.meta.handoff_file, .meta.handoff_home)
      else del(.meta.context, .meta.context_home, .meta.handoff_file, .meta.handoff_home) end)
   | (if $reviewer != "" then .reviewer = $reviewer else . end)
   | (if $workflow != "" then .meta.workflow_id = $workflow else . end)') \
   || ! publish_assignment "$ID" "$UPDATED_JSON" "$CURRENT_JSON" "$PROMPT_DRAFT" "$PROMPT_FILE"; then
  task_unlock "$ID"
  echo "ERROR: assignment publication unconfirmed. Check task-status $ID and Chat delivery with the assigner. Do not resend." >&2
  exit 1
fi
task_unlock "$ID"

echo "Assigned task $ID ($NAME) to $PANE."
echo "  prompt:   $PROMPT_FILE"
echo "  status:   assigned"
echo "  ledger:   $SCHED_HOME_ABS"
[ -n "$STAGE" ]    && echo "  stage:    $STAGE"
[ -n "$ETA_AT" ]   && echo "  eta:      $ETA_AT (${ETA_MIN}m)"
[ "$AUTO_CONTEXT" = "1" ] && echo "  handoff:  $HANDOFF_FILE_ABS"
[ -n "$CONTEXT_DIR" ] && echo "  context:  $CONTEXT"
[ -n "$REVIEWER" ] && echo "  reviewer: $REVIEWER (auto-dispatched on /task-review)"
[ -n "$WORKFLOW" ] && echo "  workflow: $WORKFLOW"
[ "$PANE" != "$ASSIGNER" ] || echo "  dispatch: none, this is your own task"
[ "$DISPATCH_UNSUBMITTED" = 1 ] && echo "  dispatch: unsubmitted in $PANE (queued, do not re-run /task-assign)"
echo
echo "Track with: /task-status $ID"
[ "$DISPATCH_UNSUBMITTED" = 1 ] && sched_warn_unsubmitted "$PANE" "assignment packet"
exit 0
