#!/usr/bin/env bash
# workspace-stop.sh — session-workspace 'stop' verb (Phase D).
#
# Safety-critical: kills ONLY tmux sessions carrying THIS project's managed
# session marker (@session_workspace_project == project.id). A session with
# the same configured name that is not marked as ours is left completely
# alone — `tmux has-session -t NAME` prefix-matching is never used; every
# existence/kill check targets `=NAME` exactly, gated by the marker check.
#
# behavior.stop_scope defaults to "selected" (only the TARGET session(s));
# --all widens to every managed session for this project. Either way,
# --confirmed is required or the command refuses outright.
#
# A compact --worker stop is immediate, including busy workers. The
# session-wide confirmation rules above never apply to that form.
#
# A stop reports only what tmux confirmed (every schema). A pane or session this
# run saw is removed when a later listing answers without it, or no server is
# running any more. After a failed kill only a server-wide listing counts, because
# the pane may have moved. Sessions are followed by tmux id. It is absent when
# a listing answers without it, or no server is running. Anything else prints
# `[unknown]` with the reason, keeps the records, and exits 1. A kill is never
# retried. A compact project's `stop development` and `stop all` also end a live
# session still named <project>-development (sw_legacy_session, instances.sh).
#
# `--pane NAME` (repeatable) stops only the named service panes, or
# executor/reviewer panes marked launch "on_demand", of ONE session (a NAME is
# the full pane name or the part after "<project.id>-"). A versioned worker
# stays running for an assigned task, a pending review, unread session-chat
# messages or a running turn. Unless the user overrides this check with
# --force, a live worker also needs confirmed idle input. Drafts, setup or
# trust prompts, copy mode, a zoomed sibling or fewer than 26 columns can
# prevent confirmation. A pane that disappears during the check can also
# yield [busy]. Check workspace status --json before any retry.
# Each selected pane with this project's markers that passes the checks is
# asked to stop (C-c). After the grace period, the pane is killed. The
# rest of the session keeps running; killing a session's last pane ends the
# session, as tmux always does. A stopped browser pane releases its DevTools
# port claim. The stop is recorded (when, why) in the pane's run record that
# `workspace status` reads; SESSION_WORKSPACE_STOP_REASON overrides the
# recorded reason (the idle watcher sets it). `--expect-pane-id ID` is the
# idle watcher's guard: a pane that was restarted since it was judged idle
# (a different tmux pane id) is left running.
#
# Peer orchestrators (schema v6 with `peers`, 0.17.0): the whole verb runs under
# one hold of the project lock, after the instances.sh preamble (stale records
# removed, caller resolved).
#   `stop --worker NAME --confirmed [--force]` stops one worker, named by its
#   full pane name or the part after "<project.id>-", through the --pane path
#   of its owner's session. A worker pane may sit in a window of its own
#   (hidden), so its lookup covers the whole session. After the pane is gone its
#   record is removed and the orchestrator's window gets its standard layout.
#   Only the owner or the user stops a worker; another orchestrator gets
#   `[held] ... owner X` and exit 3, and --force is the user's alone.
#   `stop <orchestrator session> --confirmed` (the user only) ends that
#   session and removes the copy's record and the records of the workers it
#   owned; behavior.stop_scope is `selected`, so the other orchestrators and
#   their workers keep running. An orchestrator may not stop any orchestrator
#   session, `all`, or use --all.
#
# Project layouts: `stop development-N` and `stop lead` refuse, before anything
# changes, while a live pane of another agent sits in that tmux session
# (sw_session_alone_check, instances.sh). `stop all` ends everything.
#
# Usage: workspace-stop.sh [TARGET|all] [--config PATH] [--no-save] --confirmed [--all]
#        workspace-stop.sh SESSION --pane NAME [--pane NAME...] [--config PATH] --confirmed [--force]
#        workspace-stop.sh --worker NAME [--config PATH] [--confirmed] [--force]
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
source "$HERE/lib.sh"
source "$HERE/config.sh"
source "$HERE/validate-config.sh"
source "$HERE/tmux-lib.sh"
source "$HERE/instances.sh"

usage() {
  echo "Usage: workspace-stop.sh [TARGET|all] [--config PATH] [--no-save] --confirmed [--all]" >&2
  echo "       workspace-stop.sh SESSION --pane NAME [--pane NAME...] [--config PATH] --confirmed [--force]" >&2
  echo "       workspace-stop.sh --worker NAME [--config PATH] [--confirmed] [--force]" >&2
}

