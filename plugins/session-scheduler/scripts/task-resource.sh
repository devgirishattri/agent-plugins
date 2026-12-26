#!/usr/bin/env bash
# Opt-in local resource reservations. The engine verifies the actor under lock.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P) || exit 2
if ! command -v python3 >/dev/null; then
  echo '{"state":"unknown","error":"python3 unavailable"}'
  exit 2
fi
exec python3 -I -B "$HERE/task-resource.py" "$@"
