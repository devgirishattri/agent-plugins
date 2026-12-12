#!/usr/bin/env bash
# tasks-clean.sh — Dry-run or delete scheduler task files
# Usage: tasks-clean.sh [--older-than 7d] [--status status] [--apply --preview-sha256 HASH]
# Supported platforms: macOS, Linux
set -uo pipefail

source "$(dirname "$0")/lib.sh"

OLDER_THAN="7d"
STATUS_FILTER=""
APPLY=0
PREVIEW_SHA=""

usage() {
  echo "Usage: tasks-clean.sh [--older-than 7d] [--status status] [--apply --preview-sha256 HASH]"
}

duration_to_seconds() {
  local value="$1"
  local number unit
  number="${value%[smhd]}"
  unit="${value#"$number"}"
  case "$number" in
    ''|*[!0-9]*) return 1 ;;
  esac
  case "$unit" in
    s) printf '%s\n' "$number" ;;
    m) printf '%s\n' $((10#$number * 60)) ;;
    h) printf '%s\n' $((10#$number * 3600)) ;;
    d|'') printf '%s\n' $((10#$number * 86400)) ;;
    *) return 1 ;;
  esac
}

seen=" "
while [ "$#" -gt 0 ]; do
  case "$seen" in *" $1 "*) usage >&2; exit 1 ;; esac
  seen="$seen$1 "
  case "$1" in
    --older-than)
      [ "$#" -ge 2 ] && [[ "$2" != --* ]] && [ -n "$2" ] || { usage >&2; exit 1; }
      [[ "$2" =~ ^(0|[1-9][0-9]{0,8})[smhd]?$ ]] || { usage >&2; exit 1; }
      OLDER_THAN="$2"
      shift 2
      ;;
    --status)
      [ "$#" -ge 2 ] && [[ "$2" =~ ^[A-Za-z0-9_][A-Za-z0-9_-]*$ ]] || { usage >&2; exit 1; }
      STATUS_FILTER="$2"
      shift 2
      ;;
    --preview-sha256)
      [ "$#" -ge 2 ] && [[ "$2" =~ ^[a-f0-9]{64}$ ]] || { usage >&2; exit 1; }
      PREVIEW_SHA=$2
      shift 2
      ;;
    --apply)
      APPLY=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "ERROR: Unknown option: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

if [ -n "$PREVIEW_SHA" ] && { [ "$APPLY" != 1 ] || ! [[ "$OLDER_THAN" =~ ^[1-9][0-9]{0,8}[smhd]$ ]]; }; then
  echo "ERROR: use the preview digest with --apply and explicit positive units." >&2
  exit 1
fi

# Never select a ledger relative to a tool's working directory.
case "$SCHEDULER_DIR/" in
  *//*|*/../*|*/./*|*$'\n'*|*$'\r'*) echo "ERROR: invalid scheduler store" >&2; exit 1 ;;
  /*?/) ;;
  *) echo "ERROR: SESSION_SCHEDULER_HOME must be an absolute directory" >&2; exit 1 ;;
esac

require_jq || exit 1
ensure_dirs || exit 1
threshold=$(duration_to_seconds "$OLDER_THAN") || exit 1

# One implementation enumerates tasks, prompts, handoffs and orphans, and
# reports "kept ... (referenced by ...)" for dependencies outside the batch.
selection() {
  python3 -I -B "$SCRIPT_DIR/cleanup/selection.py" "$1" "$OLDER_THAN" "$threshold" "$STATUS_FILTER" "${2:-}"
}

if [ "$APPLY" = 0 ]; then
  duration=$OLDER_THAN
  case "$duration" in *[smhd]) : ;; *) duration="${duration}d" ;; esac
  printf 'Preview filters\tolder-than=%s\tseconds=%s\tstatus=%s\n' "$duration" "$threshold" "${STATUS_FILTER:-*}"
  selection preview || exit 1
  echo "Dry run only. After confirmation use --apply --preview-sha256 HASH to delete exactly these tasks."
  exit 0
fi

# Lock each candidate and possible owner once, in the same deterministic
# order across callers. No deletion starts while any lock is outstanding.
plan=$(selection locks) || exit 1
digest=${plan%%$'\n'*}
[[ "$digest" =~ ^[a-f0-9]{64}$ ]] || exit 1
mode=legacy
if [ -n "$PREVIEW_SHA" ]; then
  mode=apply
  if [ "$PREVIEW_SHA" != "$digest" ]; then
    echo "ERROR: cleanup selection changed. Preview again and obtain fresh confirmation." >&2
    exit 1
  fi
fi

if [[ "$plan" == *$'\n'* ]]; then
  lock_task_batch_for_command "${plan#*$'\n'}" || exit 1
fi

# Rebuild the complete selection under the locks, including dependencies
# and hidden children. Only the confirmed files are removed.
selection "$mode" "$digest" || exit 1
