#!/usr/bin/env bash
# Only the originating pane can change delivery decisions. A verified
# recipient may clear a retired sender's wake hold. Nothing sends keys.
set -uo pipefail
source "$(dirname "$0")/lib.sh"

fail() { printf '%s\n' "$*" >&2; exit 1; }
usage() {
  cat <<'USAGE'
delivery-status.sh ID [--history]
delivery-status.sh --list RECIPIENT
delivery-status.sh ID --hold | --release | --supersede REPLACEMENT_ID
delivery-status.sh ID --confirm-received | --confirm-not-received
delivery-status.sh ID --confirm-clear
delivery-status.sh ID --adopt-legacy RECIPIENT
delivery-status.sh ID --hold-legacy RECIPIENT

Hold old work before sending its replacement. Link it only after verifying
the replacement ID. A hold cannot retract a hook that has already emitted.
Before confirming any outcome, reconcile it with the user and recipient.
Confirm clear only after verifying that the composer is empty. Once a sender
retires, the exact recipient can confirm a clear composer. This action sends
nothing and leaves receipt unchanged. Verify legacy origin with the user.
A legacy retirement hold cannot be released or adopted.
USAGE
}

# An explicit override is exclusive. A retired pane need not still exist.
list_queue() {
  local name="$1" dir qf row dirs=("$MESSAGES_DIR")
  validate_label "$name" || return 1
  if [ -z "${SESSION_CHAT_TARGET_MESSAGES_DIR:-}" ]; then
    dirs=("${CLAUDE_HOME:-$HOME/.claude}/messages" "${CODEX_HOME:-$HOME/.codex}/messages")
  fi
  for dir in "${dirs[@]}"; do
    qf=$(queue_file_for "$name" "$dir")
    if private_record_state "$qf" "$dir" "$dir/queue"; then
      while IFS= read -r row; do
        parse_queue_record "$row" && [[ "$QR_ID" =~ ^[a-zA-Z0-9_-]+$ ]] || continue
        if _delivery_read "$dir" "$QR_ID" && [ "$D_TO" = "$name" ]; then
          report "$dir" "$QR_ID"
        else
          printf 'id=%s recipient=%s state=unbound-or-unsafe next=verify-origin-and-reconcile\n' "$QR_ID" "$name"
        fi
      done < "$qf"
    else
      [ "$?" = 1 ] || return 1
    fi
  done
}

instance_state() {
  local pane current
  if [ "$D_TARGET" = unbound ]; then printf 'unbound\n'; return; fi
  pane=${D_TARGET%:*}
  pane=${pane##*:}
  if ! current=$(delivery_identity "$pane" "$D_TO"); then printf 'unknown\n'
  elif [ "$current" = "$D_TARGET" ]; then printf 'matching\n'
  else printf 'changed\n'
  fi
}

# Scheduler records whether the work of its notice is finished.
task_done() {
  [ -n "$D_TASK" ] && [ -n "${SESSION_SCHEDULER_HOME:-}" ] &&
    [ "$(jq -r .status "$SESSION_SCHEDULER_HOME/tasks/$D_TASK.json" 2>/dev/null)" = "done" ]
}

# One word for the progress: queued, received, acknowledged by a correlated
# reply, or completed in Scheduler. Any other word is the state that stopped it.
# A late reply came while the message was on hold or replaced. It acknowledges nothing.
stage() {
  case "$state" in
    pending) echo queued ;;
    emitting) echo uncertain ;;
    received|confirmed)
      if task_done; then echo completed
      elif [[ "$D_REPLY" == reply:* ]]; then echo acknowledged
      else echo received
      fi ;;
    *) printf '%s\n' "$state" ;;
  esac
}

