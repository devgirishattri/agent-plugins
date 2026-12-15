#!/usr/bin/env bash
set -euo pipefail
exec python3 -I -B "$(dirname "$0")/../audit-fixture.py" create "${1:-$PWD}"
