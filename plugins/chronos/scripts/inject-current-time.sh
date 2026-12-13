#!/usr/bin/env bash
# chronos: emit the current date/time as additionalContext for Claude Code hooks.
#
# UserPromptSubmit: always emits (every prompt gets a fresh timestamp).
# PostToolBatch (and PreToolUse, from configurations before 0.1.5): emits only
# when CHRONOS_INTERVAL_MIN (default 5) minutes have elapsed since the last
# emission for this session, so long autonomous turns stay time-aware without
# injecting a line per tool call. PostToolBatch runs once after a whole batch of
# parallel tool calls, before the next model request, so it costs one hook run
# per batch instead of one per tool call.
set -uo pipefail

# Registration supplies the event. Recent clients also export the session
# ID, so a large batch can drain directly without copying or parsing results.
case "$*" in
  "--event prompt") event=UserPromptSubmit ;;
  "--event batch") event=PostToolBatch ;;
  "") event="" ;;  # Legacy registration. Read both fields from the payload.
  *) cat >/dev/null 2>&1 || true; exit 0 ;;
esac
session_id="${CLAUDE_CODE_SESSION_ID:-}"
if [ -n "$event" ] && [ -n "$session_id" ]; then
  cat >/dev/null 2>&1 || true
elif command -v jq >/dev/null 2>&1; then
  session_id=""
  fields=$(jq -r '[(.hook_event_name | if type == "string" and length > 0 then . else "UserPromptSubmit" end),
    (.session_id | if type == "string" then . else "" end)] | @tsv' 2>/dev/null) || fields=""
  if [ -n "$fields" ]; then
    IFS=$'\t' read -r payload_event session_id <<<"$fields"
    event=${event:-$payload_event}
  fi
else
  session_id=""
  cat >/dev/null 2>&1 || true
fi
event=${event:-UserPromptSubmit}
case "$event" in UserPromptSubmit|PostToolBatch|PreToolUse) ;; *) exit 0 ;; esac
case "$session_id" in *[!A-Za-z0-9_.-]*) session_id="" ;; esac
interval_min="${CHRONOS_INTERVAL_MIN:-5}"
case "$interval_min" in (*[!0-9]*|''|?????????*) interval_min=5 ;; esac
interval_min=$((10#$interval_min))
# Prompts and unthrottled refreshes work statelessly. A throttled batch
# needs a session so it cannot compete with other sessions for a timestamp.
if [ -z "$session_id" ] && [ "$event" != UserPromptSubmit ] && [ "$interval_min" -gt 0 ]; then
  exit 0
fi

resolve_timezone() {
  local timezone="${AGENT_PLUGINS_TIME_ZONE:-Asia/Kolkata}" root
  case "$timezone" in
    ""|/*|*..*|*[!A-Za-z0-9_+./-]*) return 1 ;;
  esac
  for root in /usr/share/zoneinfo /usr/share/lib/zoneinfo /usr/lib/zoneinfo; do
    [ -f "$root/$timezone" ] && { printf '%s\n' "$timezone"; return 0; }
  done
  return 1
}

timezone=$(resolve_timezone) || {
  echo "chronos: invalid AGENT_PLUGINS_TIME_ZONE" >&2
  exit 0
}
stamp=$(TZ="$timezone" LC_ALL=C date '+%s %a %Y-%m-%d %H:%M:%S %Z %z' 2>/dev/null) || exit 0
epoch=${stamp%% *}
case "$epoch" in (*[!0-9]*|'') exit 0 ;; esac
stamp=${stamp#* }

# Throttle state lives under a per-user, owner-only directory — never the
# shared temp root. A predictable path under /tmp let another local user
# pre-create the directory and plant a symlink where the state file goes, so
# the truncating write below would clobber any file the victim can write.
# Precedence: XDG_RUNTIME_DIR (per-user 0700 tmpfs on Linux) > XDG_CACHE_HOME >
# $HOME/.cache. Every access re-checks ownership and refuses symlinks; on any
# doubt the hook skips the state (emitting is harmless) and never writes.
state_root="${XDG_RUNTIME_DIR:-${XDG_CACHE_HOME:-${HOME:-/nonexistent}/.cache}}"
state_dir="${state_root}/chronos"
state_file="${state_dir}/last-$session_id"

state_dir_ok() {
  [ -d "$state_dir" ] && [ ! -L "$state_dir" ] && [ -O "$state_dir" ]
}
state_read() {
  state_dir_ok || return 1
  [ -f "$state_file" ] && [ ! -L "$state_file" ] && [ -O "$state_file" ] || return 1
  # mktemp records have no final newline.
  IFS= read -r -n 12 last < "$state_file" || [ -n "$last" ]
}
state_write() {
  if [ ! -e "$state_dir" ] && [ ! -L "$state_dir" ]; then
    ( umask 077; mkdir -p "$state_dir" ) 2>/dev/null || return 0
  fi
  state_dir_ok || return 0
  chmod 0700 "$state_dir" 2>/dev/null || true
  [ ! -L "$state_file" ] || return 0
  local tmp
  tmp=$(mktemp "$state_dir/.last.XXXXXX" 2>/dev/null) || return 0
  if printf '%s' "$epoch" > "$tmp" 2>/dev/null && [ ! -L "$state_file" ]; then
    mv -f "$tmp" "$state_file" 2>/dev/null || rm -f "$tmp" 2>/dev/null
  else
    rm -f "$tmp" 2>/dev/null
  fi
  return 0
}

if [ "$event" != UserPromptSubmit ] && [ "$interval_min" -gt 0 ]; then
  last=""
  state_read || last=0
  case "$last" in (*[!0-9]*|''|????????????*) last=0 ;; esac
  elapsed=$((epoch - 10#$last))
  if [ "$elapsed" -ge 0 ] && [ "$elapsed" -lt $((interval_min * 60)) ]; then
    exit 0
  fi
fi

local_part=${stamp% *}
offset=${stamp##* }
case "$offset" in
  [+-][0-9][0-9][0-9][0-9]) offset="${offset:0:3}:${offset:3:2}" ;;
  *) exit 0 ;;
esac

context="Current time: ${local_part} (UTC${offset})."

json_escape() {
  local value="$1"
  value=${value//\\/\\\\}
  value=${value//\"/\\\"}
  value=${value//$'\n'/\\n}
  value=${value//$'\r'/\\r}
  value=${value//$'\t'/\\t}
  printf '%s' "$value"
}

context=$(json_escape "$context")
if [ -n "$session_id" ]; then state_write; fi
printf '{"hookSpecificOutput":{"hookEventName":"%s","additionalContext":"%s"}}\n' "$event" "$context"
exit 0