report() {
  local dir="$1" id="$2" now age next wake='' instance state="$D_STATE" D_QUEUE=closed
  now=$(now_ms)
  age=$(( (now - D_CREATED) / 1000 ))
  [ "$age" -ge 0 ] || age=0
  instance=$(instance_state)
  case "$D_STATE" in
    pending|held|emitting) _delivery_queue_state "$dir" "$id" || true ;;
  esac
  case "$D_STATE" in
    pending)
      case "$D_QUEUE" in
        eligible)
          next=wait-for-recipient-hook
          [ "$D_REASON" != quiet ] || next=appears-with-next-message ;;
        deferred) next=wait-for-ready-time ;;
        oversized) state=$D_QUEUE; next=hold-and-reconcile-before-dispatch ;;
        *) state=$D_QUEUE; next=reconcile-with-owner-before-replacement ;;
      esac
      if [ "$instance" != matching ] && [ "$state" = pending ]; then next=verify-recipient-or-hold; fi ;;
    emitting) next=reconcile-with-recipient-before-confirming ;;
    held)
      next=link-verified-replacement
      if [ "$D_QUEUE" = eligible ] && [ "$instance" = matching ]; then next=link-replacement-or-release; fi ;;
    superseded) next=follow-replacement ;;
    received|confirmed) next=check-reply ;;
  esac
  if wake=$(delivery_pending_wake "$D_TO" "$dir" "$D_TARGET"); then
    next=verify-composer-with-owner
  else
    if [ "$?" = 2 ]; then next=inspect-unsafe-wake-state; fi
  fi
  printf 'id=%s stage=%s sender=%s@%s recipient=%s@%s instance=%s age_s=%s transport=%s reason=%s state=%s detail=%s queue=%s reply=%s wake_hold=%s next=%s\n' \
    "$id" "$(stage)" "$D_FROM" "$D_ORIGIN" "$D_TO" "$D_TARGET" "$instance" "$age" "$D_TRANSPORT" "$D_REASON" \
    "$state" "$D_DETAIL" "$D_QUEUE" "$D_REPLY" "${wake:-none}" "$next"
}

# Acknowledged retirement removes exactly one row. Keep its decision and
# original metadata, including the superseding ID, indefinitely. Any error
# leaves the row visible and the terminal decision prevents replay.
retire_row() {
  local qf tmp
  qf=$(queue_file_for "$D_TO" "$DIR")
  _delivery_file "$qf" || return 1
  [ -f "$qf" ] || return 0
  tmp=$(mktemp "$qf.tmp.XXXXXXXX") || return 1
  if awk -F'\t' -v id="$ID" '("x" $1) != ("x" id)' "$qf" > "$tmp" && mv -f "$tmp" "$qf"; then
    return 0
  fi
  rm -f "$tmp"
  return 1
}

# Legacy rows have only a sender name. The user must reconcile the origin
# first. A retirement hold never resolves a live recipient by that name.
legacy() {
  local name="$1" pane target=unbound dir found='' dirs=("$MESSAGES_DIR")
  validate_label "$name" || return 1
  if [ -z "${SESSION_CHAT_TARGET_MESSAGES_DIR:-}" ]; then
    dirs=("${CLAUDE_HOME:-$HOME/.claude}/messages" "${CODEX_HOME:-$HOME/.codex}/messages")
  fi
  for dir in "${dirs[@]}"; do
    if _delivery_queue_row "$dir" "$name" "$ID"; then
      [ -z "$found" ] || [ "$found" = "$dir" ] || return 1
      found=$dir
    else
      [ "$?" = 1 ] || return 1
    fi
  done
  [ -n "$found" ] || return 1
  DIR=$found
  if [ "$ACTION" = --adopt-legacy ]; then
    pane=$(resolve_pane "$name") && target=$(delivery_identity "$pane" "$name") &&
      [ "$(target_messages_dir_for_pane "$pane")" = "$DIR" ] || return 1
  fi
  _delivery_lock "$DIR" "$name" || return 1
  trap _delivery_unlock EXIT
  if delivery_locate "$ID" >/dev/null; then return 1; else [ "$?" = 1 ] || return 1; fi
  _delivery_queue_row "$DIR" "$name" "$ID" &&
    [ "$QR_FROM" = "$OWNER" ] && [[ "$QR_TYPE" =~ ^(send|dispatch)$ ]] || return 1
  _delivery_create "$DIR" "$ID" "$name" "$target" "$OWNER" "$ORIGIN" "$QR_TYPE" || return 1
  if [ "$target" = unbound ]; then _delivery_event "$DIR" "$ID" held "$ORIGIN"
  else _delivery_event "$DIR" "$ID" adopted "$ORIGIN"
  fi
}

