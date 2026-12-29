#!/usr/bin/env bash
# send-update.sh — Send one short optional task update to a named tmux pane
# Usage: send-update.sh --event EVENT --task TASK_ID --evidence REVISION
#          --change TEXT --next TEXT [--fallback TEXT] [--reply-to ID] <target-name>
#   --event EVENT        routine, acknowledgement, milestone, decision, blocker,
#                        handover or completion. Any other event is always sent.
#   --evidence REVISION  commit, digest, message id or other revision of the proof
#   --fallback TEXT      summary for a recipient that cannot open the task
#
# This is the only route that can mute or deduplicate. A message that the
# recipient must get goes through send-message.sh or dispatch-to-session.sh.
#
# SESSION_CHAT_NOTIFICATIONS: JSON object of event name to boolean. Only an
# explicit false mutes that event. Anything unset or unreadable sends.
#
# Duplicate check: one update per sender, recipient, task, assignment, event and
# evidence. <messages>/updates/<digest of those fields> holds the message id and
# the sending process id, never text. The sent log and the recipient's archive
# decide what happened to that id. Without one of those the outcome is uncertain:
# it is reported and never sent again. The assignment is the contract generation,
# or the latest "assigned" event of a task without a contract, in
# SESSION_SCHEDULER_HOME. If it cannot be read, the update is sent unchecked.
# Exit status: 0 sent, queued, muted or already sent; 4 unsubmitted (staged in
# the recipient's input line, durable copy queued); 5 unconfirmed, not sent
# again; 1 any other failure, nothing sent.
# Supported platforms: macOS, Linux
set -uo pipefail

source "$(dirname "$0")/lib.sh"

fail() { echo "ERROR: $1 Nothing was sent." >&2; exit 1; }

EVENT=""; TASK_ID=""; EVIDENCE=""; CHANGE=""; NEXT=""; FALLBACK=""; REPLY_TO=""
while [ $# -gt 0 ]; do
  case "$1" in
    --event|--task|--evidence|--change|--next|--fallback|--reply-to)
      [ -n "${2:-}" ] || fail "$1 requires a value."
      case "$2" in *[[:cntrl:]]*) fail "$1 must be a single line." ;; esac
      ;;
  esac
  case "$1" in
    --event) EVENT="$2" ;;
    --task) TASK_ID="$2" ;;
    --evidence) EVIDENCE="$2" ;;
    --change) CHANGE="$2" ;;
    --next) NEXT="$2" ;;
    --fallback) FALLBACK="$2" ;;
    --reply-to) REPLY_TO="$2" ;;
    *) break ;;
  esac
  shift 2
done
TARGET_NAME="${1:-}"
if [ $# -ne 1 ] || [ -z "$EVENT" ] || [ -z "$TASK_ID" ] || [ -z "$EVIDENCE" ] || [ -z "$CHANGE" ] || [ -z "$NEXT" ]; then
  fail "Usage: send-update.sh --event EVENT --task TASK_ID --evidence REVISION --change TEXT --next TEXT [--fallback TEXT] [--reply-to ID] <pane-name>."
fi
[[ "$EVENT" =~ ^[a-z][a-z_-]{0,31}$ ]] || fail "--event expects lowercase letters, _ and -."
[[ "$EVIDENCE" =~ ^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,127}$ ]] || fail "--evidence expects one revision without spaces, up to 128 characters."
# Together these limits stay below the default send limit of 1024 characters.
[ "${#CHANGE}" -le 240 ] && [ "${#NEXT}" -le 160 ] && [ "${#FALLBACK}" -le 320 ] \
  || fail "Keep --change within 240 characters, --next within 160 and --fallback within 320."
validate_label "$TARGET_NAME" || exit 1

TEXT="$EVENT update: $CHANGE | Evidence: $EVIDENCE | Next: $NEXT"
[ -z "$FALLBACK" ] || TEXT="$TEXT | If you cannot open the task: $FALLBACK"
TEXT=$(apply_envelope "$REPLY_TO" "$TASK_ID" "$TEXT") || exit 1

case "$EVENT" in
  routine|acknowledgement|milestone|decision|blocker|handover|completion) KNOWN=1 ;;
  *) KNOWN=0; echo "NOTE: unknown event '$EVENT': sent without a preference or duplicate check." >&2 ;;
esac

# preference: prints muted or enabled; fails when the setting is not one object.
preference() {
  printf '%s' "$SESSION_CHAT_NOTIFICATIONS" | jq -ers --arg event "$EVENT" '
    if length == 1 and (.[0] | type) == "object"
    then (if .[0][$event] == false then "muted" else "enabled" end) else empty end' 2>/dev/null
}
if [ "$KNOWN" -eq 1 ] && [ -n "${SESSION_CHAT_NOTIFICATIONS:-}" ]; then
  if ! choice=$(preference); then
    echo "NOTE: cannot read SESSION_CHAT_NOTIFICATIONS as one JSON object (needs jq); no update is muted." >&2
  elif [ "$choice" = muted ]; then
    echo "Muted: $EVENT updates are off in SESSION_CHAT_NOTIFICATIONS. Nothing was sent to $TARGET_NAME."
    exit 0
  fi
