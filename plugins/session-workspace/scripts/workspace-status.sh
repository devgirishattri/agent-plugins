#!/usr/bin/env bash
# workspace-status.sh — session-workspace 'status' verb (Phase D). Read-only:
# reports session/pane/role/runtime/configured-model/effort/cwd/process/health for
# every planned pane. Never mutates tmux or any state file.
#
# Per pane it also reports `running` (a live, managed pane whose runtime or
# command was really launched), the idle-stop watcher's view for a pane with
# idle_stop_minutes, and the last recorded stop (when, why) for a pane that
# `workspace stop --pane` or its idle watcher stopped. Every configured
# browser gets one health line for its DevTools endpoint (up/down, the
# Browser string /json/version answers, and how many CDP clients are
# connected), so a coordinator can confirm the endpoint before a browser
# smoke. `--pane NAME` (repeatable, with a session TARGET) narrows the report
# to those service panes.
#
# A tmux listing that fails is not "not running": the affected rows report
# health "unknown" (exit 0; the other fields keep their empty or false values).
#
# Peer orchestrators (schema v6 with `peers`): a worker pane may sit in a window
# of its own (hidden), so its lookup covers the whole session, and its row
# gains `worker: {name, role, checkout, owner, visible, running}`. `visible` is
# read from tmux when the pane runs (its window is the orchestrator's window),
# else it is the recorded value. The human report adds one line per worker.
#
# Usage: workspace-status.sh [TARGET|all] [--config PATH] [--json] [--pane NAME...]
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
source "$HERE/lib.sh"
source "$HERE/config.sh"
source "$HERE/validate-config.sh"
source "$HERE/tmux-lib.sh"
source "$HERE/instances.sh"

usage() { echo "Usage: workspace-status.sh [TARGET|all] [--config PATH] [--json] [--pane NAME...]" >&2; }

TARGET="all"
CONFIG_OVERRIDE=""
JSON_MODE=0
declare -a PANE_ARGS=()

while [ $# -gt 0 ]; do
  case "$1" in
    --config) sw_require_value "$@"; CONFIG_OVERRIDE="$2"; shift 2 ;;
    --pane)
      if [ $# -lt 2 ] || [ -z "$2" ] || [ "${2#-}" != "$2" ]; then
        echo "ERROR: --pane requires a pane name" >&2; usage; exit 1
      fi
      PANE_ARGS+=("$2"); shift 2 ;;
    --json) JSON_MODE=1; shift ;;
    -h|--help) usage; exit 0 ;;
    all) TARGET="all"; shift ;;
    -*) echo "ERROR: unknown option: $1" >&2; usage; exit 1 ;;
    *) TARGET="$1"; shift ;;
  esac
done

ensure_jq
ensure_tmux
sw_tmux_bind

CONFIG_PATH="$(resolve_project_config_path "$CONFIG_OVERRIDE")" || exit 1
CONFIG_JSON="$(load_workspace_config_raw "$CONFIG_PATH")" || exit 1
if ! validate_workspace_config "$CONFIG_JSON" "$CONFIG_PATH"; then
  echo "ERROR: config failed validation: $CONFIG_PATH" >&2
  print_validation_errors
  exit 1
fi
PROJECT_ID="$(printf '%s' "$CONFIG_JSON" | jq -r '.project.id')"
TARGET="$(sw_canonical_target "$TARGET")"

if [ "$TARGET" != "all" ]; then
  if ! printf '%s' "$CONFIG_JSON" | jq -e --arg t "$TARGET" '[(.sessions // [])[].id] | index($t) != null' >/dev/null; then
    KNOWN_IDS="$(printf '%s' "$CONFIG_JSON" | jq -r '[(.sessions // [])[].id] | join(", ")')"
    echo "ERROR: unknown session target \"$TARGET\" (known: $KNOWN_IDS)" >&2
    exit 1
  fi
fi

if [ "${#PANE_ARGS[@]}" -gt 0 ] && [ "$TARGET" = "all" ]; then
  echo "ERROR: --pane needs one explicit session: workspace status SESSION --pane NAME" >&2
  exit 1
fi

PLAN_JSON="$(bash "$HERE/workspace-plan.sh" --config "$CONFIG_PATH" --json)" || exit 1
# On stderr, so --json output keeps its shape.
if OLD_SESSION_NOTICE="$(sw_legacy_notice)"; then echo "WARNING: $OLD_SESSION_NOTICE" >&2; fi

