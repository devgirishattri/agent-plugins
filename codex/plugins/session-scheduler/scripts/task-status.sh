#!/usr/bin/env bash
# task-status.sh — Show scheduler task status
# Usage: task-status.sh [id|--all|--pending|--mine|--by-stage|--by-workflow|--workflow ID]
# Evidence views: task-status.sh ID --review-delivery BASENAME DELIVERY_SHA256
#                 task-status.sh ID --review-packet REQUEST PACKET_SHA256
#                 task-status.sh ID --approval REQUEST SUBJECT AUDIT_TTL_MINUTES
# Flags column: OVERDUE (past eta_at while still actionable — not done, not
# blocked), STALE (assigned/review with no update for
# SESSION_SCHEDULER_STALE_MINUTES, default 30).
# Supported platforms: macOS, Linux
set -uo pipefail

source "$(dirname "$0")/lib.sh"

case "${1:-}" in
  --board|--doctor)
    [ "$#" = 1 ] || { echo "ERROR: $1 takes no arguments." >&2; exit 1; }
    if [ "$1" = --board ]; then
      exec bash "$SCHEDULER_SCRIPTS_DIR/task-board.sh"
    fi
    exec bash "$SCHEDULER_SCRIPTS_DIR/scheduler-doctor.sh" ;;
  -h|--help)
    [ "$#" = 1 ] || exit 1
    echo "Usage: task-status.sh [ID|--board|--doctor|--active|--mine|--all|--pending|--by-stage|--by-workflow|--workflow ID]"
    echo "Evidence: ID --review-packet REQUEST SHA256 | ID --review-delivery BASENAME SHA256 | ID --approval REQUEST SUBJECT TTL_MIN"
    exit 0 ;;
esac

require_jq || exit 1
ensure_dirs || exit 1

MODE="${1:---active}"
if [ "${2:-}" = "--review-delivery" ] || [ "${2:-}" = "--review-packet" ] || [ "${2:-}" = "--approval" ]; then
  validate_task_id "$MODE" || exit 1
  # These views disclose a packet or check the owner's audit evidence. Require
  # live ancestry even when a read-only status lookup could use the claimed name.
  actor=$(resolve_pane_actor) || exit 1
  exec python3 -I -B "$SCHEDULER_SCRIPTS_DIR/review/evidence.py" "$actor" "$@"
fi
if [ "$#" -gt 1 ] && { [ "$MODE" != "--workflow" ] || [ "$#" -ne 2 ]; }; then
  echo "ERROR: unexpected task-status arguments." >&2
  exit 1
fi
WORKFLOW_FILTER=""
if [ "$MODE" = "--workflow" ]; then
  require_flag_value "$@" || exit 1
  WORKFLOW_FILTER="${2:-}"
  validate_route_name "workflow id" "$WORKFLOW_FILTER" || exit 1
fi
MINE=""
if [ "$MODE" = --mine ]; then MINE=$(resolve_pane_actor --read-only) || exit 1; fi

ROW_FILTER='[.id,.status,(.meta.workflow_id // .workflow_id // "-"),(.stage // "-"),(if (.assignee // "") == "" then "-" else .assignee end),(.reviewer // "-"),.assigner,.updated_at,.name] | @tsv'

# Verdict events are shown observationally: this script never writes, never
# reconciles a pending outcome, and prints a verdict body only after the
# artifact's recorded SHA-256 has been verified.
# jq text for one event's notification state (shared by both views).
# shellcheck disable=SC2016  # jq program text, not shell
VERDICT_STATE_JQ='(.notification.state // "unknown") as $st
  | if $st == "pending" then "pending (UNCONFIRMED: no outcome was recorded; the notification may or may not have been sent)"
    elif $st == "delivered" then "delivered"
    elif $st == "queued" then "queued (durable, receipt unconfirmed)"
    elif $st == "inline-fallback" then "inline-fallback (durable dispatch failed; a bounded pointer was sent inline; a duplicate pointer is possible)"
    elif $st == "failed" then "failed (delivery not confirmed: the transport reported failure; the verdict artifact is durable)"
    elif $st == "not-required" then "not-required (no distinct assigner to notify)"
    else $st end'