# Lock both recipients in a consistent order. Re-read both decisions under
# lock so a simultaneous hold or claim cannot invalidate a replacement.
lock_pair() {
  local dir="$1" to="$2" other_dir="$3" other_to="$4" first second
  first=$(queue_lock_path "$to" "$dir") || return 1
  second=$(queue_lock_path "$other_to" "$other_dir") || return 1
  if [[ "$first" > "$second" ]]; then
    dir="$3" to="$4" other_dir="$1" other_to="$2"
  fi
  _delivery_lock "$dir" "$to" || return 1
  FIRST_LOCK=$D_LOCK
  trap '_session_chat_release_lock "$FIRST_LOCK"' EXIT
  if [ "$first" != "$second" ]; then
    _delivery_lock "$other_dir" "$other_to" || return 1
    trap '_delivery_unlock; _session_chat_release_lock "$FIRST_LOCK"' EXIT
  fi
}

replacement_valid() {
  _delivery_read "$1" "$2" && [ "$D_TO" = "$3" ] &&
    [ "$D_FROM" = "$OWNER" ] && [ "$D_ORIGIN" = "$ORIGIN" ] || return 1
  case "$D_STATE" in
    received|confirmed) return 0 ;;
    pending) [ "$(instance_state)" = matching ] && _delivery_queue_state "$1" "$2" ;;
    *) return 1 ;;
  esac
}

# A failed lookup or changed name is not evidence of retirement. Require
# an intact snapshot on the original server containing the recipient pane
# and no sender pane, even if it has since moved or been renamed.
sender_retired() {
  local origin_pane="${D_ORIGIN%:*}" server="${D_ORIGIN%%:*}" rows line found=0
  origin_pane="${origin_pane##*:}"
  [ "${D_TARGET%%:*}" = "$server" ] || return 1
  rows=$(tmux list-panes -a -F '#{pid} #{pane_id}' 2>/dev/null) || return 1
  while IFS= read -r line; do
    [[ "$line" =~ ^[0-9]+\ %[0-9]+$ && "${line%% *}" = "$server" ]] || return 1
    [ "${line#* }" != "$origin_pane" ] || return 1
    [ "${line#* }" != "$PANE" ] || found=1
  done <<< "$rows"
  [ "$found" = 1 ]
}

recipient_clear() {
  local layout
  [ "$D_TO" = "$OWNER" ] && [ "$D_TARGET" = "$ORIGIN" ] &&
    [ "$(delivery_pending_wake "$D_TO" "$DIR" "$D_TARGET")" = "$ID" ] &&
    sender_retired || return 1
  wake_frame "$PANE" "$D_TO" "$D_TARGET" "[chat:$ID]"
  # A busy turn can have a verified empty composer. This read-only
  # observation is sufficient for reconciliation but never permits keys.
  [ "$FRAME_EMPTY" = 1 ] || return 1
  layout=$FRAME_LAYOUT
  sleep 0.1
  wake_frame "$PANE" "$D_TO" "$D_TARGET" "[chat:$ID]"
  [ "$FRAME_EMPTY" = 1 ] && [ "$FRAME_LAYOUT" = "$layout" ] &&
    _delivery_clear "$DIR" "$ID" recipient
}