SELECTED_JSON="null"
if [ "${#PANE_ARGS[@]}" -gt 0 ]; then
  SELECTED_LIST="$(sw_select_panes "$PLAN_JSON" "$TARGET" "${PANE_ARGS[@]}")" || exit 1
  SELECTED_JSON="$(printf '%s\n' "$SELECTED_LIST" | jq -R . | jq -sc 'map(select(length > 0))')"
fi
HAVE_PY=0
command -v python3 >/dev/null 2>&1 && HAVE_PY=1

# _sw_browser_endpoint PORT -> JSON {url, up, browser, cdp_clients}. "up"
# means /json/version answered with a DevTools-shaped payload (the same test
# start waits on); null when curl is missing. cdp_clients counts ESTABLISHED
# inbound connections on the DevTools port (null when unobservable).
_sw_browser_endpoint() {
  local port="$1" payload="" up="null" browser="" clients="null"
  if command -v curl >/dev/null 2>&1; then
    up="false"
    payload="$(curl -fsS --max-time 1 "http://127.0.0.1:${port}/json/version" 2>/dev/null)" || payload=""
    if [ -n "$payload" ] && printf '%s' "$payload" | jq -e '(.Browser | type == "string") and (.webSocketDebuggerUrl | type == "string")' >/dev/null 2>&1; then
      up="true"
      browser="$(printf '%s' "$payload" | jq -r '.Browser')"
    fi
  fi
  if [ "$HAVE_PY" -eq 1 ]; then
    clients="$(python3 "$HERE/service-ports.py" clients "$port" 2>/dev/null)"
    case "$clients" in ''|*[!0-9]*) clients="null" ;; esac
  fi
  jq -cn --arg url "http://127.0.0.1:$port" --argjson up "$up" --arg browser "$browser" --argjson clients "$clients" \
    '{url: $url, up: $up, browser: (if $browser == "" then null else $browser end), cdp_clients: $clients}'
}

