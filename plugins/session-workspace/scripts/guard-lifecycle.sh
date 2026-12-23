#!/usr/bin/env bash
# Generic schema-v3+ lifecycle reminders. The inactive path is deliberately
# pure bash and silent because UserPromptSubmit runs on every turn.
# A lead of the default layout gets its role at session start, because no file of
# the project has to name it. That path is pure bash too.
set -uo pipefail

EVENT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --event) EVENT="${2:-}"; shift 2 ;;
    --codex-hook-output) shift ;;
    *) exit 0 ;;
  esac
done

CONFIG="${SESSION_WORKSPACE_CONFIG:-}"
GUARDS="${SESSION_WORKSPACE_GUARDS_JSON:-}"
if [ "$EVENT" = session ] && [ "${SESSION_WORKSPACE_ROLE:-}" = lead ] && [ -r "$CONFIG" ]; then
  # A versioned file can have a role of its own with this name. It goes on below.
  if [[ ! "$(<"$CONFIG")" =~ \"schema_version\"[[:space:]]*: ]]; then
    PANE="${SESSION_WORKSPACE_PANE_NAME:-}"
    case "$PANE" in *[!a-z0-9-]*) exit 0 ;; *-lead) : ;; *) exit 0 ;; esac
    printf '{"hookSpecificOutput":{"hookEventName":"SessionStart","additionalContext":"%s"}}\n' \
      "session-workspace: pane ${PANE} is the lead of this project. Before you act on an objective, read the Lead section of the session-workspace workspace-orchestrator skill. Delegate work to orchestrators. Do not start executors or reviewers. This role grants no permission."
    exit 0
  fi
fi
[ -n "$CONFIG" ] && [ -n "$GUARDS" ] || exit 0
case "$EVENT" in
  session) FEATURE='"session_reminder":true'; HOOK_EVENT="SessionStart" ;;
  prompt) FEATURE='"prompt_reminder":true'; HOOK_EVENT="UserPromptSubmit" ;;
  *) exit 0 ;;
esac
case "$GUARDS" in *"$FEATURE"*) : ;; *) exit 0 ;; esac
[ -r "$CONFIG" ] || exit 0
CONFIG_TEXT="$(<"$CONFIG")"
[[ "$CONFIG_TEXT" =~ \"schema_version\"[[:space:]]*:[[:space:]]*(3|4|5|6)[[:space:]]*([,}]) ]] || exit 0

HERE="$(cd "$(dirname "$0")" && pwd)"
command -v jq >/dev/null 2>&1 || exit 0
PLAN="$(bash "$HERE/workspace-plan.sh" --config "$CONFIG" --json 2>/dev/null)" || exit 0

ROW="$(printf '%s' "$PLAN" | jq -r --arg pane "${SESSION_WORKSPACE_PANE_NAME:-}" --argjson expected "$GUARDS" '
  select(.harness.guards == $expected)
  | ([.sessions[].panes[] | select(.name == $pane)] | .[0] // null) as $p
  | select($p != null)
  | [($p.name // "unknown"), ($p.role // "unknown"), (.harness.roles.orchestrator // ""), (.harness.roles.executor // ""), (.harness.roles.reviewer // "")] | @tsv
' 2>/dev/null)" || exit 0
[ -n "$ROW" ] || exit 0
IFS=$'\t' read -r PANE ROLE ORCHESTRATOR EXECUTOR REVIEWER <<<"$ROW"

if [ "$EVENT" = session ]; then
  MESSAGE="session-workspace: pane ${PANE} has role ${ROLE}. Use ${EXECUTOR} for implementation, ${REVIEWER} for independent review and ${ORCHESTRATOR} for coordination. Inspect relevant files across checkouts as needed."
  if [ -n "$REVIEWER" ] && [ "$ROLE" = "$REVIEWER" ]; then
    MESSAGE="$MESSAGE Choose checks for the actual risk."
  fi
else
  MESSAGE="session-workspace reminder: coordinate work across ${ORCHESTRATOR}, ${EXECUTOR} and ${REVIEWER} as needed."
fi

# Claude and Codex consume the same event-specific additionalContext object.
jq -cn --arg event "$HOOK_EVENT" --arg message "$MESSAGE" \
  '{hookSpecificOutput:{hookEventName:$event,additionalContext:$message}}'
