#!/usr/bin/env bash
# workspace-restart.sh — session-workspace 'restart' verb (Phase D).
# stop (--confirmed, implicit) followed by start, for the same target.
# Accepts --no-save (the old hand-maintained launchers' `restart` did not —
# see defect #12 in the session-workspace plan).
#
# Peer orchestrators (schema v6 with `peers`): who may restart what is checked
# before anything is stopped (instances.sh). An orchestrator may not restart an
# orchestrator session or `all`, and a worker pane restarts nothing. Restarting
# an orchestrator session ends the workers it owned (they live in its tmux
# session), and their records go with them.
#
# Project layouts: an orchestrator that was started with --runtime, --model or
# --effort starts with the same choice again. `all` does this for the first one and
# does not bring copies back. The choice, the lists and the caps are checked before
# anything is stopped, under the project lock. The restart keeps that lock until the
# start is finished, so no other start can take the place in between. It is one
# process: it becomes the stop (--then-start) and then the start, and `exec` keeps
# the PID that the lock records.
#
# Services: a port that a program on another terminal holds, and a missing curl for a
# browser, are refused before the stop.
#
# Usage: workspace-restart.sh [TARGET|all] [--config PATH] [--no-save]
#          [--no-agents] [--no-services] [--no-attach]
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
source "$HERE/lib.sh"
source "$HERE/instances.sh"

usage() {
  cat >&2 <<'EOF'
Usage: workspace-restart.sh [TARGET|all] [--config PATH] [--no-save]
         [--no-agents] [--no-services] [--no-attach]
EOF
}

TARGET="all"
TARGET_GIVEN=0
CONFIG_OVERRIDE=""
NO_SAVE=0
NO_AGENTS=0
NO_SERVICES=0
declare -a START_PASSTHRU=()

while [ $# -gt 0 ]; do
  case "$1" in
    --config) sw_require_value "$@"; CONFIG_OVERRIDE="$2"; START_PASSTHRU+=(--config "$2"); shift 2 ;;
    --no-save) NO_SAVE=1; shift ;;
    --no-agents|--no-services|--no-attach)
      [ "$1" != --no-agents ] || NO_AGENTS=1
      [ "$1" != --no-services ] || NO_SERVICES=1
      START_PASSTHRU+=("$1"); shift ;;
    -h|--help) usage; exit 0 ;;
    all) TARGET="all"; TARGET_GIVEN=1; shift ;;
    -*) echo "ERROR: unknown option: $1" >&2; usage; exit 1 ;;
    *) TARGET="$1"; TARGET_GIVEN=1; shift ;;
  esac
done