print_verdict_events() {
  local file="$1" id count ve artifact sha
  count=$(jq -r '((.meta | objects | .verdict_events) // {}) | length' "$file" 2>/dev/null) || return 0
  [ "${count:-0}" -gt 0 ] 2>/dev/null || return 0
  id=$(jq -r '.id // empty' "$file" 2>/dev/null)
  echo
  echo "Verdict events (observational; this view never changes the ledger):"
  jq -r '((.meta | objects | .verdict_events) // {}) | to_entries | sort_by(.value.created_at // "") | .[] | .value as $e
    | "  event \($e.event_id // .key): \($e.transition // "?") by \($e.actor // "?") at \($e.created_at // "?")",
      "    route: \($e.route_to // "none")   request: \($e.request_msg_id // "unknown")   generation: \($e.generation // "n/a")",
      "    artifact: \($e.artifact // "?") sha256:\($e.artifact_sha256 // "?")",
      "    notification: \($e | '"$VERDICT_STATE_JQ"')"' "$file" 2>/dev/null
  while IFS=$'\t' read -r ve artifact sha; do
    [[ "$ve" =~ ^[a-f0-9]{16}$ ]] && [[ "$sha" =~ ^[a-f0-9]{64}$ ]] || continue
    echo
    if [ "$artifact" != "$(verdict_artifact_path "$id" "$ve")" ]; then
      echo "--- verdict $ve: artifact path is not the expected one; body not shown ---"
      continue
    fi
    if command -v python3 >/dev/null 2>&1 && [ -f "$SCHEDULER_SCRIPTS_DIR/verdict-file.py" ] \
       && body=$(python3 -I "$SCHEDULER_SCRIPTS_DIR/verdict-file.py" show --path "$artifact" --sha "$sha" 2>/dev/null); then
      echo "--- verdict $ve (SHA-256 verified) ---"
      printf '%s\n' "$body"
      echo "--- end verdict $ve ---"
    else
      echo "--- verdict $ve: artifact missing, changed, or unreadable; body not shown ---"
    fi
  done < <(jq -r '((.meta | objects | .verdict_events) // {}) | to_entries | sort_by(.value.created_at // "") | .[] | [(.value.event_id // .key), (.value.artifact // ""), (.value.artifact_sha256 // "")] | @tsv' "$file" 2>/dev/null)
}

