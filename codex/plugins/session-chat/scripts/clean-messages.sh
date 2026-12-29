#!/usr/bin/env bash
# clean-messages.sh — Dry-run or delete trusted session-chat message files
# Usage: clean-messages.sh [--older-than 7d] [--sender name] [--recipient name] [--apply --preview-sha256 HASH]
# Supported platforms: macOS, Linux
set -uo pipefail

source "$(dirname "$0")/lib.sh"

OLDER_THAN="7d"
FILTER_SENDER=""
FILTER_RECIPIENT=""
APPLY=0
PREVIEW_SHA=""

usage() {
  echo "Usage: clean-messages.sh [--older-than 7d] [--sender name] [--recipient name] [--apply --preview-sha256 HASH]"
}

duration_to_seconds() {
  local value="$1"
  local number unit
  number="${value%[smhd]}"
  unit="${value#$number}"
  case "$number" in
    ''|*[!0-9]*) return 1 ;;
  esac
  case "$unit" in
    s|'') printf '%s\n' "$number" ;;
    m) printf '%s\n' $((number * 60)) ;;
    h) printf '%s\n' $((number * 3600)) ;;
    d) printf '%s\n' $((number * 86400)) ;;
    *) return 1 ;;
  esac
}

parse_message_name() {
  parse_message_filename "$1" || return 1
  MSG_TS="$MF_EPOCH"
  MSG_SENDER="$MF_FROM"
  MSG_RECIPIENT="$MF_TO"
}

seen=" "
while [ "$#" -gt 0 ]; do
  case "$seen" in *" $1 "*) usage >&2; exit 1 ;; esac
  seen="$seen$1 "
  case "$1" in
    --older-than)
      [ "$#" -ge 2 ] || { usage >&2; exit 1; }
      [[ "$2" =~ ^(0|[1-9][0-9]{0,8})[smhd]?$ ]] || { usage >&2; exit 1; }
      OLDER_THAN="$2"
      shift 2
      ;;
    --sender)
      [ "$#" -ge 2 ] && [[ "$2" =~ ^[A-Za-z0-9_][A-Za-z0-9_-]*$ ]] || { usage >&2; exit 1; }
      FILTER_SENDER="$2"
      shift 2
      ;;
    --recipient)
      [ "$#" -ge 2 ] && [[ "$2" =~ ^[A-Za-z0-9_][A-Za-z0-9_-]*$ ]] || { usage >&2; exit 1; }
      FILTER_RECIPIENT="$2"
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

# Bind the displayed candidates and normalized filters to this store. A legacy
# direct caller may omit the digest. The Codex skill and strict policy require it.
# Resolve candidates relative to one open directory. Recheck identity at
# unlink time and never expand the selection if the directory changes.
process_preview() {
  python3 -I -B -c '
import hashlib, os, stat, sys
apply, approved, root = sys.argv[1:4]
h = hashlib.sha256(os.fsencode(repr(sys.argv[3:])))
directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
def identity(name):
    s = os.stat(name, dir_fd=directory, follow_symlinks=False)
    if not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid() or s.st_nlink != 1:
        sys.exit("Unsafe message file")
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns
rows = []
for path in sorted(filter(None, sys.stdin.buffer.read().split(b"\0"))):
    if os.path.dirname(path) != os.fsencode(root):
        sys.exit("Unexpected cleanup directory")
    name = os.path.basename(path)
    before = identity(name)
    rows.append((name, before))
    h.update(repr((name, before)).encode())
if apply == "0":
    print("Preview SHA256\t" + h.hexdigest())
elif approved and approved != h.hexdigest():
    sys.exit("Cleanup selection changed. Preview and confirm again.")
for name, before in rows:
    if apply == "1":
        if identity(name) != before:
            sys.exit("Message changed during cleanup. Stop and check prior deletions.")
        os.unlink(name, dir_fd=directory)
    print("Deleted" if apply == "1" else "Would delete", os.path.join(root, os.fsdecode(name)), sep="\t", flush=True)
os.close(directory)
' "$APPLY" "$PREVIEW_SHA" "$@"
}

threshold_seconds=$(duration_to_seconds "$OLDER_THAN") || {
  echo "ERROR: Invalid duration: $OLDER_THAN. Use a value like 7d, 12h, 30m, or 60s." >&2
  exit 1
}