TARGET="all"
TARGET_GIVEN=0
CONFIG_OVERRIDE=""
NO_SAVE=0
CONFIRMED_FLAG=0
WIDEN_ALL=0
FORCE_BUSY=0
EXPECT_PANE_ID=""
THEN_START=0
declare -a START_ARGS=()
WORKER_ARG=""
GRACE_SECONDS="${SESSION_WORKSPACE_STOP_GRACE_SECONDS:-5}"
declare -a PANE_ARGS=()

while [ $# -gt 0 ]; do
  case "$1" in
    --config) sw_require_value "$@"; CONFIG_OVERRIDE="$2"; shift 2 ;;
    --pane)
      if [ $# -lt 2 ] || [ -z "$2" ] || [ "${2#-}" != "$2" ]; then
        echo "ERROR: --pane requires a pane name" >&2; usage; exit 1
      fi
      PANE_ARGS+=("$2"); shift 2 ;;
    --worker)
      if [ $# -lt 2 ] || [ -z "$2" ] || [ "${2#-}" != "$2" ]; then
        echo "ERROR: --worker requires a worker name" >&2; usage; exit 1
      fi
      WORKER_ARG="$2"; shift 2 ;;
    --expect-pane-id)
      case "${2:-}" in
        %[0-9]*) EXPECT_PANE_ID="$2"; shift 2 ;;
        *) echo "ERROR: --expect-pane-id requires a tmux pane id such as %12" >&2; exit 1 ;;
      esac ;;
    # Internal, and always last: workspace-restart became this process and holds
    # the project lock. After the stop it becomes workspace-start with the rest.
    --then-start) shift; THEN_START=1; START_ARGS=("$@"); break ;;
    --no-save) NO_SAVE=1; shift ;;
    --confirmed) CONFIRMED_FLAG=1; shift ;;
    --all) WIDEN_ALL=1; shift ;;
    --force) FORCE_BUSY=1; shift ;;
    -h|--help) usage; exit 0 ;;
    all) TARGET="all"; TARGET_GIVEN=1; shift ;;
    -*) echo "ERROR: unknown option: $1" >&2; usage; exit 1 ;;
    *) TARGET="$1"; TARGET_GIVEN=1; shift ;;
  esac
done

ensure_jq
ensure_tmux
sw_tmux_bind

if [ "$CONFIRMED_FLAG" -ne 1 ] && [ -z "$WORKER_ARG" ]; then
  echo "ERROR: workspace-stop refuses to run without --confirmed (this kills live tmux sessions)." >&2
  exit 1
fi

if [ -n "$WORKER_ARG" ]; then
  if [ "$TARGET_GIVEN" -eq 1 ] || [ "${#PANE_ARGS[@]}" -gt 0 ] || [ "$WIDEN_ALL" -eq 1 ] || [ "$NO_SAVE" -eq 1 ] || [ -n "$EXPECT_PANE_ID" ]; then
    echo "ERROR: --worker cannot be combined with a session, --pane, --all, --no-save, or --expect-pane-id" >&2
    exit 1
  fi
elif [ "${#PANE_ARGS[@]}" -gt 0 ]; then
  if [ "$TARGET_GIVEN" -eq 0 ] || [ "$TARGET" = "all" ]; then
    echo "ERROR: --pane needs one explicit session: workspace stop SESSION --pane NAME --confirmed" >&2
    exit 1
  fi
  if [ "$WIDEN_ALL" -eq 1 ] || [ "$NO_SAVE" -eq 1 ]; then
    echo "ERROR: --pane cannot be combined with --all or --no-save" >&2
    exit 1
  fi
  if [ -n "$EXPECT_PANE_ID" ] && [ "${#PANE_ARGS[@]}" -ne 1 ]; then
    echo "ERROR: --expect-pane-id guards exactly one --pane" >&2
    exit 1
  fi
elif [ -n "$EXPECT_PANE_ID" ]; then
  echo "ERROR: --expect-pane-id requires --pane" >&2
  exit 1
elif [ "$FORCE_BUSY" -eq 1 ]; then
  echo "ERROR: --force applies only to --pane (it stops a busy on-demand worker)" >&2
  exit 1
fi

CONFIG_PATH="$(resolve_project_config_path "$CONFIG_OVERRIDE")" || exit 1
CONFIG_JSON="$(load_workspace_config_raw "$CONFIG_PATH")" || exit 1
if ! validate_workspace_config "$CONFIG_JSON" "$CONFIG_PATH"; then
  echo "ERROR: config failed validation: $CONFIG_PATH" >&2
  print_validation_errors
  exit 1
fi
PROJECT_ID="$(printf '%s' "$CONFIG_JSON" | jq -r '.project.id')"

