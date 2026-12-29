#!/usr/bin/env bash
# messages-clean.sh — Delete old dispatched message files. Dry-run by default.
# Usage: messages-clean.sh [--older-than DAYS] [--from NAME] [--to NAME] [--apply [--preview-sha256 HASH]]
# A dry-run prints "Preview SHA256<TAB>HASH" over the store, the filters, and the
# name and content of every listed file. --apply --preview-sha256 HASH deletes
# only if this run computes the same value. A bare --apply does no such check.
set -uo pipefail

source "$(dirname "$0")/lib.sh"

DAYS=7
FROM=""
TO=""
APPLY=0
PREVIEW_SHA=""
USAGE="Usage: messages-clean.sh [--older-than DAYS] [--from NAME] [--to NAME] [--apply [--preview-sha256 HASH]]"
while [ $# -gt 0 ]; do
  case "$1" in
    --older-than)
      [ "$#" -ge 2 ] && [ -n "$2" ] || { echo "ERROR: --older-than requires a value (days). $USAGE" >&2; exit 1; }
      DAYS="$2"; shift 2 ;;
    --from)
      [ "$#" -ge 2 ] && [ -n "$2" ] || { echo "ERROR: --from requires a value. $USAGE" >&2; exit 1; }
      FROM="$2"; shift 2 ;;
    --to)
      [ "$#" -ge 2 ] && [ -n "$2" ] || { echo "ERROR: --to requires a value. $USAGE" >&2; exit 1; }
      TO="$2"; shift 2 ;;
    --apply)      APPLY=1;        shift ;;
    --preview-sha256)
      [ "$#" -ge 2 ] && [[ "$2" =~ ^[a-f0-9]{64}$ ]] || { echo "ERROR: --preview-sha256 requires 64 lowercase hex characters. $USAGE" >&2; exit 1; }
      PREVIEW_SHA="$2"; shift 2 ;;
    -h|--help)
      echo "$USAGE"
      echo "Default: dry-run, --older-than 7. Files newer than the threshold are kept."
      exit 0
      ;;
    *) echo "ERROR: unknown arg: $1" >&2; exit 1 ;;
  esac
done

if ! [[ "$DAYS" =~ ^[0-9]+$ ]]; then
  echo "ERROR: --older-than must be an integer (days)." >&2
  exit 1
