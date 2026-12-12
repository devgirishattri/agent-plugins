#!/usr/bin/env bash
# Only an explicit single-session target needs a cross-project lookup.
case "${1:-}" in
    ""|--all) exit 0 ;;
esac
exec bash "$(dirname "$0")/search-sessions.sh" "$1"