# A shared backend closes its own child process group. Wait for that
# teardown before releasing the claim or allowing a restart.
release_browser() {
  local port="$1" binding root mcp package owner_file owner
  # A --no-services start never claimed this port. Do not wait on or
  # release another browser, even if it is currently using the same port.
  owner_file="${XDG_STATE_HOME:-$HOME/.local/state}/session-workspace/browser-ports/$port"
  [ -f "$owner_file" ] || return 0
  owner="$(sed -n '1p' "$owner_file")" || return 1
  [ "$owner" = "$PROJECT_ID" ] || return 0
  binding="$(printf '%s' "$CONFIG_JSON" | jq -r --argjson port "$port" \
    '(.browsers // [.browser])[] | select(.port == $port and .mcp_port != null) |
     [.mcp_port,.mcp_package] | @tsv')" || return 1
  if [ -n "$binding" ]; then
    IFS=$'\t' read -r mcp package <<<"$binding"
    root="$(canonicalize_dir "$(config_base_dir "$CONFIG_PATH")/$(printf '%s' "$CONFIG_JSON" | jq -r '.project.root // "."')")" || return 1
    python3 -IB "$HERE/browser-mcp.py" stopped "$root" "$port" "$mcp" "$package" || return 1
  fi
  sw_browser_release_port "$PROJECT_ID" "$port"
}
TARGET="$(sw_canonical_target "$TARGET")"

STOP_SCOPE="$(printf '%s' "$CONFIG_JSON" | jq -r '.behavior.stop_scope // "selected"')"
[ "$WIDEN_ALL" -eq 1 ] && STOP_SCOPE="all"

SAVE_BEFORE_STOP="$(printf '%s' "$CONFIG_JSON" | jq -r '.behavior.save_before_stop // false')"
[ "$NO_SAVE" -eq 1 ] && SAVE_BEFORE_STOP="false"

# A peers config takes the lock first, because who may stop what depends on the
# records, and they change only under the lock.
PEERS=0
LOCK_HELD=0
sw_inst_peers "$CONFIG_JSON" && PEERS=1
# One state home for the lock and the registry (instances.sh).
[ "$PEERS" -eq 1 ] && sw_inst_normalize_state_home
if [ -n "$WORKER_ARG" ] && [ "$PEERS" -eq 0 ]; then
  echo "ERROR: --worker needs a schema-6 config with peers or a project layout" >&2
  exit 1
fi
# Reject an unconfirmed versioned request before registry maintenance.
# Check again after reloading under lock, in case the project file changed.
if [ "$CONFIRMED_FLAG" -ne 1 ] && ! sw_advisory; then
  echo "ERROR: workspace-stop refuses to run without --confirmed in a versioned workspace." >&2
  exit 1
fi
if [ "$THEN_START" -eq 1 ] && { ! sw_advisory || [ -n "$WORKER_ARG" ] || [ "${#PANE_ARGS[@]}" -gt 0 ] || ! sw_lock_adopt "$PROJECT_ID"; }; then
  echo "ERROR: --then-start is only for workspace restart, which holds the project lock. Nothing was stopped or started." >&2
  exit 1
fi
if [ "$PEERS" -eq 1 ]; then
  [ "$THEN_START" -eq 1 ] || sw_lock_acquire "$PROJECT_ID" || exit 1
  LOCK_HELD=1
  if sw_advisory && [ "$TARGET" != all ] && [ "$STOP_SCOPE" != all ] && [ -z "$WORKER_ARG" ] && [ "${#PANE_ARGS[@]}" -eq 0 ]; then
    sw_session_alone_check "$TARGET" || exit 1
  fi
  sw_inst_begin
  STOP_SCOPE="$(printf '%s' "$CONFIG_JSON" | jq -r '.behavior.stop_scope // "selected"')"
  [ "$WIDEN_ALL" -eq 1 ] && STOP_SCOPE="all"
  if [ -n "$WORKER_ARG" ]; then
    # Scope this exception to a resolved --worker. Session stop, --all,
    # and the generic --pane form still require their own confirmation.
    if sw_advisory; then
      FORCE_BUSY=1
    elif [ "$CONFIRMED_FLAG" -ne 1 ]; then
      echo "ERROR: workspace-stop refuses to run without --confirmed in a versioned workspace." >&2
      exit 1
    fi
    sw_caller_check_worker_verb "stop a worker" "$FORCE_BUSY" ""
    WORKER_ROW="$(sw_worker_resolve "$CONFIG_JSON" "$WORKER_ARG")"
    if [ -z "$WORKER_ROW" ]; then
      echo "ERROR: no worker \"$WORKER_ARG\" (workers: $(printf '%s' "$CONFIG_JSON" | jq -r '[(.sessions // [])[] | (.panes // [])[] | select(.worker != null) | .name] | if length == 0 then "none" else join(", ") end'))" >&2
      exit 1
    fi
    TARGET="$(printf '%s' "$WORKER_ROW" | jq -r '.session_id')"
    TARGET_GIVEN=1
    PANE_ARGS=("$(printf '%s' "$WORKER_ROW" | jq -r '.name')")
  elif [ "${#PANE_ARGS[@]}" -gt 0 ]; then
    sw_caller_check_worker_verb "stop panes" "$FORCE_BUSY" ""
  else
    sw_caller_check_session_verb stop "$TARGET_GIVEN" "$TARGET" "$WIDEN_ALL" "$FORCE_BUSY" ""
  fi
