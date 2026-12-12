#!/usr/bin/env bash
# chronos: emit the current date/time as Codex UserPromptSubmit context.

set -uo pipefail

# Drain the hook payload even though this hook does not need its fields.
cat >/dev/null 2>&1 || true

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
  echo "chronos: invalid AGENT_PLUGINS_TIME_ZONE '${AGENT_PLUGINS_TIME_ZONE:-}'" >&2
  exit 0
}
stamp=$(TZ="$timezone" LC_ALL=C date '+%a %Y-%m-%d %H:%M:%S %Z %z' 2>/dev/null) || exit 0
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
printf '{"hookSpecificOutput":{"hookEventName":"UserPromptSubmit","additionalContext":"%s"}}\n' "$context"
exit 0