fi

# These two never need an answer or an extra turn.
case "$EVENT" in routine|acknowledgement) delivery_quiet ;; esac

ensure_tmux
SENDER=$(get_my_name) || exit 1
# Two first users of a new store can collide while it is set up. The one that
# loses finds the store ready on a second check. An unsafe store fails both.
ensure_messages_dir || ensure_messages_dir || fail "The message store is unsafe or unavailable: $MESSAGES_DIR."
MESSAGE_ID=$(generate_id) || fail "Could not generate a message id."

# assignment: identifies the task's current assignment, or fails. The Scheduler
# owns these files, so this only looks. private_record_state is for the message
# store: it tightens modes.
assignment() {
  local home="${SESSION_SCHEDULER_HOME:-}" dir file
  home="${home%/}"
  [ -n "$home" ] || return 1
  for dir in "$home" "$home/tasks"; do
    [ ! -L "$dir" ] && [ -d "$dir" ] && [ -O "$dir" ] || return 1
  done
  file="$home/tasks/$TASK_ID.json"
  [ ! -L "$file" ] && [ -f "$file" ] && [ -O "$file" ] && [ -r "$file" ] || return 1
  [ "$(stat -c '%h' "$file" 2>/dev/null || stat -f '%l' "$file" 2>/dev/null)" = 1 ] || return 1
  jq -ers --arg id "$TASK_ID" '
    select(length == 1) | .[0] | select(.id == $id)
    | if has("contract") then .contract | select(.version == 1) | .generation
        | select(type == "number" and . >= 1 and . == floor) | "contract:\(.)"
      else [.history[] | select(.event == "assigned") | .ts] | select(length > 0)
        | "assigned:\(length):\(last)" end' "$file" 2>/dev/null
}