fi

if [ "$TARGET" != "all" ]; then
  if ! printf '%s' "$CONFIG_JSON" | jq -e --arg t "$TARGET" '[(.sessions // [])[].id] | index($t) != null' >/dev/null; then
    echo "ERROR: unknown session target \"$TARGET\"" >&2
    exit 1
  fi
fi

# _sw_wait_pane_idle PANE_ID — after C-c, wait up to GRACE_SECONDS for the
# pane's foreground command to exit (the pane closes, dies, or drops back to a
# shell), so a dev server or Chrome can flush before its pane is killed.
_sw_wait_pane_idle() {
  local pane_id="$1" deadline_ticks=0 ticks=0 cmd
  case "$GRACE_SECONDS" in
    ''|*[!0-9]*) ;;
    *) deadline_ticks=$((GRACE_SECONDS * 5)) ;;
  esac
  while [ "$ticks" -lt "$deadline_ticks" ]; do
    tmux display-message -p -t "$pane_id" '#{pane_id}' >/dev/null 2>&1 || return 0
    sw_pane_dead "$pane_id" && return 0
    cmd="$(sw_pane_current_command "$pane_id")"
    case "$cmd" in bash|sh|zsh|fish|ksh|dash|"") return 0 ;; esac
    sleep 0.2
    ticks=$((ticks + 1))
  done
  return 0
}

# _sw_worker_busy PANE_ID PANE_NAME — print why an on-demand worker is busy
# and return 1, or return 0. Reads the plan's scheduler task store and every
# inbox queue a session-chat send to this pane can land in: the plan's
# messages store and both providers' default messages directories.
_sw_worker_busy() {
  local pane_id="$1" pane_name="$2"
  # The same store arguments start's leftover check reads (instances.sh).
  sw_worker_store_args "$PLAN_JSON" "$pane_name"
  python3 "$HERE/agent-pane.py" busy --pane-id "$pane_id" --pane "$pane_name" "${SW_STORE_ARGS[@]}"
}

