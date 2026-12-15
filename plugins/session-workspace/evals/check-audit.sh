#!/usr/bin/env bash
# Portable postcheck. The read-only scope check never runs candidate code.
set -euo pipefail
case "${1:-}" in
  unchanged|fix|typo) ;;
  *) exit 2 ;;
esac
exec python3 -I -B "$(dirname "$0")/audit-fixture.py" "$1" "$2"
