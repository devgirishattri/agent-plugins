#!/usr/bin/env bash
# pane-health.sh — Liveness and backlog report for named panes, so a dead or
# misnamed worker is caught before a send times out against it.
# Usage: pane-health.sh [name] [--all]
#   name    check a single pane name (searched across all sessions)
#   --all   check named panes in ALL sessions (default: current session)
# Output: name, pane, status, command, location, backlog, send-lock, wake ID.
# Only a verified empty composer can report ok. A draft, ambiguous screen,
# unresolved wake or setup prompt needs attention even if a backlog exists.
#   location: pane's current working directory (so a worker in the wrong repo /
#             worktree is caught before a dispatch lands it in the wrong tree)
#   backlog:  ready/total rows waiting in that pane's durable inbox
#   send-lock: - | held(pid) | STALE(pid) (stale = holder process is gone)
set -uo pipefail

source "$(dirname "$0")/lib.sh"
ensure_tmux

TARGET=""
SCOPE="session"
for arg in "$@"; do
  case "$arg" in
    --all|all) SCOPE="all" ;;
    -h|--help)
      echo "Usage: pane-health.sh [name] [--all]"
      exit 0
      ;;
    -*)
      echo "ERROR: Unknown option: $arg" >&2
      exit 1
      ;;
    *) TARGET="$arg" ;;
  esac
done

if [ -n "$TARGET" ] || [ "$SCOPE" = "all" ]; then
  LIST_ARGS=(-a)
else
  # Resolve the current session with stderr preserved: a sandbox denial here
  # yields an empty session name and is the ROOT failure, to be classified at
  # its source rather than only inferred from the follow-on list-panes probe.
  if ! tmux_capture_checked pane-health-session CURRENT_SESSION TMUX_ERR \
      display-message -p -t "${TMUX_PANE:-}" '#{session_name}'; then
    echo "ERROR: could not resolve the current tmux session.$(tmux_err_detail "$TMUX_ERR")" >&2
    exit 1
  fi
  LIST_ARGS=(-s -t "$CURRENT_SESSION")
fi

# Enumerate with stderr preserved and fail-checked: under a sandboxed exec the
# tmux socket connect() is denied ("Operation not permitted") and the command
# returns no rows — without this we would fall through to "No named panes found"
# and exit 0, turning a denial into a false all-clear. Surface it as a loud error.
if ! tmux_capture_checked pane-health-enum RAW_ROWS TMUX_ERR \
    list-panes "${LIST_ARGS[@]}" -F $'#{@name}\t#{pane_id}\t#{pane_dead}\t#{pane_current_command}\t#{pane_current_path}'; then
  echo "ERROR: could not list tmux panes.$(tmux_err_detail "$TMUX_ERR")" >&2
  exit 1
fi
PANE_ROWS=$(printf '%s\n' "$RAW_ROWS" | awk -F'\t' '$1 != ""')

if [ -n "$TARGET" ]; then
  PANE_ROWS=$(printf '%s\n' "$PANE_ROWS" | awk -F'\t' -v want="$TARGET" '("x" $1) == ("x" want)')
  if [ -z "$PANE_ROWS" ]; then
    echo "ERROR: No pane named '$TARGET'. Run /panes all to see all available named panes." >&2
    exit 1
  fi
fi

if [ -z "$PANE_ROWS" ]; then
  echo "No named panes found (scope: ${SCOPE}). Use /whoami <name> to name panes."
  exit 0
fi

NOW=$(now_ms)
NAME_LIST=$(printf '%s\n' "$PANE_ROWS" | awk -F'\t' '{ print $1 }')