if [ "${#PANE_ARGS[@]}" -gt 0 ]; then
  PLAN_JSON="$(bash "$HERE/workspace-plan.sh" --config "$CONFIG_PATH" --json)" || exit 1
  SELECTED_LIST="$(sw_select_panes "$PLAN_JSON" "$TARGET" "${PANE_ARGS[@]}")" || exit 1
  SESSION_NAME="$(printf '%s' "$PLAN_JSON" | jq -r --arg t "$TARGET" '.sessions[] | select(.id == $t) | .name')"
  WINDOW_INDEX="$(printf '%s' "$PLAN_JSON" | jq -r --arg t "$TARGET" '.sessions[] | select(.id == $t) | .window_index // 0')"
  STOP_REASON="${SESSION_WORKSPACE_STOP_REASON:-workspace stop --pane}"
  if [ -n "$WORKER_ARG" ]; then
    STOP_REASON="${SESSION_WORKSPACE_STOP_REASON:-workspace stop --worker}"
  fi

  if [ "$PEERS" -eq 1 ]; then
    # Versioned peer configurations check ownership before stopping.
    while IFS= read -r pane_name; do
      [ -n "$pane_name" ] || continue
      held_row="$(printf '%s' "$PLAN_JSON" | jq -r --arg n "$pane_name" '[.sessions[].panes[] | select(.name == $n and .worker != null) | .worker.owner][0] // empty')"
      [ -n "$held_row" ] && sw_caller_require_owner "$SESSION_NAME" "$pane_name" "$held_row"
    done <<<"$SELECTED_LIST"
  fi
  [ "$LOCK_HELD" -eq 1 ] || sw_lock_acquire "$PROJECT_ID" || exit 1
  echo "session-workspace stop — $CONFIG_PATH (project: $PROJECT_ID, session: $TARGET, panes: $(printf '%s' "$SELECTED_LIST" | tr '\n' ' '))"

  STOPPED=0
  NOT_RUNNING=0
  SKIPPED=0
  BUSY=0
  UNKNOWN=0
  sw_session_observe "$SESSION_NAME" "$PROJECT_ID"
  SESSION_STATE="$SW_SESSION_STATE"
  if [ "$SESSION_STATE" = absent ]; then
    while IFS= read -r pane_name; do
      [ -n "$pane_name" ] || continue
      echo "  [absent] $SESSION_NAME / $pane_name — session is not running"
      NOT_RUNNING=$((NOT_RUNNING + 1))
    done <<<"$SELECTED_LIST"
  elif [ "$SESSION_STATE" = unmanaged ]; then
    echo "  [skip]   $SESSION_NAME — exists but is NOT managed by this project; left untouched"
    SKIPPED=1
  elif [ "$SESSION_STATE" != managed ]; then
    while IFS= read -r pane_name; do
      [ -n "$pane_name" ] || continue
      echo "  [unknown] $SESSION_NAME / $pane_name — tmux did not answer the session lookup; nothing was stopped"
      UNKNOWN=$((UNKNOWN + 1))
    done <<<"$SELECTED_LIST"
  else
    while IFS= read -r pane_name; do
      [ -n "$pane_name" ] || continue
      found=""
      # A worker of a peers config may sit in a window of its own (hidden): its
      # lookup covers the whole session. Every other pane keeps the window scope.
      pane_window="$WINDOW_INDEX"
      is_worker_pane=0
      if [ "$PEERS" -eq 1 ] && [ -n "$(printf '%s' "$PLAN_JSON" | jq -r --arg n "$pane_name" '[.sessions[].panes[] | select(.name == $n and .worker != null) | .name][0] // empty')" ]; then
        pane_window=""
        is_worker_pane=1
      fi
      if ! pane_rows="$(sw_pane_rows "$SESSION_NAME" "$pane_window" "$pane_name")"; then
        echo "  [unknown] $SESSION_NAME / $pane_name — tmux did not answer list-panes; nothing was stopped"
        UNKNOWN=$((UNKNOWN + 1))
        continue
      fi
      unverified=0
      while IFS=$'\t' read -r pid _ _ pproject; do
        [ -n "$pid" ] || continue
        if sw_pane_is_managed "$pid" "$PROJECT_ID" "$pane_name"; then
          found="$pid"
          break
        fi
        [ "$pproject" = "$PROJECT_ID" ] && unverified=1
      done <<<"$pane_rows"
      if [ -z "$found" ] && [ "$unverified" -eq 1 ]; then
        echo "  [unknown] $SESSION_NAME / $pane_name — tmux did not answer the pane marker lookup; nothing was stopped"
        UNKNOWN=$((UNKNOWN + 1))
        continue
      fi
      if [ -z "$found" ]; then
        echo "  [absent] $SESSION_NAME / $pane_name — not running"
        NOT_RUNNING=$((NOT_RUNNING + 1))
        continue
      fi
      if [ -n "$EXPECT_PANE_ID" ] && [ "$found" != "$EXPECT_PANE_ID" ]; then
        echo "  [skip]   $SESSION_NAME / $pane_name — now pane $found, not $EXPECT_PANE_ID (restarted since it was judged idle); left running"
        SKIPPED=$((SKIPPED + 1))
        continue
      fi
      # An on-demand worker (an agent pane) is closed only when it is idle.
      if [ "$FORCE_BUSY" -eq 0 ] &&
         [ "$(printf '%s' "$PLAN_JSON" | jq -r --arg n "$pane_name" '[.sessions[].panes[] | select(.name == $n) | .runtime.name][0] // "shell"')" != "shell" ]; then
        if ! command -v python3 >/dev/null 2>&1; then
          echo "  [busy]   $SESSION_NAME / $pane_name — python3 is needed to check that the worker is idle; left running (--force stops it anyway)"
          BUSY=$((BUSY + 1))
          continue
        fi
        if ! busy_out="$(_sw_worker_busy "$found" "$pane_name")"; then
          echo "  [busy]   $SESSION_NAME / $pane_name — left running: $(printf '%s' "$busy_out" | paste -sd ';' - | sed 's/;/; /g') (--force stops it anyway)"
          BUSY=$((BUSY + 1))
          continue
        fi
      fi
      # Record before C-c, not just before the kill: a pane whose command is
      # the service itself closes the moment C-c ends it, and anything that
      # sees the pane gone (status, its idle watcher) must already find this
      # stop recorded. The pane id is the record's identity.
      sw_pane_record_stop "$PROJECT_ID" "$pane_name" "$found" "$STOP_REASON" ||
        echo "WARNING: could not record the stop of $pane_name" >&2
      case "$(sw_pane_current_command "$found")" in
        bash|sh|zsh|fish|ksh|dash|"") ;;
        *) tmux send-keys -t "$found" C-c 2>/dev/null || true
           _sw_wait_pane_idle "$found" ;;
      esac
      # C-c can close a pane before kill-pane (and with the last pane, the
      # server), so a failed kill alone does not mean that the pane is there.
      kill_status=0
      tmux kill-pane -t "$found" 2>/dev/null || kill_status=$?
      gone=0
      sw_gone_after_kill pane "$found" "$kill_status" "$SESSION_NAME" || gone=$?
      if [ "$gone" -ne 0 ]; then
        # A refused kill of a worker that is still there ends the run at once.
        if [ "$gone" -eq 1 ] && [ "$kill_status" -ne 0 ] && [ "$is_worker_pane" -eq 1 ]; then
          echo "ERROR: $SESSION_NAME / $pane_name is still running. Kept its worker record." >&2
          exit 1
        fi
        if [ "$gone" -eq 1 ]; then
          why="the pane is still listed after kill-pane"
        elif [ "$kill_status" -eq 0 ]; then
          why="kill-pane was sent, but tmux did not answer list-panes"
        else
          why="kill-pane failed and tmux did not confirm the pane is gone"
        fi
        [ "$is_worker_pane" -eq 1 ] && why="$why; kept its worker record"
        echo "  [unknown] $SESSION_NAME / $pane_name — $why"
        UNKNOWN=$((UNKNOWN + 1))
        continue
      fi
      echo "  [stopped] $SESSION_NAME / $pane_name — $STOP_REASON"
      STOPPED=$((STOPPED + 1))
      if [ "$is_worker_pane" -eq 1 ]; then
        # One field per line: Bash 3.2 cannot split on a control-A IFS, and a
        # label may be empty.
        { IFS= read -r dw_checkout; IFS= read -r dw_role; IFS= read -r dw_label; } < <(
          printf '%s' "$PLAN_JSON" | jq -r --arg n "$pane_name" \
            '[.sessions[].panes[] | select(.name == $n and .worker != null) | .worker][0] | .checkout, .role, (.["label"] // "")')
        sw_inst_commit "$(sw_inst_drop_worker "$dw_checkout" "$dw_role" "$dw_label")" 0 || echo "WARNING: could not remove the record of $pane_name" >&2
      fi
      while IFS= read -r browser_port; do
        [ -n "$browser_port" ] || continue
        release_browser "$browser_port" || UNKNOWN=$((UNKNOWN + 1))
      done < <(printf '%s' "$PLAN_JSON" | jq -r --arg sid "$TARGET" --arg pane "$pane_name" \
        '(.browsers // (if .browser != null then [.browser] else [] end))[] | select(.session_id == $sid and .pane_name == $pane) | .port')
    done <<<"$SELECTED_LIST"
  fi

  # Re-apply a standard layout so the panes left share the window again.
  if [ "$STOPPED" -gt 0 ] && tmux has-session -t "=$SESSION_NAME" 2>/dev/null &&
     [ "$(printf '%s' "$PLAN_JSON" | jq -r --arg t "$TARGET" '.sessions[] | select(.id == $t) | .layout.kind // "standard"')" != "split_tree" ]; then
    STOP_OWNER="$(printf '%s' "$PLAN_JSON" | jq -r --arg t "$TARGET" '[.sessions[] | select(.id == $t) | .panes[] | select(.worker != null) | .worker.owner][0] // empty')"
    [ -n "$STOP_OWNER" ] && WINDOW_INDEX="$(sw_owner_window_index "$SESSION_NAME" "$STOP_OWNER" "$WINDOW_INDEX")"
    tmux select-layout -t "=$SESSION_NAME:$WINDOW_INDEX" \
      "$(printf '%s' "$PLAN_JSON" | jq -r --arg t "$TARGET" '.sessions[] | select(.id == $t) | .layout.name // "tiled"')" 2>/dev/null || true
  fi
  # An uncertain stop keeps every record, so no cleanup runs after one.
  if [ "$PEERS" -eq 1 ] && [ "$UNKNOWN" -eq 0 ]; then sw_inst_cleanup; fi
  echo
  summary="stopped: $STOPPED  not running: $NOT_RUNNING  skipped: $SKIPPED  busy: $BUSY"
  [ "$UNKNOWN" -eq 0 ] || summary="$summary  unknown: $UNKNOWN"
  echo "$summary"
  sw_lock_release
  [ "$BUSY" -eq 0 ] && [ "$UNKNOWN" -eq 0 ] || exit 1
  exit 0