# _sw_pane_run_record PANE_NAME FOUND_PANE RUNNING UNKNOWN -> JSON {idle, last_stop}
# from the pane's run record (see lib.sh sw_pane_record_path). The record
# describes the live pane only when its pane_id is the live pane's id; a
# record for an earlier incarnation contributes only its stop. When the pane
# could not be observed (UNKNOWN "true"), a recorded stop is not shown as the
# last stop, because nothing says the pane is gone.
_sw_pane_run_record() {
  local pane_name="$1" found_pane="$2" running="$3" unknown="$4" record watcher_alive="false" pid
  record="$(jq -cs 'if length == 1 and (.[0] | type) == "object" then .[0] else {} end' \
    "$(sw_pane_record_path "$PROJECT_ID" "$pane_name")" 2>/dev/null)" || record='{}'
  pid="$(printf '%s' "$record" | jq -r '.watcher_pid // empty')"
  case "$pid" in
    ''|*[!0-9]*) ;;
    *) if [ -n "$found_pane" ] && kill -0 "$pid" 2>/dev/null &&
          [ "$(sw_get_pane_option "$found_pane" "@session_workspace_idle_watcher")" = "$pid" ]; then
         watcher_alive="true"
       fi ;;
  esac
  printf '%s' "$record" | jq -c --arg found "$found_pane" --argjson running "$running" --argjson alive "$watcher_alive" --argjson unknown "$unknown" '
    (($found != "") and (.pane_id // "") == $found) as $current
    | {
        idle: (if $running and $current and (.idle_stop_minutes != null) then {
                 minutes: .idle_stop_minutes,
                 activity: (if .kind == "browser" then null else (.idle_activity // ["connections"]) end),
                 watcher: (if $alive then "watching" else "not running" end),
                 clients: .clients,
                 recently_closed: (.recently_closed // null),
                 observing: (.observing // null),
                 idle_for_seconds: (if .last_active_epoch then ((now | floor) - .last_active_epoch) else null end),
                 stops_in_seconds: (if .last_active_epoch and .idle_window_seconds then
                                      ([((.idle_window_seconds | floor) - ((now | floor) - .last_active_epoch)), 0] | max) else null end),
                 observation: (.observation // null),
                 stop_error: (.stop_error // null)
               } else null end),
        last_stop: (if ($unknown | not) and (($current and $running) | not) and .stopped_at then {at: .stopped_at, reason: (.stop_reason // "")}
                    elif .last_stop then .last_stop
                    else null end)
      }'
}

ROWS="[]"
BROWSERS="[]"
# Session name -> "listing" (tmux did not answer) or "markers" (listed, but its
# markers could not be read). For the human report only.
UNKNOWN_SESSIONS="{}"
while IFS= read -r session_json; do
  s_id="$(printf '%s' "$session_json" | jq -r '.id')"
  s_name="$(printf '%s' "$session_json" | jq -r '.name')"
  s_win="$(printf '%s' "$session_json" | jq -r '.window_index // 0')"
  [ "$TARGET" != "all" ] && [ "$s_id" != "$TARGET" ] && continue

  session_exists=0
  session_managed=0
  session_unknown=""
  sw_session_observe "$s_name" "$PROJECT_ID"
  case "$SW_SESSION_STATE" in
    managed) session_exists=1; session_managed=1 ;;
    unmanaged) session_exists=1 ;;
    unverified) session_exists=1; session_unknown=markers ;;
    absent) ;;
    *) session_unknown=listing ;;
  esac
  if [ -n "$session_unknown" ]; then
    UNKNOWN_SESSIONS="$(printf '%s' "$UNKNOWN_SESSIONS" | jq -c --arg s "$s_name" --arg why "$session_unknown" '.[$s] = $why')"
  fi

  while IFS= read -r pane_json; do
    p_name="$(printf '%s' "$pane_json" | jq -r '.name')"
    if [ "$SELECTED_JSON" != "null" ] && ! printf '%s' "$SELECTED_JSON" | jq -e --arg n "$p_name" 'index($n) != null' >/dev/null; then
      continue
    fi
    p_role="$(printf '%s' "$pane_json" | jq -r '.role')"
    p_runtime="$(printf '%s' "$pane_json" | jq -r '.runtime.name')"
    p_agent="$(printf '%s' "$pane_json" | jq -c '.agent')"
    p_cwd="$(printf '%s' "$pane_json" | jq -r '.cwd // "(unresolved)"')"
    p_browser="$(printf '%s' "$pane_json" | jq -r '.browser // false')"
    p_port="$(printf '%s' "$pane_json" | jq -r '.port // empty')"

    found_pane="" cur_cmd="" started_by="" managed=0 dead=0 launched=0 found_win="" unknown=false
    marks=0
    pane_window="$s_win"
    [ -z "$session_unknown" ] || unknown=true
    worker_json="$(printf '%s' "$pane_json" | jq -c '.worker // null')"
    p_win="$s_win"
    if [ "$worker_json" != "null" ]; then
      pane_window=""
      # The owner's window is found by its orchestrator pane's marker, so a
      # renumbered window still counts; the configured index is the fallback.
      [ "$session_exists" -eq 1 ] && p_win="$(sw_owner_window_index "$s_name" "$(printf '%s' "$worker_json" | jq -r '.owner')" "$s_win")"
    fi
    # The orchestrator or lead of a project layout is found in any window, as start does.
    if [ "$p_role" = orchestrator ] || [ "$p_role" = lead ]; then
      if sw_advisory; then pane_window=""; fi
    fi
    if [ "$session_exists" -eq 1 ]; then
      # Scoped to THIS session's window, never server-wide: a stale same-named
      # marker left on a pane in some OTHER session (an old orphaned session,
      # a different project's leftover pane) must never be able to
      # false-report this slot as healthy.
      pane_project=""
      if pane_rows="$(sw_pane_rows "$s_name" "$pane_window" "$p_name")"; then
        # A live pane comes before a dead one with the same marker.
        IFS=$'\t' read -r found_pane found_win dead pane_project <<<"$(sort -s -t $'\t' -k3,3 <<<"$pane_rows")"
      else
        unknown=true
      fi
      if [ -n "$found_pane" ]; then
        if sw_pane_is_managed "$found_pane" "$PROJECT_ID" "$p_name"; then
          managed=1
        elif [ "$pane_project" = "$PROJECT_ID" ]; then
          unknown=true
        fi
        sw_pane_launched "$found_pane" || marks=$?
        case "$marks" in 0) launched=1 ;; 2) unknown=true ;; esac
        cur_cmd="$(sw_pane_current_command "$found_pane")"
        started_by="$(sw_pane_started_by "$found_pane")"
      fi
    fi

    health="missing"
    if [ "$unknown" = true ]; then
      health="unknown"
    elif [ -n "$found_pane" ]; then
      if [ "$dead" = 1 ]; then health="dead"
      elif [ "$managed" -eq 1 ]; then health="healthy"
      else health="unmanaged-occupant"
      fi
    fi

    running=false
    [ "$health" = "healthy" ] && [ "$launched" -eq 1 ] && running=true

    readiness="n/a"
    # Only inspect a launched, managed agent. Do not expose screen text,
    # interact with prompts, or conflate process health and input readiness.
    if [ "$p_runtime" != shell ] && [ "$running" = true ] && [ -z "$p_port" ] && [ "$p_browser" != true ]; then
      readiness=unknown
      if [ "$HAVE_PY" = 1 ]; then
        observed="$(python3 -B "$HERE/agent-pane.py" status --pane-id "$found_pane" 2>/dev/null)" || observed=""
        case "$observed" in ready|setup|trust|busy|draft) readiness="$observed" ;; esac
      fi
    fi
    if printf '%s' "$PLAN_JSON" | jq -e '.schema_version == 5 or .schema_version == 6' >/dev/null && [ -n "$p_port" ] && [ "$p_browser" != "true" ]; then
      readiness="$(python3 "$HERE/service-ports.py" probe "$p_port")"
    fi
    endpoint="null"
    if [ "$p_browser" = "true" ]; then
      endpoint="$(_sw_browser_endpoint "$p_port")"
      case "$(printf '%s' "$endpoint" | jq -r '.up')" in
        true) readiness="ready" ;;
        null) readiness="unknown-curl-missing" ;;
        *) readiness="not-ready" ;;
      esac
      mcp_binding="$(printf '%s' "$PLAN_JSON" | jq -r --arg p "$p_name" \
        '(.browsers // [.browser])[] | select(.pane_name == $p and .mcp_port != null) |
        [.mcp_port,.mcp_package] | @tsv')"
      if [ -n "$mcp_binding" ]; then
        IFS=$'\t' read -r mcp_port mcp_package <<<"$mcp_binding"
        mcp_up=false
        if [ "$running" = true ] && python3 -IB "$HERE/browser-mcp.py" ready \
            "$(printf '%s' "$PLAN_JSON" | jq -r '.project.root')" "$p_port" "$mcp_port" "$mcp_package" 2>/dev/null; then
          mcp_up=true
        elif [ "$readiness" = ready ]; then
          readiness="not-ready"
        fi
        endpoint="$(printf '%s' "$endpoint" | jq -c --argjson up "$mcp_up" --argjson port "$mcp_port" \
          '. + {mcp_port:$port, mcp_ready:$up}')"
      fi
      BROWSERS="$(printf '%s' "$BROWSERS" | jq -c --arg pane "$p_name" --arg sid "$s_id" --argjson e "$endpoint" --argjson running "$running" --argjson unknown "$unknown" \
        '. + [$e + {pane: $pane, session: $sid, running: $running, unknown: $unknown}]')"
    fi
    run_record="$(_sw_pane_run_record "$p_name" "$found_pane" "$running" "$unknown")"
    if [ "$worker_json" != "null" ]; then
      worker_visible="$(printf '%s' "$worker_json" | jq -r '.visible')"
      [ "$running" = "true" ] && { [ "$found_win" = "$p_win" ] && worker_visible=true || worker_visible=false; }
      worker_json="$(printf '%s' "$worker_json" | jq -c --arg name "$p_name" --argjson visible "$worker_visible" --argjson running "$running" \
        '{name: $name, role, checkout, owner, visible: $visible, running: $running}')"
    fi

    row="$(jq -n \
      --arg session "$s_id" --arg session_name "$s_name" \
      --arg pane "$p_name" --arg role "$p_role" --arg runtime "$p_runtime" \
      --argjson agent "$p_agent" --arg cwd "$p_cwd" --arg pane_id "${found_pane:-}" \
      --arg process "${cur_cmd:-}" --arg health "$health" --arg readiness "$readiness" --arg port "$p_port" \
      --argjson session_exists "$session_exists" --argjson session_managed "$session_managed" \
      --argjson running "$running" --argjson endpoint "$endpoint" --argjson run_record "$run_record" \
      --argjson idle_stop_minutes "$(printf '%s' "$pane_json" | jq -c '.idle_stop_minutes // null')" \
      --argjson idle_activity "$(printf '%s' "$pane_json" | jq -c '.idle_activity // null')" \
      --arg launch "$(printf '%s' "$pane_json" | jq -r '.launch // "always"')" \
      --arg started_by "${started_by:-}" --argjson worker "$worker_json" \
      '{session:$session, session_name:$session_name, session_exists:($session_exists == 1), session_managed:($session_managed == 1), pane:$pane, role:$role, runtime:$runtime, model:($agent.model // "inherit"), effort:($agent.effort // "inherit"), cwd:$cwd, pane_id:$pane_id, process:$process, health:$health, running:$running, readiness:$readiness, port:(if $port == "" then null else ($port|tonumber) end), idle_stop_minutes:$idle_stop_minutes, idle_activity:$idle_activity, launch:$launch, started_by:(if $running and $started_by != "" then $started_by else null end), idle:$run_record.idle, last_stop:$run_record.last_stop}
       + (if $endpoint == null then {} else {endpoint:$endpoint} end)
       + (if $worker == null then {} else {worker:$worker} end)')"
    ROWS="$(printf '%s' "$ROWS" | jq -c --argjson r "$row" '. + [$r]')"
  done < <(printf '%s' "$session_json" | jq -c '.panes[]')
