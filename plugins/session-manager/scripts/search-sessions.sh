#!/usr/bin/env bash
# Internal session lookup for the deletion preview via find-or-skip.sh.
# Usage: search-sessions.sh <query>
# Output: tab-separated lines matching the query
# Supported platforms: macOS, Linux, Windows (WSL only)
set -uo pipefail

QUERY="${1:-}"
if [ "$#" -ne 1 ] || [ -z "$QUERY" ]; then
    echo "Usage: search-sessions.sh <name-or-id-or-project>" >&2
    exit 1
fi

# Keep punctuation literal in the quoted comparisons below.
QUERY=$(printf '%s' "$QUERY" | tr -d '\0-\37\177')
if [ -z "$QUERY" ]; then
    echo "ERROR: Query contains only invalid characters"
    exit 1
fi

CLAUDE_DIR="$HOME/.claude"
PROJECTS_DIR="$CLAUDE_DIR/projects"

if [ ! -d "$PROJECTS_DIR" ]; then
    echo "No sessions found"
    exit 0
fi

QUERY_LOWER=$(printf '%s' "$QUERY" | tr '[:upper:]' '[:lower:]')

decode_project_path() {
    local encoded="$1"
    echo "$encoded" | sed 's/^-/\//' | sed 's/-/\//g'
}

# The transcript records the real working directory on every line, so read it
# instead of reverse-engineering the directory name. Fixes hyphenated repo
# names displaying as bogus paths (observed 2026-07-27: a repo named
# "agent-plugins" listed as "/Users/.../Code/agent/plugins"). Falls back to the
# lossy decode when a transcript is unreadable or carries no cwd.
project_path_from_transcript() {
    local jsonl_file="$1" encoded="$2" cwd=""
    cwd=$(grep -ao '"cwd":"[^"]*"' "$jsonl_file" 2>/dev/null | head -1 | sed 's/^"cwd":"//; s/"$//')
    if [ -n "$cwd" ]; then
        printf '%s' "$cwd"
    else
        decode_project_path "$encoded"
    fi
}

human_size() {
    local bytes="$1"
    if [ "$bytes" -ge 1048576 ] 2>/dev/null; then
        echo "$(( bytes / 1048576 )) MB"
    elif [ "$bytes" -ge 1024 ] 2>/dev/null; then
        echo "$(( bytes / 1024 )) KB"
    else
        echo "${bytes} B"
    fi
}

find "$PROJECTS_DIR" -maxdepth 2 -name '*.jsonl' -type f 2>/dev/null | while read -r jsonl_file; do
    filename=$(basename "$jsonl_file" .jsonl)
    session_id="$filename"

    if ! echo "$session_id" | grep -qE '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'; then
        continue
    fi

    project_dir=$(basename "$(dirname "$jsonl_file")")
    project_path=$(project_path_from_transcript "$jsonl_file" "$project_dir")

    # Skip escaped quotes when finding the end. Mask other escapes only after
    # an even number of backslashes, then decode quote, slash and backslash once.
    custom_title=$(grep -a '"type":"custom-title"' "$jsonl_file" 2>/dev/null | tail -1 | sed -E '
        s/.*"customTitle":"(([^"\\]|\\.)*)".*/\1/
        t mask
        d
        :mask
        s@(^|[^\\])((\\\\)*)\\(u[[:xdigit:]]{4}|[^"\\/])@\1\2 @g
        t mask
        s@\\(["\\/])@\1@g') || true
    if [ -z "$custom_title" ]; then
        custom_title="(untitled)"
    fi

    # Case-insensitive matching against name, ID, and project
    title_lower=$(printf '%s' "$custom_title" | tr '[:upper:]' '[:lower:]')
    project_lower=$(printf '%s' "$project_path" | tr '[:upper:]' '[:lower:]')
    # Treat a leading dash or glob character as part of the target.
    if [[ "$title_lower" == *"$QUERY_LOWER"* || "$session_id" == "$QUERY_LOWER"* ||
          "$project_lower" == *"$QUERY_LOWER"* ]]; then
        if [[ "$(uname)" == "Darwin" ]]; then
            file_size=$(stat -f '%z' "$jsonl_file" 2>/dev/null || echo "0")
            last_modified=$(stat -f '%Sm' -t '%Y-%m-%d %H:%M' "$jsonl_file" 2>/dev/null || echo "unknown")
        else
            file_size=$(stat -c '%s' "$jsonl_file" 2>/dev/null || echo "0")
            last_modified=$(stat -c '%y' "$jsonl_file" 2>/dev/null | cut -d'.' -f1 || echo "unknown")
        fi

        size_human=$(human_size "$file_size")
        printf '%s\t%s\t%s\t%s\t%s\n' "$custom_title" "$session_id" "$project_path" "$size_human" "$last_modified"
    fi
done | sort -t$'\t' -k5 -r