fi

[ "$LOCK_HELD" -eq 1 ] || sw_lock_acquire "$PROJECT_ID" || exit 1

echo "session-workspace stop — $CONFIG_PATH (project: $PROJECT_ID, scope: $STOP_SCOPE)"

# Build the list of (session_id, session_name) pairs to consider: the
# "selected" scope is exactly the configured sessions matching TARGET;
# "all" widens to every session on the server carrying our project marker
# (which may include sessions the current config no longer even lists).
declare -a CANDIDATE_IDS=()
declare -a CANDIDATE_NAMES=()

while IFS= read -r s; do
  sid="$(printf '%s' "$s" | jq -r '.id')"
  sname="$(printf '%s' "$s" | jq -r '.name')"
  [ "$TARGET" != "all" ] && [ "$sid" != "$TARGET" ] && continue
  CANDIDATE_IDS+=("$sid")
  CANDIDATE_NAMES+=("$sname")
done < <(printf '%s' "$CONFIG_JSON" | jq -c '.sessions[]')

KILLED=0
SKIPPED_UNMANAGED=0
MISSING=0
UNKNOWN=0

# A compact project may still run its first session under the old name. It is
# never listed twice: before a rename it is the configured name itself.
if sw_advisory && { [ "$TARGET" = "all" ] || [ "$TARGET" = "development" ]; }; then
  legacy_status=0
  legacy_name="$(sw_legacy_session)" || legacy_status=$?
  [ "$legacy_status" -eq 0 ] || legacy_name="$PROJECT_ID-development"
  for existing in "${CANDIDATE_NAMES[@]:-}"; do
    [ "$existing" = "$legacy_name" ] && legacy_name=""
  done
  if [ -n "$legacy_name" ]; then
    if [ "$legacy_status" -eq 0 ]; then
      CANDIDATE_IDS+=("(legacy)")
      CANDIDATE_NAMES+=("$legacy_name")
    elif [ "$legacy_status" -eq 2 ]; then
      echo "  [unknown] $legacy_name — tmux did not answer; the old session was not checked"
      UNKNOWN=$((UNKNOWN + 1))
    fi
  fi