done < <(printf '%s' "$PLAN_JSON" | jq -c '.sessions[]')

if [ "$JSON_MODE" -eq 1 ]; then
  printf '%s\n' "$ROWS" | jq '.'
  exit 0
fi

echo "session-workspace status — $CONFIG_PATH (project: $PROJECT_ID)"
# One health line per browser, ahead of the per-session detail.
printf '%s\n' "$BROWSERS" | jq -r '
  .[] | "browser: \(.pane) \(.url) — " +
    (if .up == true then "up (\(.browser))"
     elif .up == null then "unknown (curl is not installed)"
     elif .unknown then "down (pane state unknown)"
     elif .running then "down (pane running, but /json/version does not answer yet)"
     else "down (pane not running; start it with: workspace start \(.session) --pane \(.pane))" end) +
    (if .cdp_clients == null then "" else "  cdp_clients=\(.cdp_clients)" end) +
    (if .mcp_port then "  shared MCP port=\(.mcp_port) ready=\(.mcp_ready)" else "" end)
'
printf '%s\n' "$ROWS" | jq -r --argjson unknown "$UNKNOWN_SESSIONS" '
  def dur: if . == null then "?" else (. / 60 | floor | tostring) + "m" + (. % 60 | tostring) + "s" end;
  group_by(.session_name)[] |
  "== session: \(.[0].session_name) == (exists=\(if $unknown[.[0].session_name] == "listing" then "unknown" else .[0].session_exists end) managed=\(if $unknown[.[0].session_name] != null then "unknown" else .[0].session_managed end))",
  (.[] | "  pane: \(.pane)  role=\(.role) runtime=\(.runtime) model=\(.model) effort=\(.effort)\n    cwd=\(.cwd)\n    pane_id=\(.pane_id // "(none)")  process=\(.process // "(n/a)")  health=\(.health)  running=\(if .health == "unknown" then "unknown" elif .running then "yes" else "no" end)  readiness=\(.readiness)",
    (if .started_by != null then "    started by: \(.started_by)" else empty end),
    (if .worker != null then "    worker: checkout \(.worker.checkout), role \(.worker.role), owner \(.worker.owner), \(if .worker.visible then "shown" else "hidden" end)" else empty end),
    (if .launch == "on_demand" then
       "    launch: on demand" + (if .running or .health == "unknown" then "" else " — not running; start it with: workspace start \(.session) --pane \(.pane)" end)
     else empty end),
    (if .idle != null then
       "    idle stop: \(.idle.minutes) min — watcher \(.idle.watcher), observing \(.idle.observing // "nothing yet"), "
       + (if (.idle.activity // ["connections"]) | any(. == "connections") then
            "clients=\(.idle.clients // "?")" + (if (.idle.recently_closed // 0) > 0 then " (+\(.idle.recently_closed) closed in the last 60s)" else "" end) + ", "
          else "" end)
       + "idle for \(.idle.idle_for_seconds | dur), stops in \(.idle.stops_in_seconds | dur)"
       + (if .idle.observation then " (" + .idle.observation + ")" else "" end)
       + (if .idle.stop_error then " (last stop attempt failed: " + .idle.stop_error + ")" else "" end)
     elif .idle_stop_minutes != null then
       "    idle stop: \(.idle_stop_minutes) min" + (if .idle_activity != null then " on \(.idle_activity | join("+"))" else "" end) + (if .health == "unknown" then " (pane state unknown)" else " (armed when the pane starts)" end)
     else empty end),
    (if .last_stop != null then "    last stop: \(.last_stop.at) — \(.last_stop.reason)" else empty end))
'
exit 0