fi
DAYS=$((10#$DAYS))   # decimal everywhere: "010" is ten days, not octal eight

if [ -n "$PREVIEW_SHA" ] && [ "$APPLY" -ne 1 ]; then
  echo "ERROR: --preview-sha256 is only valid with --apply. $USAGE" >&2
  exit 1
fi

# Nothing is listed, hashed or deleted in a store the guard refuses.
if ! ensure_messages_dir; then
  echo "ERROR: messages directory is missing or unsafe: $MESSAGES_DIR. Nothing was deleted." >&2
  exit 1
fi
# The resolved path is captured byte for byte.
resolved=$(cd "$MESSAGES_DIR" && pwd -P && printf x) || { echo "ERROR: could not resolve the store path. Nothing was deleted." >&2; exit 1; }
resolved=${resolved%x}; resolved=${resolved%$'\n'}
case "$MESSAGES_DIR$resolved" in
  *$'\n'*)
    echo "ERROR: store path contains a line break: refusing. Nothing was deleted." >&2
    exit 1 ;;
esac

shopt -s nullglob
files=("$MESSAGES_DIR"/*.md)
shopt -u nullglob

now=$(date +%s)
threshold=$(( now - DAYS * 86400 ))

delivery_cleanup_snapshot "$MESSAGES_DIR" || {
  echo "ERROR: Cannot verify pending dispatches. Nothing was deleted." >&2
  exit 1
}
candidates=()
for f in ${files[@]+"${files[@]}"}; do
  base=$(basename "$f")
  parse_message_filename "$base" || continue
  epoch="$MF_EPOCH"; from="$MF_FROM"; to="$MF_TO"
  if [ "$epoch" -ge "$threshold" ]; then continue; fi
  if [ -n "$FROM" ] && [ "$from" != "$FROM" ]; then continue; fi
  if [ -n "$TO" ] && [ "$to" != "$TO" ]; then continue; fi
  delivery_cleanup_eligible "$MESSAGES_DIR" "$f" || continue
  candidates+=("$f")
done

# SHA-256 tool, in lib.sh file_sha256 order; non-zero when neither exists.
pick_hasher() {
  if command -v shasum >/dev/null 2>&1; then HASHER=(shasum -a 256)
  elif command -v sha256sum >/dev/null 2>&1; then HASHER=(sha256sum)
  else return 1; fi
}

# manifest_fields <root> <path>...: for each path, NUL-terminated name relative
# to <root> and what a removal would take: sha256=<hex>, symlink=<target>, dir or
# other. A missing or unreadable file is an error, never a skip. Files are hashed
# in one xargs batch and matched by position, not by the name the tool prints.
manifest_fields() {
  local root="$1" p out line target i=0 files=() hashes=()
  shift
  for p in "$@"; do
    if [ -f "$p" ] && [ ! -L "$p" ]; then files+=("$p"); fi
  done
  if [ "${#files[@]}" -gt 0 ]; then
    out=$(printf '%s\0' "${files[@]}" | xargs -0 "${HASHER[@]}" 2>/dev/null) || return 1
    while IFS= read -r line; do
      line=${line#\\}   # both tools prefix "\" when they escape a name
      line=${line%% *}
      [[ "$line" =~ ^[a-f0-9]{64}$ ]] || return 1
      hashes+=("$line")
    done <<<"$out"
    [ "${#hashes[@]}" -eq "${#files[@]}" ] || return 1
  fi
  for p in "$@"; do
    printf 'path=%s\0' "${p#"$root"/}" || return 1
    if [ -L "$p" ]; then
      # -n plus printf x gives the exact target, trailing newlines included.
      target=$(readlink -n "$p" && printf x) || return 1
      target=${target%x}
      printf 'symlink=%s\0' "$target"
    elif [ -f "$p" ]; then
      printf 'sha256=%s\0' "${hashes[i]}"
      i=$((i + 1))
    elif [ -d "$p" ]; then printf 'dir\0'
    elif [ -e "$p" ]; then printf 'other\0'
    else return 1
    fi
  done
}

# What a confirmation covers, one NUL-terminated field each, so a newline in a
# file name cannot make two selections hash alike. The current time is never an
# input.
selection_fields() {
  local store p complete=0 paths=()
  store=$(cd "$MESSAGES_DIR" && pwd -P && printf x) || return 1
  store=${store%x}; store=${store%$'\n'}
  printf '%s\0' "messages-clean/preview/v1" "store=$store" "older-than=$DAYS" \
    "from=$FROM" "to=$TO" "files=${#candidates[@]}" || return 1
  [ "${#candidates[@]}" -gt 0 ] || return 0
  # The trailing empty record arrives only when the sort succeeded.
  while IFS= read -r -d '' p; do
    if [ -z "$p" ]; then complete=1; else paths+=("$p"); fi
  done < <(printf '%s\0' "${candidates[@]}" | LC_ALL=C sort -z && printf '\0')
  [ "$complete" -eq 1 ] || return 1
  manifest_fields "$MESSAGES_DIR" "${paths[@]}"
}
selection_digest() {
  local out
  pick_hasher || return 1
  out=$(selection_fields | "${HASHER[@]}" 2>/dev/null) || return 1
  out=${out%% *}
  [[ "$out" =~ ^[a-f0-9]{64}$ ]] || return 1
  printf '%s\n' "$out"
}

# Compare before the first rm, and before the "nothing to clean" exits: an
# emptied selection is a changed selection too.
if [ -n "$PREVIEW_SHA" ]; then
  if ! digest=$(selection_digest); then
    echo "ERROR: cannot check --preview-sha256: a file could not be hashed, or there is no working shasum or sha256sum. Nothing was deleted." >&2
    exit 1
  fi
  if [ "$digest" != "$PREVIEW_SHA" ]; then
    echo "ERROR: cleanup selection changed. Nothing was deleted. Preview again and obtain fresh confirmation." >&2
    exit 1
  fi
fi

if [ "${#files[@]}" -eq 0 ]; then
  echo "No dispatched messages in $MESSAGES_DIR."
  exit 0
fi

if [ "${#candidates[@]}" -eq 0 ]; then
  echo "Nothing to clean (threshold: older than ${DAYS}d)."
  exit 0
fi

if [ "$APPLY" -ne 1 ]; then
  digest=""
  if ! digest=$(selection_digest) && pick_hasher; then
    echo "ERROR: no preview digest: a file to delete could not be hashed. Inspect the store and preview again." >&2
    exit 1
  fi
  echo "DRY-RUN: would delete ${#candidates[@]} files older than ${DAYS}d:"
  for f in "${candidates[@]}"; do echo "  $(basename "$f")"; done
  if [ -n "$digest" ]; then
    printf 'Preview SHA256\t%s\n' "$digest"
    echo
    echo "Re-run with the same filters plus --apply --preview-sha256 $digest to actually delete."
  else
    echo "WARN: no preview digest (needs shasum or sha256sum)." >&2
    echo
    echo "Install shasum or sha256sum, then preview again. That preview prints the command to delete exactly what it lists."
  fi
  exit 0
fi

deleted=0
for f in "${candidates[@]}"; do
  if rm -f "$f"; then deleted=$((deleted + 1)); fi
done
echo "Deleted ${deleted} file(s) older than ${DAYS}d."