# Peers: refuse before anything is stopped. The stop and start steps check the
# same rules again. A versioned file has no lock here; each step takes it itself.
ensure_jq
ensure_tmux
sw_tmux_bind
RESTART_CONFIG_PATH="$(resolve_project_config_path "$CONFIG_OVERRIDE")" || exit 1
CONFIG_PATH="$RESTART_CONFIG_PATH"
CONFIG_JSON="$(load_workspace_config_raw "$CONFIG_PATH")" || exit 1
TARGET="$(sw_canonical_target "$TARGET")"
START_TARGET="$TARGET"
ONE_PROCESS=0
if sw_inst_peers "$CONFIG_JSON"; then
  # shellcheck disable=SC2034  # read by sw_caller_resolve (instances.sh)
  PROJECT_ID="$(printf '%s' "$CONFIG_JSON" | jq -r '.project.id')"
  # One state home for the lock and the registry (instances.sh).
  sw_inst_normalize_state_home
  if sw_advisory; then
    sw_lock_end_on_signals
    sw_lock_acquire "$PROJECT_ID" || exit 1
    ONE_PROCESS=1
    sw_inst_reload || exit 1
  fi
  sw_caller_resolve
  sw_caller_check_session_verb "restart" "$TARGET_GIVEN" "$TARGET" 0 0 ""
  # A restart is a start: refuse before the stop (upgrade guard, instances.sh).
  sw_legacy_guard "$TARGET"
  # `start development` in a terminal picks an orchestrator by itself. Written
  # as development-1 it starts exactly the session that was stopped.
  if sw_advisory && [ "$TARGET" = "$(printf '%s' "$CONFIG_JSON" | jq -r '.peers.session')" ]; then
    START_TARGET="$TARGET-1"
  fi
  # Who runs this command. The start asks the same, and an answer that is missing only
  # then would leave everything stopped.
  if sw_advisory; then
    CALLER="$(sw_caller_pane)" || exit 1
    START_PASSTHRU+=(--restart-caller "$CALLER")
  fi
  ORCH_INDEX=""
  if sw_advisory; then ORCH_INDEX="$(sw_orchestrator_index "$TARGET")"; fi
  if [ -n "$ORCH_INDEX" ]; then
    CHOICE_ROW="$(printf '%s' "$CONFIG_JSON" | jq -L "$HERE" -r --argjson n "$ORCH_INDEX" '
      include "runtime";
      . as $cfg | [.sessions[] | select(.instance.index == $n) | .instance.selection // empty][0] // empty
      | [.runtime, .model, .effort, (choice_error($cfg; "orchestrator"; ["runtime", "model", "effort"]) // "")] | @tsv')" || exit 1
    if [ -n "$CHOICE_ROW" ]; then
      IFS=$'\t' read -r CHOICE_RUNTIME CHOICE_MODEL CHOICE_EFFORT CHOICE_ERROR <<<"$CHOICE_ROW"
      if [ -n "$CHOICE_ERROR" ]; then
        echo "ERROR: $PROJECT_ID-orchestrator-$ORCH_INDEX cannot start again with its settings: $CHOICE_ERROR. Nothing was stopped. Stop it, then start it with an allowed choice." >&2
        exit 1
      fi
      START_PASSTHRU+=(--runtime "$CHOICE_RUNTIME" --model "$CHOICE_MODEL" --effort "$CHOICE_EFFORT")
    fi
  fi
  AGENT_SESSIONS="[]"
  if sw_advisory; then AGENT_SESSIONS="$(sw_agent_sessions "$TARGET")" || exit 1; fi
  if [ "$AGENT_SESSIONS" != "[]" ]; then
    sw_inst_scan || true
    if [ "$SW_SCAN_UNKNOWN" -eq 1 ]; then
      echo "ERROR: tmux did not answer, so it is unknown which agents run. Nothing was stopped. Run the command again when tmux answers." >&2
      exit 1
    fi
    # The workers in these sessions end with the stop, so only the agents themselves start.
    AGENT_ROWS="$(sw_agent_rows "$AGENT_SESSIONS" | jq -c --arg p "$PROJECT_ID-" \
      'map(select(.name == $p + "lead" or (.name | ltrimstr($p) | test("\\Aorchestrator-[0-9]+\\z"))))')" || exit 1
    if [ "$NO_AGENTS" -eq 0 ]; then
      sw_cap_check "$AGENT_ROWS" \
        "$(printf '%s' "$CONFIG_JSON" | jq -c --arg t "$TARGET" '[.sessions[] | select($t == "all" or .id == $t) | .name]')" || exit 1
    fi
    sw_elsewhere_check "$AGENT_ROWS" "Nothing was stopped or started." || exit 1
  fi
fi

# Validate the target and configuration before stopping a healthy session.
declare -a PLAN_ARGS=("$TARGET" --json)
[ -n "$CONFIG_OVERRIDE" ] && PLAN_ARGS+=(--config "$CONFIG_OVERRIDE")
PLAN_JSON="$(bash "$HERE/workspace-plan.sh" "${PLAN_ARGS[@]}")" || exit 1
if [[ "$CONFIG_JSON" == *'"mcp_port"'* ]]; then
  MCP_PLAN="$(bash "$HERE/workspace-plan.sh" --config "$CONFIG_PATH" --json)" || exit 1
  sw_check_mcp_ports "$MCP_PLAN" "$TARGET" || exit 1
fi

# sw_restart_unknown — a query of the checks below failed, which is no answer.
sw_restart_unknown() {
  echo "ERROR: the services of this restart could not be checked. Nothing was stopped." >&2
  exit 1
}

# sw_restart_port_check — look at the service ports before the stop: the start would
# refuse one that is still held when everything is already stopped. The terminals of the
# panes that will end tell their programs from others (before_stop, service-ports.py).
sw_restart_port_check() {
  local names name scope rc=0 tty dead
  local -a ttys=()
  PROJECT_ID="$(printf '%s' "$CONFIG_JSON" | jq -r '.project.id')" || sw_restart_unknown
  scope="$(printf '%s' "$CONFIG_JSON" | jq -r '.behavior.stop_scope // "selected"')" || sw_restart_unknown
  names="$(printf '%s' "$PLAN_JSON" | jq -r --arg t "$TARGET" '.sessions[] | select($t == "all" or .id == $t) | .name')" || sw_restart_unknown
  if [ "$scope" = all ]; then
    sw_list_sessions || rc=$?
    names="$names"$'\n'"$(awk -F'\t' '{print $1}' <<<"$SW_LISTING")"
  fi
  while IFS= read -r name; do
    [ -n "$name" ] && [ "$rc" -ne 2 ] || continue
    sw_session_observe "$name" "$PROJECT_ID"
    case "$SW_SESSION_STATE" in
      absent|unmanaged) continue ;;
      managed) rc=0; sw_tmux_listing list-panes -s -t "$SW_SESSION_ID" -F "$(printf '#{pane_tty}\t#{pane_dead}')" || rc=$? ;;
      *) rc=2 ;;
    esac
    while IFS=$'\t' read -r tty dead; do
      [ -n "$tty" ] && [ "$dead" = 0 ] && ttys+=("$tty")
    done <<<"$SW_LISTING"
  done <<<"$names"
  if [ "$rc" -eq 2 ]; then
    echo "ERROR: tmux did not answer, so it is unknown whether the stop frees the service ports. Nothing was stopped. Run the command again when tmux answers." >&2
    return 1
  fi
  printf '%s' "$PLAN_JSON" | python3 "$HERE/service-ports.py" :before-stop "$TARGET" ${ttys[@]+"${ttys[@]}"}
}