# One line per verdict event of a task file, for the table views.
verdict_event_rows() {
  # shellcheck disable=SC2016
  jq -r '.id as $id | ((.meta | objects | .verdict_events) // {}) | to_entries | sort_by(.value.created_at // "") | .[] | .value as $e
    | [$id, ($e.event_id // .key), ($e.transition // "?"), ("request:" + ($e.request_msg_id // "unknown")),
       ("notification:" + (($e.notification.state // "unknown") | if . == "pending" then "pending (unconfirmed)" else . end))] | @tsv' "$1" 2>/dev/null
}

# Single-task detail: row + flags + dependency statuses.
case "$MODE" in
  --all|--active|--pending|--mine|--by-stage|--by-workflow|--workflow) : ;;
  -*)
    echo "ERROR: Usage: task-status.sh [id|--all|--pending|--mine|--by-stage|--by-workflow|--workflow ID]" >&2
    exit 1
    ;;
  *)
    id="$MODE"
    task=$(task_file "$id") || exit 1
    [ -f "$task" ] || { echo "ERROR: Task not found: $id" >&2; exit 1; }
    printf 'ID\tStatus\tWorkflow\tStage\tAssignee\tReviewer\tAssigner\tUpdated\tName\n'
    jq -r "$ROW_FILTER" "$task"
    flags=$(task_flags "$task")
    [ "$flags" != "-" ] && printf 'Flags\t%s\n' "$flags"
    home=$(jq -r '.meta.scheduler_home // .scheduler_home // empty' "$task")
    [ -n "$home" ] && printf 'Scheduler home\t%s\n' "$home"
    jq -r '.meta | objects | .review_request_msg_id | strings
      | select(test("^[a-f0-9]{8,16}\\z")) | "Review request\t" + .' "$task"
    # Inline findings must survive a lost notification. File verdicts have a
    # separate verified view below. Keep their history excerpts out of it.
    jq -r '.history | arrays | .[] | objects
      | select((.note | type) == "string")
      | select(.event == "review" or .event == "review-dispatching" or .event == "reconciled"
          or ((.event == "blocked" or .event == "done" or .event == "admitted")
              and (.note | test("[(]verdict .* sha256:[0-9a-f]{64}[)]") | not)))
      | "Review/recovery note\t" + ({ts, event, actor, note} | tojson)' "$task"
    jq -r '.meta | objects
      | (select(.review_dispatch_status != null)
          | "Review dispatch\t" + ({review_dispatch_status, review_dispatched_at} | tojson)),
        (.last_ack | objects | "Last acknowledgement\t" + ({event, target, status, at} | tojson))' "$task"
    jq -r '.meta.review_supersession | objects
      | "Superseded review (no approval)\t" + tojson' "$task"
    print_verdict_events "$task"
    deps=$(jq -r '(.depends_on // [])[]' "$task" 2>/dev/null)
    if [ -n "$deps" ]; then
      echo "Dependencies:"
      while IFS= read -r dep; do
        [ -z "$dep" ] && continue
        dfile=$(task_file "$dep" 2>/dev/null) || dfile=""
        if [ -n "$dfile" ] && [ -f "$dfile" ]; then
          dstatus=$(jq -r '.status // ""' "$dfile")
          if task_has_contract "$dep"; then
            cstate=$(contract_state "$dep") || true
            dstatus="$dstatus (contract: $cstate)"
          fi
        else
          dstatus="missing"
        fi
        printf '  %s\t%s\n' "$dep" "$dstatus"
      done <<< "$deps"
    fi
    exit 0
    ;;
esac

if [ "$MODE" = "--by-stage" ] || [ "$MODE" = "--by-workflow" ]; then
  rows=""
  shown=0
  group_label="Stage"
  if [ "$MODE" = "--by-workflow" ]; then
    group_label="Workflow"
  fi
  for file in "$TASKS_DIR"/*.json; do
    [ -f "$file" ] || continue
    if [ "$MODE" = "--by-workflow" ]; then
      # A workflow view represents the whole arc, including completed steps.
      # Records without a workflow id do not belong to a workflow group.
      group=$(jq -r '.meta.workflow_id // .workflow_id // empty' "$file" 2>/dev/null) || continue
      [ -n "$group" ] || continue
    else
      status=$(jq -r '.status // ""' "$file" 2>/dev/null) || continue
      [ "$status" = "done" ] && continue
      group=$(jq -r '.stage // "(none)"' "$file" 2>/dev/null) || continue
    fi
    row=$(jq -r --arg group "$group" '[$group,.id,.status,(if (.assignee // "") == "" then "-" else .assignee end),(.reviewer // "-"),.assigner,.updated_at,.name] | @tsv' "$file" 2>/dev/null) || continue
    flags=$(task_flags "$file")
    rows="${rows}${row}"$'\t'"${flags}"$'\n'
    shown=$((shown + 1))
  done
  if [ "$shown" -eq 0 ]; then
    if [ "$MODE" = "--by-workflow" ]; then
      echo "No tasks with a workflow id in $TASKS_DIR."
    else
      echo "No non-done tasks in $TASKS_DIR."
    fi
    exit 0
  fi
  printf '%s' "$rows" | sort -t '	' -k1,1 | awk -F'\t' -v label="$group_label" '
    $1 != prev {
      if (prev != "") print ""
      print label ": " $1
      print "  ID\tStatus\tAssignee\tReviewer\tAssigner\tUpdated\tFlags\tName"
      prev = $1
    }
    {
      printf "  %s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n", $2, $3, $4, $5, $6, $7, $9, $8
    }'
  exit 0
fi

printf 'ID\tStatus\tWorkflow\tStage\tAssignee\tReviewer\tAssigner\tUpdated\tFlags\tName\n'
WORKFLOW_ROWS=""
vrows=""

for file in "$TASKS_DIR"/*.json; do
  [ -f "$file" ] || continue
  row=""
  case "$MODE" in
    --all)
      row=$(jq -r "$ROW_FILTER" "$file")
      ;;
    --pending)
      row=$(jq -r "select(.status == \"created\") | $ROW_FILTER" "$file")
      ;;
    --active)
      row=$(jq -r "select(.status != \"done\" and .status != \"blocked\") | $ROW_FILTER" "$file")
      ;;
    --mine)
      row=$(jq -r --arg mine "$MINE" "select(.assignee == \$mine or .assigner == \$mine or .reviewer == \$mine) | $ROW_FILTER" "$file")
      ;;
    --workflow)
      selection=$(workflow_row "$WORKFLOW_FILTER" "$file" "$ROW_FILTER") || exit 1
      [ -n "$selection" ] || continue
      row="${selection%%$'\n'*}"
      WORKFLOW_ROWS+="${selection#*$'\n'}"$'\n'
      ;;
  esac
  [ -z "$row" ] && continue
  flags=$(task_flags "$file")
  # Reorder: id status workflow stage assignee reviewer assigner updated FLAGS name
  printf '%s\n' "$row" | awk -F'\t' -v flags="$flags" \
    '{ printf "%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n", $1, $2, $3, $4, $5, $6, $7, $8, flags, $9 }'
  vev=$(verdict_event_rows "$file")
  [ -n "$vev" ] && vrows="${vrows}${vev}"$'\n'
done
if [ "$MODE" = --workflow ]; then
  printf '%s' "$WORKFLOW_ROWS" | workflow_summary || exit 1
fi
if [ -n "$vrows" ]; then
  echo
  echo "Verdict events (observational; run task-status <id> for the full verdict):"
  printf '%s' "$vrows" | sed 's/^/  /'
fi
exit 0