fi

if [ "$STOP_SCOPE" = "all" ]; then
  list_status=0
  sw_list_sessions || list_status=$?
  if [ "$list_status" -eq 2 ]; then
    echo "  [unknown] other sessions of this project — tmux did not answer list-sessions; they were not stopped"
    UNKNOWN=$((UNKNOWN + 1))
  fi
  while IFS=$'\t' read -r sname _; do
    [ -z "$sname" ] && continue
    # One that cannot be read is a candidate, which the loop below reports.
    if sw_session_marks "$sname" && [ "$SW_MARK_PROJECT" != "$PROJECT_ID" ]; then continue; fi
    already=0
    for existing in "${CANDIDATE_NAMES[@]:-}"; do
      [ "$existing" = "$sname" ] && already=1
    done
    [ "$already" -eq 1 ] && continue
    CANDIDATE_IDS+=("(unlisted)")
    CANDIDATE_NAMES+=("$sname")
  done <<<"$SW_LISTING"
fi

n="${#CANDIDATE_NAMES[@]}"
i=0
while [ "$i" -lt "$n" ]; do
  sid="${CANDIDATE_IDS[$i]}"
  sname="${CANDIDATE_NAMES[$i]}"
  i=$((i + 1))

  sw_session_observe "$sname" "$PROJECT_ID"
  state="$SW_SESSION_STATE"
  session_id="$SW_SESSION_ID"
  if [ "$state" = absent ]; then
    echo "  [absent] $sname — nothing to stop"
    MISSING=$((MISSING + 1))
    continue
  fi
  if [ "$state" = unknown ] || [ "$state" = unverified ] || [ -z "$session_id" ]; then
    echo "  [unknown] $sname — tmux did not answer the session lookup; nothing was stopped"
    UNKNOWN=$((UNKNOWN + 1))
    continue
  fi

  if [ "$state" != managed ]; then
    echo "  [skip]   $sname — exists but is NOT managed by this project; left untouched"
    echo "           (to bring it under management first: workspace-reconcile ${sid} --adopt --confirmed, then --apply --adopt --confirmed)"
    SKIPPED_UNMANAGED=$((SKIPPED_UNMANAGED + 1))
    continue
  fi

  # From here on the session is addressed by the id whose markers were read.
  window_target="=$session_id:0"
  if [ "$SAVE_BEFORE_STOP" = "true" ] && [ "$sid" != "(unlisted)" ] && [ "$sid" != "(legacy)" ]; then
    retain="$(printf '%s' "$CONFIG_JSON" | jq -r --arg id "$sid" '(.sessions[] | select(.id == $id) | .retain_layout) // false')"
    if [ "$retain" = "true" ]; then
      sw_save_layout "$PROJECT_ID" "$sid" "$window_target" 2>/dev/null || true
    fi
  fi
  if [ "$SAVE_BEFORE_STOP" = "true" ] && [ -x "$HOME/.tmux/plugins/tmux-resurrect/scripts/save.sh" ]; then
    # The save script calls tmux by name: give it the bound server through
    # $TMUX (the socket field is all a tmux client reads from it).
    env -u SESSION_WORKSPACE_TMUX_SOCKET TMUX="$SESSION_WORKSPACE_TMUX_SOCKET,0,0" \
      "$HOME/.tmux/plugins/tmux-resurrect/scripts/save.sh" >/dev/null 2>&1 || true
  fi

  # Graceful service shutdown: ask every managed, non-idle pane in this
  # session to stop (C-c), then allow the configured grace period before
  # the whole session is force-killed underneath them. A peers session also
  # holds hidden workers in windows of their own, so it asks every window.
  sess_scope=(-t "=$session_id")
  [ "$PEERS" -eq 1 ] && sess_scope=(-s -t "=$session_id")
  while IFS=$'\t' read -r pane_id pmark ppmark; do
    [ -z "$pane_id" ] && continue
    [ "$pmark" = "$PROJECT_ID" ] || continue
    [ -n "$ppmark" ] || continue
    case "$(sw_pane_current_command "$pane_id")" in
      bash|sh|zsh|fish|ksh|dash|"") ;;
      *) tmux send-keys -t "$pane_id" C-c 2>/dev/null || true ;;
    esac
  done < <(tmux list-panes "${sess_scope[@]}" -F "$(printf '#{pane_id}\t#{%s}\t#{%s}' "$MARKER_PROJECT" "$MARKER_PANE")" 2>/dev/null)

  if [ "$GRACE_SECONDS" -gt 0 ] 2>/dev/null; then
    sleep "$GRACE_SECONDS"
  fi

  kill_status=0
  tmux kill-session -t "$session_id" 2>/dev/null || kill_status=$?
  gone=0
  sw_gone_after_kill session "$session_id" "$kill_status" || gone=$?
  if [ "$gone" -ne 0 ]; then
    if [ "$gone" -eq 1 ]; then
      why="the session is still listed after kill-session"
    elif [ "$kill_status" -eq 0 ]; then
      why="kill-session was sent, but tmux did not answer list-sessions"
    else
      why="kill-session failed and tmux did not confirm the session is gone"
    fi
    echo "  [unknown] $sname — $why"
    UNKNOWN=$((UNKNOWN + 1))
    continue
  fi
  echo "  [killed] $sname"
  # A copy's record and the records of the workers its orchestrator owned go
  # with the session (the workers lived in it). Only this session's own records:
  # the other orchestrators and their workers keep running.
  # The old-named session's records follow the normal stale-record rule: its
  # id is now another session's.
  if [ "$PEERS" -eq 1 ] && [ "$sid" != "(unlisted)" ] && [ "$sid" != "(legacy)" ]; then
    sw_inst_commit "$(sw_inst_drop_session "$sid")" 0 || echo "WARNING: could not remove the records of $sname" >&2
  fi
  while IFS= read -r browser_port; do
    release_browser "$browser_port" || UNKNOWN=$((UNKNOWN + 1))
  done < <(port_sid="$sid"; [ "$sid" != "(legacy)" ] || port_sid=development
    printf '%s' "$CONFIG_JSON" | jq -r --arg sid "$port_sid" '[.browser?, .browsers[]?][] | select(. != null and .session_id == $sid) | .port')
  KILLED=$((KILLED + 1))
done

if [ "$PEERS" -eq 1 ] && [ "$UNKNOWN" -eq 0 ]; then sw_inst_cleanup; fi
echo
summary="killed: $KILLED  skipped (unmanaged): $SKIPPED_UNMANAGED  absent: $MISSING"
[ "$UNKNOWN" -eq 0 ] || summary="$summary  unknown: $UNKNOWN"
echo "$summary"

# A restart keeps the lock: this process becomes the start.
if [ "$THEN_START" -eq 1 ] && [ "$UNKNOWN" -eq 0 ]; then
  exec bash "$HERE/workspace-start.sh" "${START_ARGS[@]}"
fi
sw_lock_release
[ "$UNKNOWN" -eq 0 ] || exit 1
exit 0