# What the start refuses for services and can be known now (workspace-start.sh). The
# start checks the ports only for these schema versions; a default layout has version 6.
if [ "$NO_SERVICES" -eq 0 ]; then
  CHECK_PORTS="$(printf '%s' "$PLAN_JSON" | jq --arg t "$TARGET" '(.schema_version == 5 or .schema_version == 6)
    and any(.sessions[] | select($t == "all" or .id == $t) | .panes[]; (.browser | not) and .port != null and .command != null)')" || sw_restart_unknown
  CHECK_CURL="$(printf '%s' "$PLAN_JSON" | jq --arg t "$TARGET" \
    'any((.browsers // (if .browser != null then [.browser] else [] end))[]; $t == "all" or .session_id == $t)')" || sw_restart_unknown
  case "$CHECK_PORTS$CHECK_CURL" in truetrue|truefalse|falsetrue|falsefalse) ;; *) sw_restart_unknown ;; esac
  if [ "$CHECK_PORTS" = true ]; then
    command -v python3 >/dev/null 2>&1 || { echo "ERROR: python3 is required to check the service ports. Nothing was stopped." >&2; exit 1; }
    sw_restart_port_check || exit 1
  fi
  if [ "$CHECK_CURL" = true ] && ! command -v curl >/dev/null 2>&1; then
    echo "ERROR: curl is required to verify browser readiness. Nothing was stopped." >&2
    exit 1
  fi
fi

declare -a STOP_ARGS=("$TARGET" --confirmed)
[ -n "$CONFIG_OVERRIDE" ] && STOP_ARGS+=(--config "$CONFIG_OVERRIDE")
[ "$NO_SAVE" -eq 1 ] && STOP_ARGS+=(--no-save)

declare -a START_ARGS=("$START_TARGET")
[ "${#START_PASSTHRU[@]}" -gt 0 ] && START_ARGS+=("${START_PASSTHRU[@]}")

if [ "$ONE_PROCESS" -eq 1 ]; then
  exec bash "$HERE/workspace-stop.sh" "${STOP_ARGS[@]}" --then-start "${START_ARGS[@]}"
fi
bash "$HERE/workspace-stop.sh" "${STOP_ARGS[@]}" || exit 1
exec bash "$HERE/workspace-start.sh" "${START_ARGS[@]}"