# receipt <id>: prints the result that the existing records prove: live, queued,
# unsubmitted or received. "accepted" means only that a durable copy was queued:
# the text can be delivered, waiting or staged.
# 1 no record has it, 2 a record is unsafe or damaged, so nothing is proved.
receipt() {
  local id="$1" pane dir file row state="" missing=1 target_dir="$MESSAGES_DIR"
  file=$(sent_log_file)
  private_record_state "$file" "$MESSAGES_DIR"
  case $? in
    0) state=$(awk -F'\t' -v id="$id" '("x" $2) == ("x" id) { s = ($6 == "" ? "damaged" : $6) } END { print s }' "$file") || missing=2 ;;
    2) missing=2 ;;
  esac
  case "$state" in
    live|submitted|queued) printf '%s\n' "$state"; return 0 ;;
    unsubmitted|uncertain|"") ;;
    *) state=""; missing=2 ;;
  esac
  # The recipient's own archive row also settles an unsubmitted message.
  if pane=$(resolve_pane "$TARGET_NAME" 2>/dev/null); then target_dir=$(target_messages_dir_for_pane "$pane"); fi
  for dir in "$target_dir" "$MESSAGES_DIR"; do
    for file in "$dir"/archive/*.tsv; do
      private_record_state "$file" "$dir" "$dir/archive"
      case $? in
        0) row=$(awk -F'\t' -v id="$id" '("x" $5) == ("x" id) && s != "in" { s = $2 } END { print s }' "$file") || missing=2 ;;
        2) missing=2; continue ;;
        *) continue ;;
      esac
      if [ "$row" = in ]; then echo received; return 0; fi
      [ -z "$row" ] || state="${state:-accepted}"
    done
    file=$(queue_file_for "$TARGET_NAME" "$dir")
    private_record_state "$file" "$dir" "$dir/queue"
    case $? in
      0) if awk -F'\t' -v id="$id" '("x" $1) == ("x" id) { f = 1 } END { exit !f }' "$file"; then state="${state:-accepted}"; fi ;;
      2) missing=2 ;;
    esac
    [ "$target_dir" != "$MESSAGES_DIR" ] || break
  done
  [ -n "$state" ] || return "$missing"
  printf '%s\n' "$state"
}

# report_existing <id>: exit with the proven result of an earlier send, if any.
STATE=""
report_existing() {
  STATE=$(receipt "$1")
  case "$STATE" in
    live|submitted|queued|received)
      echo "Already sent to $TARGET_NAME as $1 ($STATE). Not sent again."
      exit 0
      ;;
    unsubmitted|uncertain)
      echo "Unsubmitted or uncertain wake to $TARGET_NAME for $1. Check delivery-status.sh. Not sent again."
      exit 4
      ;;
  esac
}

# unconfirmed [id]: the outcome is unknown, so keep the record and stop.
unconfirmed() {
  local known="no readable receipt"
  [ "$STATE" != accepted ] || known="a durable copy but no recorded result"
  echo "Unconfirmed: a send of this update to $TARGET_NAME${1:+ as $1} has $known. Not sent again. Check delivery-status.sh and reconcile with the recipient."
  exit 5
}

# whole_line <file> <pattern>: sets LINE if the entire file is one matching line.
# The size comes first, so a large file is never read.
whole_line() {
  local size
  LINE=""
  size=$(stat -c '%s' "$1" 2>/dev/null || stat -f '%z' "$1" 2>/dev/null)
  # If the file returns between the two calls, GNU stat -f prints other text.
  [[ "$size" =~ ^[0-9]+$ ]] && [ "$size" -le 64 ] || return 1
  { IFS= read -r LINE < "$1"; } 2>/dev/null && [ "$size" -eq "$(( ${#LINE} + 1 ))" ] && [[ "$LINE" =~ $2 ]]
}

# read_record <file>: sets ID and OWNER if the file is one generated record.
read_record() {
  ID=""; OWNER=""
  whole_line "$1" $'^[a-f0-9]{16}\t[0-9]{1,10}$' || return 1
  ID="${LINE%%$'\t'*}"
  OWNER="${LINE#*$'\t'}"
}

# sweep: remove generated records older than the archive retention, because
# their receipts are gone too. One sweep runs at a time and nothing else deletes
# an old record, so its name cannot be claimed again between check and removal.
# A lock directory that holds anything but a generated pid file is not ours:
# skip the sweep. The library's release removes a whole directory, so this one
# removes its own pid file and then the directory only if it is empty.
sweep() {
  local lock="$DIR/.sweep" hex file
  [ ! -L "$lock" ] || return 0
  mkdir "$lock" 2>/dev/null
  [ -z "$(find "$lock" -mindepth 1 ! -name pid 2>&1)" ] && [ ! -L "$lock/pid" ] || return 0
  if ! _session_chat_claim_lock "$lock"; then
    whole_line "$lock/pid" '^[0-9]{1,10}$' && ! kill -0 "$LINE" 2>/dev/null \
      && _session_chat_reclaim_lock "$lock" "$LINE" || return 0
  fi
  hex=$(printf '[a-f0-9]%.0s' {1..64})
  while IFS= read -r -d '' file; do
    if read_record "$file"; then rm -f "$file"; fi
  done < <(find "$DIR" -maxdepth 1 -type f -links 1 -name "$hex" -mtime +"$(archive_retention_days)" -print0 2>/dev/null)
  if whole_line "$lock/pid" "^$$\$"; then rm -f "$lock/pid"; rmdir "$lock" 2>/dev/null; fi
  return 0
}

RECORD=""
if [ "$KNOWN" -eq 1 ]; then
  if ! ASSIGNMENT=$(assignment); then
    echo "NOTE: cannot read the assignment of task $TASK_ID; sent without a duplicate check." >&2
  else
    DIR="$MESSAGES_DIR/updates"
    [ -L "$DIR" ] || mkdir -m 700 "$DIR" 2>/dev/null || [ -d "$DIR" ] || fail "Could not create $DIR."
    KEY=$(printf '%s\n' "$SENDER" "$TARGET_NAME" "$TASK_ID" "$ASSIGNMENT" "$EVENT" "$EVIDENCE" | file_sha256 /dev/stdin) \
      || fail "Could not compute the update digest."
    RECORD="$DIR/$KEY"
    private_record_state "$RECORD" "$MESSAGES_DIR" "$DIR"
    [ $? -ne 2 ] || unconfirmed
    sweep
    # The exclusive create is the claim. A later caller waits while the first is
    # still sending, and takes over only if that send failed and freed the claim.
    # Every pass reads the record and the receipts again, so a sender that ended
    # after the last read is seen as finished and not as lost.
    waited=0; lost=""
    until ( set -o noclobber; printf '%s\t%s\n' "$MESSAGE_ID" "$$" > "$RECORD" ) 2>/dev/null; do
      ID=""; STATE=""
      if private_record_state "$RECORD" "$MESSAGES_DIR" "$DIR" && read_record "$RECORD"; then report_existing "$ID"; fi
      if { [ -n "$ID" ] && [ "$ID" = "$lost" ]; } || [ "$waited" -ge "$(per_send_budget_ms)" ]; then
        [ -e "$RECORD" ] || [ -L "$RECORD" ] || fail "Could not write an update record in $DIR."
        unconfirmed "$ID"
      fi
      if [ -n "$ID" ] && ! kill -0 "$OWNER" 2>/dev/null; then lost="$ID"; continue; fi
      sleep 0.2
      waited=$((waited + 200))
    done
  fi
fi

send_message "$TARGET_NAME" "$TEXT" "$MESSAGE_ID"
rc=$?
case "$rc" in
  0|3|4)
    report_wake "$rc" "$TARGET_NAME"
    printf ' Message id: %s\n' "$MESSAGE_ID"
    if [ "$rc" = 4 ]; then exit 4; fi
    ;;
  *)
    # send_message printed the reason. It normally fails before anything is
    # queued. Free the claim only when readable receipts confirm that.
    if [ -n "$RECORD" ]; then
      STATE=$(receipt "$MESSAGE_ID")
      [ $? -eq 1 ] || unconfirmed "$MESSAGE_ID"
      rm -f "$RECORD"
    fi
    exit 1
    ;;
esac
