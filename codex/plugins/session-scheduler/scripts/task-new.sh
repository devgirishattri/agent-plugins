#!/usr/bin/env bash
# task-new.sh — Create a scheduler task
# Usage: task-new.sh <name> [--meta k=v ...] [--stage NAME] [--depends-on id1,id2] [--reviewer PANE] [--workflow ID] [--assign PANE [--eta MIN] [--context NAME|auto] (--prompt TEXT | --prompt-file PATH)]
# Supported platforms: macOS, Linux
set -uo pipefail

source "$(dirname "$0")/lib.sh"

if [ "$#" -lt 1 ]; then
  echo "ERROR: Usage: task-new.sh <name> [--meta k=v ...] [--stage NAME] [--depends-on id1,id2] [--reviewer PANE] [--workflow ID] [--assign PANE [--eta MIN] [--context NAME|auto] (--prompt TEXT | --prompt-file PATH)]" >&2
  exit 1
fi


NAME="$1"
# The task NAME is positional, so anything flag-shaped in that slot is a
# mistake, not a name. Without this guard `task-new.sh --help` silently
# created a task literally named "--help" (observed 2026-07-27), polluting the
# active board with junk that then had to be hunted down and deleted by hand.
case "$NAME" in
  -h|--help)
    echo "Usage: task-new.sh <name> [--meta k=v ...] [--stage NAME] [--depends-on id1,id2] [--reviewer PANE] [--workflow ID] [--assign PANE [--eta MIN] [--context NAME|auto] (--prompt TEXT | --prompt-file PATH)]"
    exit 0
    ;;
  -*)
    echo "ERROR: task name must not start with '-' (got '$NAME'). Usage: task-new.sh <name> [--meta k=v ...] [--stage NAME] [--depends-on id1,id2] [--reviewer PANE] [--workflow ID] [--assign PANE [--eta MIN] [--context NAME|auto] (--prompt TEXT | --prompt-file PATH)]" >&2
    exit 1
    ;;
esac
require_jq || exit 1
ASSIGNER=$(current_pane_name) || exit 1
ensure_dirs || exit 1
shift
meta_json='{}'
STAGE=""
DEPENDS_RAW=""
REVIEWER=""
NEW_PANE=""
WORKFLOW_ID=""
while [ "$#" -gt 0 ]; do
  require_flag_value "$@" || exit 1
  case "$1" in
    --assign)
      shift
      [ "$#" -ge 3 ] || { echo "ERROR: --assign needs a pane and a prompt." >&2; exit 1; }
      parse_new_assignment "$@" || exit 1
      break ;;
    --meta)
      [ "$#" -ge 2 ] || { echo "ERROR: --meta requires k=v." >&2; exit 1; }
      item="$2"
      case "$item" in
        *=*)
          key="${item%%=*}"
          value="${item#*=}"
          meta_json=$(printf '%s\n' "$meta_json" | jq --arg key "$key" --arg value "$value" '. + {($key): $value}')
          ;;
        *)
          echo "ERROR: --meta value must be k=v: $item" >&2
          exit 1
          ;;
      esac
      shift 2
      ;;
    --stage)
      [ "$#" -ge 2 ] || { echo "ERROR: --stage requires a label." >&2; exit 1; }
      STAGE="$2"
      validate_stage "$STAGE" || exit 1
      shift 2
      ;;
    --depends-on)
      [ "$#" -ge 2 ] || { echo "ERROR: --depends-on requires a comma-separated id list." >&2; exit 1; }
      DEPENDS_RAW="$2"
      shift 2
      ;;
    --reviewer)
      [ "$#" -ge 2 ] || { echo "ERROR: --reviewer requires a pane name." >&2; exit 1; }
      REVIEWER="$2"
      validate_route_name "reviewer pane" "$REVIEWER" || exit 1
      shift 2
      ;;
    --workflow|--workflow-id)
      [ "$#" -ge 2 ] || { echo "ERROR: --workflow requires an id." >&2; exit 1; }
      WORKFLOW_ID="$2"
      validate_route_name "workflow id" "$WORKFLOW_ID" || exit 1
      shift 2
      ;;
    *)
      echo "ERROR: Unknown option: $1" >&2
      exit 1
      ;;
  esac
