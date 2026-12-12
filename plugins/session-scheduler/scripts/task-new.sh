#!/usr/bin/env bash
# task-new.sh — create a new task in the ledger.
# Usage: task-new.sh <name> [--meta key=value ...] [--stage NAME] [--workflow ID] [--reviewer PANE] [--depends-on id1,id2] [--assign PANE [--eta MIN] [--context NAME|auto] (--prompt TEXT | --prompt-file PATH)]
set -uo pipefail

source "$(dirname "$0")/lib.sh"

require_jq || exit 1
# The assigner is resolved before the first write. A caller with no pane
# identity in its environment is anonymous ('?'); a claimed pane identity is
# verified against the tmux pane that owns this process and a failure stops
# here, changing nothing (see current_pane_name in lib.sh).
ASSIGNER=$(current_pane_name) || exit 1
ensure_dirs || exit 1

USAGE="Usage: task-new.sh <name> [--meta k=v ...] [--stage NAME] [--workflow ID] [--reviewer PANE] [--depends-on id1,id2] [--assign PANE [--eta MIN] [--context NAME|auto] (--prompt TEXT | --prompt-file PATH)]"

NAME="${1:-}"
if [ -z "$NAME" ]; then
  echo "ERROR: task name required. $USAGE" >&2
  exit 1
fi
# The task NAME is positional, so anything flag-shaped in that slot is a
# mistake, not a name. Without this guard `task-new.sh --help` silently
# created a task literally named "--help" (observed 2026-07-27) — a typo or a
# reflexive --help polluted the active board with junk that then had to be
# hunted down and deleted by hand.
case "$NAME" in
  -h|--help)
    echo "$USAGE"
    exit 0
    ;;
  -*)
    echo "ERROR: task name must not start with '-' (got '$NAME'). $USAGE" >&2
    exit 1
    ;;
esac
shift

# A value-taking flag with nothing after it must error, not spin: under
# `set -u` a failed `shift 2` leaves "$@" unchanged and the loop never ends.
need_value() {
  if [ "$#" -lt 2 ] || [ -z "$2" ]; then
    echo "ERROR: $1 requires a value. $USAGE" >&2
    exit 1
  fi
}

META_JSON='{}'
STAGE=""
DEPENDS_RAW=""
REVIEWER=""
NEW_PANE=""
wf=""
while [ $# -gt 0 ]; do
  case "$1" in
    --reviewer)
      need_value "$@"
      REVIEWER="$2"
      shift 2
      validate_pane_name "$REVIEWER" "reviewer pane" || exit 1
      ;;
    --assign)
      shift
      [ "$#" -ge 3 ] || { echo "ERROR: --assign needs a pane and a prompt." >&2; exit 1; }
      parse_new_assignment "$@" || exit 1
      break ;;
    --meta)
      need_value "$@"
      pair="$2"
      shift 2
      if [[ "$pair" != *=* ]]; then
        echo "ERROR: --meta expects key=value, got '$pair'" >&2
        exit 1
      fi
      key="${pair%%=*}"
      val="${pair#*=}"
      META_JSON=$(printf '%s' "$META_JSON" | jq --arg k "$key" --arg v "$val" '. + {($k): $v}')
      ;;
    --stage)
      need_value "$@"
      STAGE="$2"
      shift 2
      validate_stage "$STAGE" || exit 1
      ;;
    --workflow|--workflow-id)
      need_value "$@"
      wf="$2"
      shift 2
      validate_workflow_id "$wf" || exit 1
      META_JSON=$(printf '%s' "$META_JSON" | jq --arg v "$wf" '. + {workflow_id: $v}')
      ;;
    --depends-on)
      need_value "$@"
      DEPENDS_RAW="$2"
      shift 2
      if [ -z "$DEPENDS_RAW" ]; then
        echo "ERROR: --depends-on expects a comma-separated list of task ids." >&2
        exit 1
      fi
      ;;
    *)
      echo "ERROR: unknown arg: $1" >&2
      exit 1
      ;;
  esac
done

if jq -e '.approval_mode == "git"' <<< "$META_JSON" >/dev/null; then
  if [ "$STAGE" != execute ] || [ -z "$wf" ] || [ -z "$REVIEWER" ] || [ -z "$ASSIGNER" ] ||
      [ "$ASSIGNER" = "?" ] || [ "$ASSIGNER" = "$REVIEWER" ] || [ "$ASSIGNER" = "$NEW_PANE" ]; then
    echo "ERROR: reviewed Git needs --stage execute, --workflow and a distinct owner, executor and --reviewer." >&2
    exit 1
  fi
fi

# Validate dependencies: each id must be well-formed and exist in the ledger.
DEPENDS_JSON='[]'
if [ -n "$DEPENDS_RAW" ]; then
  IFS=',' read -ra dep_ids <<< "$DEPENDS_RAW"
  for dep in "${dep_ids[@]}"; do
    dep=$(printf '%s' "$dep" | tr -d '[:space:]')
    [ -z "$dep" ] && continue
    validate_task_id "$dep" || exit 1
    if ! task_exists "$dep"; then
      echo "ERROR: dependency '$dep' does not exist in the ledger. Create it first with /task-new." >&2
      exit 1
    fi
    DEPENDS_JSON=$(printf '%s' "$DEPENDS_JSON" | jq --arg d "$dep" '. + [$d]')
  done
fi

if ! ID=$(generate_task_id); then
  echo "ERROR: task NOT created — could not generate a task id (needs od reading /dev/urandom; there is no fallback)." >&2
  exit 1
fi
NOW=$(iso_now)

JSON=$(jq -n \
  --arg id "$ID" \
  --arg name "$NAME" \
  --arg status "created" \
  --arg assigner "$ASSIGNER" \
  --arg now "$NOW" \
  --arg stage "$STAGE" \
  --arg reviewer "$REVIEWER" \
  --argjson meta "$META_JSON" \
  --argjson depends "$DEPENDS_JSON" \
  '{id: $id, name: $name, status: $status,
    stage: (if $stage == "" then null else $stage end),
    assigner: $assigner, assignee: null, prompt_file: null,
    reviewer: (if $reviewer == "" then null else $reviewer end),
    depends_on: $depends,
    created_at: $now, updated_at: $now,
    started_at: null, eta_at: null,
    meta: $meta,
    history: [{ts: $now, event: "created", actor: $assigner, note: ""}]}')

# "create" = exclusive (O_EXCL) creation: an id collision is refused, never
# replaces an existing task file.
if ! task_write "$ID" "$JSON" create; then
  echo "ERROR: task NOT created — ledger write failed for $ID." >&2
  exit 1
fi

echo "Created task: $ID"
echo "  name:     $NAME"
echo "  status:   created"
echo "  assigner: $ASSIGNER"
[ -n "$STAGE" ]    && echo "  stage:    $STAGE"
[ -n "$REVIEWER" ] && echo "  reviewer: $REVIEWER"
if [ "$DEPENDS_JSON" != "[]" ]; then
  echo "  depends:  $(printf '%s' "$DEPENDS_JSON" | jq -r 'join(", ")')"
fi
echo
if [ -n "$NEW_PANE" ]; then
  assign_created_task
  exit $?
fi
echo "Next: /task-assign <pane> $ID '<prompt>'"