update() {
  local to="$D_TO" replacement="${1:-}" newdir="$DIR" newto="$D_TO"
  if [ "$ACTION" = --supersede ]; then
    [ "$replacement" != "$ID" ] && newdir=$(delivery_locate "$replacement") &&
      _delivery_read "$newdir" "$replacement" || return 1
    newto=$D_TO
  fi
  lock_pair "$DIR" "$to" "$newdir" "$newto" || return 1
  _delivery_read "$DIR" "$ID" && [ "$D_TO" = "$to" ] || return 1
  if [ "$D_FROM" != "$OWNER" ] || [ "$D_ORIGIN" != "$ORIGIN" ]; then
    [ "$ACTION" = --confirm-clear ] && recipient_clear
    return $?
  fi
  case "$ACTION:$D_STATE" in
    --hold:pending) _delivery_event "$DIR" "$ID" held "$ORIGIN" ;;
    --release:held)
      [ "$(instance_state)" = matching ] && _delivery_queue_state "$DIR" "$ID" &&
        _delivery_event "$DIR" "$ID" pending "$ORIGIN" ;;
    --supersede:held)
      # The replacement can be in the other runtime and routed to another
      # independent worker. It still needs the same verified owner.
      ( replacement_valid "$newdir" "$replacement" "$newto" ) &&
        _delivery_event "$DIR" "$ID" superseded "$replacement" && retire_row ;;
    --confirm-clear:*) _delivery_clear "$DIR" "$ID" owner ;;
    --confirm-received:emitting|--confirm-not-received:emitting)
      [[ "$D_DETAIL" =~ ^[0-9]+$ ]] && ! kill -0 "$D_DETAIL" 2>/dev/null || return 1
      if [ "$ACTION" = --confirm-received ]; then
        _delivery_event "$DIR" "$ID" confirmed "$ORIGIN" && retire_row
      else
        [ "$D_REPLY" = none ] && _delivery_event "$DIR" "$ID" pending "$ORIGIN"
      fi ;;
    *) return 1 ;;
  esac
}

ID="${1:-}"
ACTION="${2:-}"
case "$ID" in
  --help|-h) usage; exit 0 ;;
  --list) [ "$#" = 2 ] && list_queue "$ACTION" || fail 'Cannot inspect that queue.'; exit 0 ;;
esac
[[ "$ID" =~ ^[a-zA-Z0-9_-]+$ ]] || { usage >&2; exit 2; }
case "$ACTION" in
  --adopt-legacy|--hold-legacy|--supersede) [ "$#" = 3 ] || { usage >&2; exit 2; } ;;
  '') [ "$#" = 1 ] || exit 2 ;;
  *) [ "$#" = 2 ] || { usage >&2; exit 2; } ;;
esac
if [ -n "$ACTION" ] && [ "$ACTION" != --history ]; then
  ACTOR=$(get_my_name --with-id) || exit 1
  IFS=$'\t' read -r OWNER PANE <<< "$ACTOR"
  ORIGIN=$(delivery_identity "$PANE" "$OWNER") || fail 'Cannot verify the calling pane.'
fi
if [ "$ACTION" = --adopt-legacy ] || [ "$ACTION" = --hold-legacy ]; then
  legacy "$3" || fail 'Cannot manage this legacy row. Verify its owner, unique ID and recipient.'
else
  DIR=$(delivery_locate "$ID") && _delivery_read "$DIR" "$ID" ||
    fail 'Missing, ambiguous or unsafe delivery. Check --list RECIPIENT for older queues.'
  if [ -n "$ACTION" ] && [ "$ACTION" != --history ]; then
    update "${3:-}" || fail 'Cannot apply this transition. Verify the original sender and current delivery history.'
  fi
fi
_delivery_read "$DIR" "$ID" || fail 'Cannot verify delivery state.'
report "$DIR" "$ID"
if [ "$ACTION" = --history ]; then cat "$DIR/deliveries/$ID"; fi
