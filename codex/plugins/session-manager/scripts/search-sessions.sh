#!/usr/bin/env bash
# Internal active-session lookup for prepare-delete.sh.
set -uo pipefail

if [ "$#" -ne 1 ] || [ -z "$1" ]; then
    echo "Usage: search-sessions.sh <name-or-id-or-project>" >&2
    exit 1
fi

QUERY=$1
QUERY=$(printf '%s' "$QUERY" | tr -d '\0-\37\177')
if [ -z "$QUERY" ]; then
    echo "ERROR: Query contains only invalid characters"
    exit 1
fi

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
command -v python3 >/dev/null 2>&1 || {
    echo "ERROR: python3 is required to read Codex session metadata." >&2
    exit 127
}
exec python3 "$SCRIPT_DIR/session-metadata.py" search -- "$QUERY"
