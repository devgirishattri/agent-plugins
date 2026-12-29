#!/usr/bin/env bash
# delete-all-sessions.sh - Bulk-delete every session under ONE project directory.
# Usage: delete-all-sessions.sh [project-path] [--confirmed --preview-sha256 HASH]
#   Preview by default. Confirmation covers the same project and eligible IDs.
#   No arg: uses the current working directory's project.
# SAFETY:
#   - Scoped to a single encoded project dir; refuses "all"/global wipes.
#   - Rejects path-traversal and verifies the resolved dir stays inside projects/.
#   - Enumerates session UUIDs, then delegates each removal to delete-session.sh,
#     which re-validates the UUID format before deleting anything.
# Supported platforms: macOS, Linux, Windows (WSL only)
set -uo pipefail

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
CLAUDE_DIR="$HOME/.claude"
PROJECTS_DIR="$CLAUDE_DIR/projects"

FILTER=""
CONFIRMED=0
PREVIEW_SHA=""
while [ "$#" -gt 0 ]; do
    case "$1" in
        --confirmed) CONFIRMED=1 ;;
        --preview-sha256)
            if [ -n "$PREVIEW_SHA" ] || ! [[ "${2:-}" =~ ^[a-f0-9]{64}$ ]]; then
                echo "REFUSED: --preview-sha256 requires one 64-character lowercase hex digest." >&2
                exit 2
            fi
            PREVIEW_SHA="$2"
            shift ;;
        *)
            if [ -n "$FILTER" ]; then echo "ERROR: expected one project path." >&2; exit 1; fi
            FILTER="$1" ;;
    esac
    shift
done
[ -z "$FILTER" ] && FILTER="$(pwd)"
if { [ "$CONFIRMED" = 1 ] && [ -z "$PREVIEW_SHA" ]; } ||
   { [ "$CONFIRMED" = 0 ] && [ -n "$PREVIEW_SHA" ]; }; then
    echo "REFUSED: deletion requires --confirmed and --preview-sha256 HASH together." >&2
    exit 2
fi

selection_changed() {
    echo "REFUSED: session selection changed. Nothing was deleted. Preview again and obtain fresh confirmation." >&2
    exit 1
}

if [ "$FILTER" = "all" ]; then
    echo "ERROR: Refusing a global wipe. Pass a single project path (defaults to the current dir)."
    echo "This flag only deletes sessions for one project directory at a time."
    exit 1
fi

if [ ! -d "$PROJECTS_DIR" ]; then
    [ "$CONFIRMED" = 0 ] || selection_changed
    echo "No sessions found (projects directory does not exist)"
    exit 0
fi

# Reject path-traversal sequences
if <<< "$FILTER" grep -qE '(^|/)\.\.(/|$)'; then
    echo "ERROR: Invalid path (path traversal not allowed)"
    exit 1
fi

# Encode: /Users/foo/Code/bar -> -Users-foo-Code-bar
encoded=$(printf '%s' "$FILTER" | sed 's|/|-|g')
target="$PROJECTS_DIR/$encoded"
# Verify the resolved path stays STRICTLY within the real PROJECTS_DIR. Both
# sides are canonicalized with `pwd -P` so a symlinked encoded-project dir (or a
# symlinked ancestor) that escapes the tree is resolved to its true location and
# rejected. The trailing-slash boundary (projects/<x>) is a real path test: a
# sibling like "projects-evil" or PROJECTS_DIR itself can never match, unlike the
# old bare-prefix strip which accepted "projects-evil".
projects_real=$(cd "$PROJECTS_DIR" 2>/dev/null && pwd -P) || projects_real=""
resolved=$(cd "$target" 2>/dev/null && pwd -P) || resolved=""
# A MISSING/unreadable target dir is benign: there are simply no sessions for it.
if [ -z "$resolved" ]; then
    [ "$CONFIRMED" = 0 ] || selection_changed
    echo "No sessions found for project: $FILTER"
    exit 0
fi
# Past this point the target DID resolve. If we cannot establish the projects
# boundary, or the target lands OUTSIDE it (a symlinked encoded-project dir or
# ancestor escaping the tree), that is an actively unsafe condition — fail loudly
# and non-zero, never a benign "no sessions".
if [ -z "$projects_real" ]; then
    echo "REFUSED: cannot resolve the projects directory boundary ($PROJECTS_DIR)." >&2
    exit 2
fi
case "$resolved" in
    "$projects_real"/*) : ;;   # strictly inside the real projects dir — OK
    *)
        echo "REFUSED: project path '$FILTER' resolves OUTSIDE $projects_real (symlinked project dir or ancestor?): $resolved" >&2
        echo "  Refusing to enumerate or delete sessions outside the projects tree." >&2
        exit 2
        ;;
esac

# Collect UUID-named session transcripts directly under the project dir.
# (maxdepth 1 avoids subagent data dirs and the memory/ folder.)
session_ids=$(
    find "$resolved" -maxdepth 1 -name '*.jsonl' -type f -print0 |
        while IFS= read -r -d '' f; do
            sid=${f##*/}
            sid=${sid%.jsonl}
            if [[ "$sid" =~ ^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$ ]]; then
                printf '%s\n' "$sid"
            fi
        done | LC_ALL=C sort -u
) || exit 1

if [ -z "$session_ids" ]; then
    [ "$CONFIRMED" = 0 ] || selection_changed
    echo "No sessions found for project: $FILTER"
    exit 0
fi

total=$(grep -c . <<< "$session_ids")

# Hash the project and sorted UUIDs, never mutable transcript contents.
if command -v shasum >/dev/null 2>&1; then hasher=(shasum -a 256); else hasher=(sha256sum); fi
if ! digest=$(printf '%s\0' "$FILTER" "$resolved" "$session_ids" | "${hasher[@]}") ||
   ! [[ "${digest%% *}" =~ ^[a-f0-9]{64}$ ]]; then
    echo "ERROR: cannot hash the preview. A working shasum or sha256sum is required." >&2
    exit 1
fi
digest=${digest%% *}
if [ "$CONFIRMED" = 0 ]; then
    echo "Preview: $total eligible session(s) for project: $FILTER"
    echo "Project dir: $resolved"
    printf '%s\n' "$session_ids"
    printf 'Preview SHA256\t%s\n' "$digest"
    exit 0
fi
[ "$digest" = "$PREVIEW_SHA" ] || selection_changed

echo "Bulk-deleting $total session(s) for project: $FILTER"
echo "Project dir: $resolved"
echo "===================================="

ok=0
fail=0
while IFS= read -r sid; do
    [ -z "$sid" ] && continue
    echo ""
    if bash "$SCRIPT_DIR/delete-session.sh" "$sid" --confirmed; then
        ok=$(( ok + 1 ))
    else
        fail=$(( fail + 1 ))
    fi
done < <(printf '%s\n' "$session_ids")

echo ""
echo "===================================="
echo "Sessions: $total processed | $ok fully deleted | $fail with failures"
if [ "$fail" -gt 0 ]; then
    echo "WARNING: Some sessions did not delete cleanly. Check permissions and retry."
    exit 1
fi