done

if jq -e '.approval_mode == "git"' <<< "$meta_json" >/dev/null; then
  if [ "$STAGE" != execute ] || [ -z "$WORKFLOW_ID" ] || [ -z "$REVIEWER" ] || [ -z "$ASSIGNER" ] ||
      [ "$ASSIGNER" = "?" ] || [ "$ASSIGNER" = "$REVIEWER" ] || [ "$ASSIGNER" = "$NEW_PANE" ]; then
    echo "ERROR: reviewed Git needs --stage execute, --workflow and a distinct owner, executor and --reviewer." >&2
    exit 1
  fi
fi

# Validate dependencies: each id must be well-formed and exist in the ledger.
depends_json='[]'
if [ -n "$DEPENDS_RAW" ]; then
  IFS=',' read -ra dep_ids <<< "$DEPENDS_RAW"
  for dep in "${dep_ids[@]}"; do
    dep=$(printf '%s' "$dep" | tr -d '[:space:]')
    [ -z "$dep" ] && continue
    validate_task_id "$dep" || exit 1
    depends_json=$(printf '%s\n' "$depends_json" | jq --arg d "$dep" '. + [$d]') || exit 1
  done
fi

if ! ID=$(generate_id); then
  echo "ERROR: could not generate a task id (needs od reading /dev/urandom); nothing was created." >&2
  exit 1
fi
FILE=$(task_file "$ID") || exit 1
if [ "$depends_json" = "[]" ]; then
  lock_task_for_command "$ID" || exit 1
else
  # Cleanup holds each candidate's lock for its final selection check and
  # removal. Check parents under those locks until this child is published.
  keys=$(jq -r --arg id "$ID" '
    if index($id) != null then error("A task cannot depend on itself")
    else . + [$id] | unique[] end' <<< "$depends_json") || exit 1
  lock_task_batch_for_command "$keys" || exit 1
  while IFS= read -r dep; do
    [ "$dep" != "$ID" ] || continue
    dep_file=$(task_file "$dep") || exit 1
    if [ ! -f "$dep_file" ] || [ -L "$dep_file" ]; then
      echo "ERROR: Dependency does not exist in the ledger: $dep" >&2
      exit 1
    fi
  done <<< "$keys"
fi
[ ! -e "$FILE" ] && [ ! -L "$FILE" ] || { echo "ERROR: task ID collision: $ID" >&2; exit 1; }
NOW=$(now_iso)

jq -n \
  --arg id "$ID" \
  --arg name "$NAME" \
  --arg status "created" \
  --arg assigner "$ASSIGNER" \
  --arg created "$NOW" \
  --arg stage "$STAGE" \
  --arg reviewer "$REVIEWER" \
  --arg workflow "$WORKFLOW_ID" \
  --argjson meta "$meta_json" \
  --argjson depends "$depends_json" \
  '{
    id:$id,
    name:$name,
    status:$status,
    stage:(if $stage == "" then null else $stage end),
    assigner:$assigner,
    assignee:"",
    reviewer:(if $reviewer == "" then null else $reviewer end),
    prompt_file:"",
    depends_on:$depends,
    created_at:$created,
    updated_at:$created,
    started_at:null,
    eta_at:null,
    meta:($meta + (if $workflow == "" then {} else {workflow_id:$workflow} end)),
    history:[{ts:$created,event:"created",actor:$assigner,note:$name}]
  }' | write_json_atomic "$FILE" create || exit 1

echo "Created task $ID: $NAME"
[ -n "$STAGE" ] && echo "Stage: $STAGE"
[ -n "$REVIEWER" ] && echo "Reviewer: $REVIEWER"
[ -n "$WORKFLOW_ID" ] && echo "Workflow: $WORKFLOW_ID"
if [ "$depends_json" != "[]" ]; then
  echo "Depends on: $(printf '%s\n' "$depends_json" | jq -r 'join(", ")')"
fi
if [ -n "$NEW_PANE" ]; then
  # Dispatch only after releasing all creation and prerequisite locks.
  trap - EXIT INT TERM
  if [ "$depends_json" = "[]" ]; then
    release_task_lock "$ID" || exit 1
  else
    _release_task_batch
  fi
  assign_created_task
  exit $?
fi
exit 0