# Delivery may use the provider default. Cleanup must never select that
# default implicitly, even for a preview. Reject before mkdir or migration.
store_ok=0
case "${SESSION_CHAT_TARGET_MESSAGES_DIR:-}/" in
  *//*|*/../*|*/./*|*$'\n'*|*$'\r'*) : ;;
  /*?/) [ -n "${SESSION_CHAT_TARGET_MESSAGES_DIR:-}" ] && store_ok=1 ;;
esac
if [ "${store_ok:-0}" != 1 ]; then
  echo "ERROR: cleanup requires an inherited absolute SESSION_CHAT_TARGET_MESSAGES_DIR. Relaunch with the correct store." >&2
  exit 1
fi
ensure_messages_dir || exit 1
MESSAGES_DIR=$(cd "$MESSAGES_DIR" && pwd -P) || exit 1
shopt -s nullglob dotglob

validate_cleanup_file() {
  local file="$1" base="${1##*/}" parent
  # Exact dispatch grammar: epoch-pid-randomhex-sender-to-recipient.md.
  # Validate the whole basename before parsing timestamps or resolving paths.
  if ! [[ "$base" =~ ^(0|[1-9][0-9]{0,17})-[0-9]+-[0-9a-f]{8,16}-[a-zA-Z0-9_-]+-to-[a-zA-Z0-9_-]+\.md$ ]]; then
    echo "ERROR: Refusing non-conforming message filename: $file" >&2
    return 1
  fi
  parent=$(cd "${file%/*}" && pwd -P) || return 1
  if [ "$parent" != "$MESSAGES_DIR" ] || [ -L "$file" ] || [ ! -f "$file" ] || [ ! -O "$file" ]; then
    echo "ERROR: Refusing unsafe message file: $file" >&2
    return 1
  fi
}

# Quoted glob preserves embedded newlines on BSD and GNU systems alike.
# Preflight every candidate so a bad entry cannot cause a partial cleanup.
for file in "$MESSAGES_DIR"/*.md; do
  [ -e "$file" ] || [ -L "$file" ] || continue
  validate_cleanup_file "$file" || exit 1
done
if [ "$APPLY" = 0 ]; then
  duration=$OLDER_THAN
  case "$duration" in *[smhd]) : ;; *) duration="${duration}s" ;; esac
  printf 'Preview filters\tolder-than=%s\tseconds=%s\tsender=%s\trecipient=%s\n' "$duration" "$threshold_seconds" "${FILTER_SENDER:-*}" "${FILTER_RECIPIENT:-*}"
fi
now=$(date +%s)
count=0
total_size=0

delivery_cleanup_snapshot "$MESSAGES_DIR" || {
  echo "ERROR: Cannot verify pending dispatches. Nothing was deleted." >&2
  exit 1
}
selected=()
for file in "$MESSAGES_DIR"/*.md; do
  [ -e "$file" ] || [ -L "$file" ] || continue
  validate_cleanup_file "$file" || exit 1
  base=${file##*/}
  parse_message_name "$base" || continue
  case "$MSG_TS" in
    ''|*[!0-9]*) age=0 ;;
    *) age=$((now - MSG_TS)) ;;
  esac
  [ "$age" -lt "$threshold_seconds" ] && continue
  [ -n "$FILTER_SENDER" ] && [ "$MSG_SENDER" != "$FILTER_SENDER" ] && continue
  [ -n "$FILTER_RECIPIENT" ] && [ "$MSG_RECIPIENT" != "$FILTER_RECIPIENT" ] && continue
  delivery_cleanup_eligible "$MESSAGES_DIR" "$file" || continue
  size=$(wc -c < "$file" | tr -d ' ')
  count=$((count + 1))
  total_size=$((total_size + size))
  selected+=("$file")
done

printf '%s\0' ${selected[@]+"${selected[@]}"} |
  process_preview "$MESSAGES_DIR" "$OLDER_THAN" "$FILTER_SENDER" "$FILTER_RECIPIENT" || exit 1

if [ "$APPLY" -eq 1 ]; then
  printf 'Summary\tdeleted=%s\ttotal_bytes=%s\n' "$count" "$total_size"
else
  printf 'Summary\twould_delete=%s\ttotal_bytes=%s\n' "$count" "$total_size"
  echo "Dry run only. After confirmation use --apply --preview-sha256 HASH to delete exactly these files."
fi