queue_backlog() {
  # queue_backlog <name> <pane_id> <identity> -> "ready/total older". Only this
  # pane can get its messages, so those for an earlier pane count as older.
  local name="$1" pane_id="$2" identity="$3"
  local dir qf
  dir=$(target_messages_dir_for_pane "$pane_id")
  qf=$(queue_file_for "$name" "$dir")
  if [ -L "$dir" ] || [ -L "$dir/queue" ] || [ -L "$qf" ]; then
    printf 'unsafe'
    return 0
  fi
  if [ ! -f "$qf" ]; then
    printf '0/0'
    return 0
  fi
  # A quiet message waits for the next prompt, so it needs no attention.
  awk -F'\t' -v now="$NOW" -v ledger="$dir/deliveries/" -v pane="$identity" '
    function read_record(id,    line, part) {
      last = target = ""
      if (id !~ /^[a-zA-Z0-9_-]+$/) return
      while ((getline line < (ledger id)) > 0) {
        if (target == "") { split(line, part, "\t"); target = part[2] }
        if (line ~ /\t(staged|submitted|blocked|uncertain)\t/) last = line
      }
      close(ledger id)
    }
    $1 != "" {
      read_record($1)
      if (pane != "" && target ~ /^[0-9]+:/ && target != pane) { older++; next }
      total++
      if (($4 !~ /^[0-9]+$/ || $4 <= now) && last !~ /\tblocked\tquiet$/) ready++
    }
    END { printf "%d/%d %d", ready, total, older }
  ' "$qf" 2>/dev/null || printf '0/0'
}

lock_state() {
  local lock="$1" pid
  if [ -L "$lock" ] || [ -L "$lock/pid" ]; then
    printf 'UNSAFE'
    return 0
  fi
  if [ ! -d "$lock" ]; then
    printf -- '-'
    return 0
  fi
  pid=$( { tr -d '[:space:]' < "$lock/pid"; } 2>/dev/null )
  if [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null; then
    printf 'held(%s)' "$pid"
  else
    printf 'STALE(%s)' "${pid:-?}"
  fi
}

OK=0
PROBLEMS=0
OLDER=""
printf 'NAME\tPANE\tSTATUS\tCOMMAND\tLOCATION\tBACKLOG\tSEND-LOCK\tWAKE-ID\n'
while IFS=$'\t' read -r name pane_id dead cmd path; do
  [ -n "$name" ] || continue
  status="ok"; pending="-"; backlog="-"; lock="-"
  if [ "$dead" = "1" ]; then
    status="DEAD"
  elif [ "$(printf '%s\n' "$NAME_LIST" | grep -Fxc "$name")" -gt 1 ]; then
    status="DUPLICATE"
  fi
  if validate_label "$name" >/dev/null 2>&1; then
    dir=$(target_messages_dir_for_pane "$pane_id")
    identity=$(delivery_identity "$pane_id" "$name") || identity=""
    read -r backlog older <<< "$(queue_backlog "$name" "$pane_id" "$identity")"
    [ "${older:-0}" = 0 ] || OLDER="${OLDER}${name}: ${older} older messages were for an earlier pane with this name. They cannot arrive in this one."$'\n'
    lock=$(lock_state "$(wake_lock_path "$name" "$dir")")
  elif [ "$status" = ok ]; then
    status=UNKNOWN
  fi
  if [ "$status" = ok ]; then
    if [ -n "$identity" ]; then
      wake_frame "$pane_id" "$name" "$identity"
      if [ "$FRAME_STATE" != EMPTY ]; then status="$FRAME_STATE"; fi
      # Read only the ID. Health never emits captured text or edits a pane.
      file="$dir/deliveries/.wake-$name-$identity"
      if [ -L "$dir" ] || [ -L "$dir/deliveries" ] || [ -L "$file" ]; then
        status=UNKNOWN
      elif [ -f "$file" ] && [ -O "$file" ]; then
        if read -r id _ < "$file" && [[ "$id" =~ ^[a-f0-9]{16}$ ]]; then pending="$id"; fi
        if [ "$status" = ok ]; then status=UNCERTAIN; fi
      fi
    else
      status=UNKNOWN
    fi
  fi
  case "$backlog" in
    0/*) ;;
    *) [ "$status" = "ok" ] && status="ok(backlog)" ;;
  esac
  if [ "$status" = "ok" ]; then
    OK=$((OK + 1))
  else
    PROBLEMS=$((PROBLEMS + 1))
  fi
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$name" "$pane_id" "$status" "$cmd" "${path:--}" "$backlog" "$lock" "$pending"
done <<EOF_ROWS
$PANE_ROWS
EOF_ROWS

echo "—"
printf '%s' "$OLDER"
echo "${OK} healthy, ${PROBLEMS} needing attention. UNSUBMITTED = unsubmitted input. Leave drafts, partial input and trust or setup choices to the user. For a pending wake, check delivery-status.sh ID before acting. Do not resend. Backlog counts time-eligible rows, including held requests."
exit 0
