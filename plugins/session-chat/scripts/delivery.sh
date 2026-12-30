#!/usr/bin/env bash
# Sourced by lib.sh. A new message has one durable inbox row. A wakeup
# contains only its ID. Every state change uses the recipient's queue lock.
# The delivery file survives removal of the inbox row and recent-ID expiry.
#
# Header: recipient, instance, sender, instance, type, created_ms, initial state.
# Only a legacy hold may have an unbound recipient. It can never be released.
# Events: time_ms, event, detail. No payloads in this ledger. A torn event
# prevents further claims, including on restart. Two events give the class of a
# message: "blocked quiet" and "adopted task:ID:STATE[:COUNT]" for a Scheduler notice.

# The sending helper sets the class of its message. An inherited variable never
# does, because it would also change every later message.
DELIVERY_QUIET=0 DELIVERY_NOTICE=""
delivery_quiet() { DELIVERY_QUIET=1; }

# delivery_notice <reply-id> <file or text>: Scheduler passes "MARK FILE" or
# "MARK TEXT" in SESSION_CHAT_TASK_NOTICE. Accept the mark only for that same file
# or text, and never for a reply. No child process inherits it.
delivery_notice() {
  local mark="${SESSION_CHAT_TASK_NOTICE:-}"
  unset SESSION_CHAT_TASK_NOTICE
  if [ -z "$1" ] && [[ "$mark" == *" $2" ]] && [[ "${mark%" $2"}" =~ ^[a-zA-Z0-9_.:-]+$ ]]; then DELIVERY_NOTICE=${mark%" $2"}; fi
}

delivery_identity() {
  local pane="$1" name="$2" line server created actual pid label
  line=$(tmux display-message -p -t "$pane" '#{pid} #{session_created} #{pane_id} #{pane_pid} #{@name}' 2>/dev/null) || return 1
  read -r server created actual pid label <<< "$line"
  [[ "$line" == "$server $created $actual $pid $label" && "$label" == "$name" &&
     "$actual" == "$pane" && "$pane" =~ ^%[0-9]+$ && "$server" =~ ^[0-9]+$ &&
     "$created" =~ ^[0-9]+$ && "$pid" =~ ^[0-9]+$ ]] || return 1
  printf '%s:%s:%s:%s\n' "$server" "$created" "$pane" "$pid"
}

# delivery_main_agent <pane>: an agent can start another agent as a command. That
# one shares the pane but not the conversation, so its hooks must not read the
# inbox. The main agent runs a hook before its first command and records its
# process on the pane. Fail below that process. Set AGENT_PID.
delivery_main_agent() {
  local pane="$1" top main pid
  read -r top main <<< "$(tmux display-message -p -t "$pane" '#{pane_pid} #{@session_chat_agent}' 2>/dev/null)"
  AGENT_PID=$PPID
  # The provider can run a hook through shells.
  while [ "$AGENT_PID" != "$top" ]; do
    case "$(ps -o comm= -p "$AGENT_PID" 2>/dev/null)" in
      *sh) AGENT_PID=$(ps -o ppid= -p "$AGENT_PID" 2>/dev/null | tr -d ' ') ;;
      '') return 0 ;;  # An unknown process never holds a message back.
      *) break ;;
    esac
  done
  [ "$main" != "$AGENT_PID" ] || return 0
  pid=$AGENT_PID
  while [ -n "$main" ] && [[ "$pid" =~ ^[0-9]+$ ]] && [ "$pid" -gt 1 ] && [ "$pid" != "$top" ]; do
    pid=$(ps -o ppid= -p "$pid" 2>/dev/null | tr -d ' ')
    [ "$pid" != "$main" ] || return 1
  done
  tmux set-option -p -t "$pane" @session_chat_agent "$AGENT_PID" 2>/dev/null || true
}

# Use the provider's existing path checks, including nested directories.
_delivery_dir() {
  if declare -F safe_messages_subdir >/dev/null; then
    safe_messages_subdir "$1" create
  else
    _require_private_message_dir "$1"
  fi
}

_delivery_file() {
  if declare -F safe_messages_file >/dev/null; then
    safe_messages_file "$1"
  else
    _require_private_message_file_or_absent "$1"
  fi
}

_delivery_lock() {
  local dir="$1" name="$2"
  validate_label "$name" >/dev/null 2>&1 || return 1
  ensure_messages_dir "$dir" && _delivery_dir "$dir/deliveries" &&
    _delivery_dir "$dir/queue" && _delivery_dir "$dir/queue/.locks" || return 1
  D_LOCK=$(queue_lock_path "$name" "$dir") || return 1
  if declare -F acquire_lock >/dev/null; then
    acquire_lock "queue:$name" "$D_LOCK"
  else
    acquire_send_lock "$D_LOCK" "queue:$name"
  fi
}

_delivery_unlock() {
  _session_chat_release_lock "$D_LOCK" || true
}

# shellcheck disable=SC2034  # Also consumed by delivery-status.sh
_delivery_read() {
  local dir="$1" id="$2" file="$1/deliveries/$2" event detail when extra
  local identity='^[0-9]+:[0-9]+:%[0-9]+:[0-9]+$'
  [[ "$id" =~ ^[a-zA-Z0-9_-]+$ ]] || return 1
  private_record_state "$file" "$dir" "$dir/deliveries" || return 1
  D_TRANSPORT=queued D_REASON=none D_DETAIL=none D_REPLY=none D_TASK="" D_WAS="" D_COUNT=""
  {
    IFS=$'\t' read -r D_TO D_TARGET D_FROM D_ORIGIN D_KIND D_CREATED D_STATE extra || return 1
    [[ "$D_TO" =~ ^[a-zA-Z0-9_-]+$ && "$D_FROM" =~ ^[a-zA-Z0-9_-]+$ &&
       "$D_ORIGIN" =~ $identity && "$D_KIND" =~ ^(send|dispatch)$ &&
       "$D_CREATED" =~ ^[0-9]+$ && -z "$extra" &&
       ( ( "$D_TARGET" =~ $identity && "$D_STATE" == pending ) ||
         ( "$D_TARGET" == unbound && "$D_STATE" == held ) ) ]] || return 1
    while IFS=$'\t' read -r when event detail extra; do
      [[ "$when" =~ ^[0-9]+$ && "$detail" =~ ^[a-zA-Z0-9_:%.-]+$ && -z "$extra" ]] || return 1
      case "$event" in
        staged|submitted|blocked|uncertain) D_TRANSPORT=$event D_REASON=$detail ;;
        emitting|received|held|pending|confirmed|superseded) D_STATE=$event D_DETAIL=$detail ;;
        reply|late-reply) D_REPLY="$event:$detail" ;;
        adopted)
          if [[ "$detail" =~ ^task:([a-zA-Z0-9][a-zA-Z0-9_.-]*):(assigned|review|done|blocked)(:([0-9]+))?$ ]]; then
            D_TASK=${BASH_REMATCH[1]} D_WAS=${BASH_REMATCH[2]} D_COUNT=${BASH_REMATCH[4]}
          fi ;;
        clear) ;;
        *) return 1 ;;
      esac
    done
    [ -z "$when$event$detail$extra" ] &&
      [[ "$D_TARGET" != unbound || "$D_STATE" =~ ^(held|superseded)$ ]]
  } < "$file"
}

_delivery_event() {
  [[ "$4" =~ ^[a-zA-Z0-9_:%.-]+$ ]] || return 1
  printf '%s\t%s\t%s\n' "$(now_ms)" "$3" "$4" >> "$1/deliveries/$2"
}

_delivery_create() {
  local initial=pending
  [ "$4" != unbound ] || initial=held
  ( set -o noclobber
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$3" "$4" "$5" "$6" "$7" "$(now_ms)" "$initial" > "$1/deliveries/$2"
  ) 2>/dev/null
}

# Leave room for two sender labels, the reply hint, framing and Stop
# guidance. Both receivers can fall back to a byte-based 10k output cap.
delivery_send_fits() {
  local LC_ALL=C
  [ "${#1}" -le 9000 ] && [ "$((${#1} + 2 * ${#2}))" -le 9400 ]
}

# Publish the identity before making a complete row visible. An interrupted
# write cannot leave a partial payload that a future hook might deliver.
delivery_enqueue() {
  local to="$1" id="$2" kind="$3" from="$4" payload="$5" dir="$6" target="$7" origin qf tmp rc=1
  [[ "$id" =~ ^[a-f0-9]{8,16}$ && "$kind" =~ ^(send|dispatch)$ &&
     "$payload" != *$'\n'* && "$payload" != *$'\r'* ]] || return 1
  [ "$kind" != send ] || delivery_send_fits "$payload" "$from" || return 1
  origin=$(delivery_identity "$8" "$from") || return 1
  _delivery_lock "$dir" "$to" || return 1
  qf=$(queue_file_for "$to" "$dir")
  if _delivery_file "$qf" && tmp=$(mktemp "$qf.tmp.XXXXXXXX") &&
     { [ ! -f "$qf" ] || cat "$qf" > "$tmp"; } &&
     ! grep -q "^$id"$'\t' "$tmp" &&
     emit_queue_record "$id" "$kind" "$from" "$(now_ms)" "$(queue_priority_value)" "$(queue_expires_at_ms)" "$payload" >> "$tmp" &&
     _delivery_create "$dir" "$id" "$to" "$target" "$from" "$origin" "$kind" &&
     { [ "$DELIVERY_QUIET" != 1 ] || _delivery_event "$dir" "$id" blocked quiet; } &&
     { [ -z "$DELIVERY_NOTICE" ] || _delivery_event "$dir" "$id" adopted "task:$DELIVERY_NOTICE"; } &&
     mv -f "$tmp" "$qf"; then
    rc=0
  fi
  [ -z "${tmp:-}" ] || rm -f "$tmp"
  _delivery_unlock
  return "$rc"
}

# A lost acknowledgement after paste must not let another sender append
# to an input line which has not yet repainted. A Stop receipt alone does
# not establish that the staged wakeup left the composer.
delivery_pending_wake() {
  local file="$2/deliveries/.wake-$1-$3" id pid
  private_record_state "$file" "$2" "$2/deliveries" || return $?
  read -r id pid < "$file" && [[ "$id" =~ ^[a-f0-9]{8,16}$ && "$pid" =~ ^[0-9]+$ ]] || return 2
  printf '%s\n' "$id"
}

_delivery_clear() {
  local file="$1/deliveries/.wake-$D_TO-$D_TARGET" id pid
  _delivery_file "$file" && [ -f "$file" ] &&
    read -r id pid < "$file" && [ "$id" = "$2" ] || return 1
  if [ "$3" = owner ] || [ "$3" = recipient ]; then
    [[ "$pid" =~ ^[0-9]+$ ]] && ! kill -0 "$pid" 2>/dev/null || return 1
  fi
  _delivery_event "$1" "$2" clear "$3" && rm -f "$file"
}

delivery_record() {
  local to="$1" id="$2" dir="$3" phase="$4" why="$5" rc=1
  [[ "$phase" =~ ^(blocked|staged|uncertain|submitted)$ ]] || return 1
  _delivery_lock "$dir" "$to" || return 1
  if _delivery_read "$dir" "$id" && [ "$D_TO" = "$to" ]; then
    if [ "$why" = preparing ]; then
      # Exclusive even across senders with different per-process TMPDIRs.
      if [ "$D_STATE" = pending ] && (set -o noclobber; printf '%s %s\n' "$id" "$$" > "$dir/deliveries/.wake-$to-$D_TARGET") 2>/dev/null; then
        _delivery_event "$dir" "$id" "$phase" "$why" && rc=0
      fi
    elif [ "$D_REASON" = prompt ]; then
      rc=0
    elif _delivery_event "$dir" "$id" "$phase" "$why"; then
      rc=0
      if [ "$phase" = blocked ] && [ "$D_REASON" = preparing ]; then _delivery_clear "$dir" "$id" blocked || true; fi
      if [ "$phase" = submitted ]; then _delivery_clear "$dir" "$id" transcript || true; fi
    fi
  fi
  _delivery_unlock
  return "$rc"
}

delivery_wake_prompt() {
  local id="$1" to="$2" target="$3"
  _delivery_lock "$MESSAGES_DIR" "$to" || return 1
  if _delivery_read "$MESSAGES_DIR" "$id" && [ "$D_TO" = "$to" ] && [ "$D_TARGET" = "$target" ] &&
     _delivery_event "$MESSAGES_DIR" "$id" submitted prompt; then
    _delivery_clear "$MESSAGES_DIR" "$id" prompt || true
  fi
  _delivery_unlock
}

# Legacy live headers cannot stand in for a managed ID or an unbound row.
delivery_legacy_live() {
  local qf
  [ ! -e "$MESSAGES_DIR/deliveries/$2" ] && [ ! -L "$MESSAGES_DIR/deliveries/$2" ] || return 1
  qf=$(queue_file_for "$1")
  [ -f "$qf" ] || return 0
  private_record_state "$qf" "$MESSAGES_DIR" "$MESSAGES_DIR/queue" || return 1
  awk -F'\t' -v id="$2" '("x" $1) == ("x" id) {found=1} END {exit found}' "$qf"
}

# Look up exactly one row. Distinguish absence from unsafe or ambiguous
# input. The row stays private, including when status is inspected.
_delivery_queue_row() {
  local dir="$1" name="$2" id="$3" qf row
  qf=$(queue_file_for "$name" "$dir") || return 2
  private_record_state "$qf" "$dir" "$dir/queue" || return $?
  row=$(awk -F'\t' -v id="$id" '("x" $1) == ("x" id) {if (++n > 1) exit 2; print}' "$qf") || return 2
  [ -n "$row" ] || return 1
  parse_queue_record "$row" && [ "$QR_ID" = "$id" ] || return 2
}

# Older senders could append a slash to an already slash-terminated
# mailbox. Ignore only redundant separators before the filename.
_delivery_direct_child() {
  local parent="${2%/*}"
  [ "$parent" != "$2" ] || return 1
  while [[ "$parent" = */ && "$parent" != / ]]; do parent=${parent%/}; done
  [ "$parent" = "$1" ]
}

# Mirror the hook's direct-child, filename, ownership and mode checks.
# Never repair permissions on a dispatch body when inspecting a status.
_delivery_dispatch_safe() {
  local dir="$1" id="$2" file="$3" base="${3##*/}" info
  [[ "$base" = *.md && "$file" != *..* ]] && _delivery_direct_child "$dir" "$file" || return 1
  if [[ "$base" =~ ^[0-9]+-[0-9]+-[a-f0-9]{8,16}- ]]; then
    [ "${base#*-*-}" = "$id-$D_FROM-to-$D_TO.md" ] || return 1
  elif [[ "$base" = *-to-* ]]; then
    [ "${base#*-}" = "$D_FROM-to-$D_TO.md" ] || return 1
  fi
  [ -f "$file" ] && [ ! -L "$file" ] && [ -O "$file" ] && [ -r "$file" ] || return 1
  info=$(stat -c '%a %h' "$file" 2>/dev/null || stat -f '%Lp %l' "$file" 2>/dev/null) || return 1
  [[ "$info" =~ ^[0-7]00\ 1$ ]]
}

# A durable header alone doesn't make a request deliverable. Recheck
# after taking the queue lock, including when time passed since selection.
# shellcheck disable=SC2034  # D_QUEUE is read by delivery-status.sh
_delivery_queue_state() {
  local dir="$1" id="$2" now
  D_QUEUE=unsafe-row
  if _delivery_queue_row "$dir" "$D_TO" "$id"; then
    [ "$QR_TYPE" = "$D_KIND" ] && [ "$QR_FROM" = "$D_FROM" ] && [ -n "$QR_PAYLOAD" ] || return 1
  else
    [ "$?" != 1 ] || D_QUEUE=missing-row
    return 1
  fi
  now=$(now_ms)
  if [ "$QR_EXPIRES" -gt 0 ] && [ "$QR_EXPIRES" -le "$now" ]; then
    D_QUEUE=expired
    return 1
  fi
  if [ "$D_KIND" = send ] && ! delivery_send_fits "$QR_PAYLOAD" "$D_FROM"; then
    D_QUEUE=oversized
    return 1
  fi
  if [ "$D_KIND" = dispatch ] && ! _delivery_dispatch_safe "$dir" "$id" "$QR_PAYLOAD"; then
    D_QUEUE=unsafe-dispatch
    if _delivery_direct_child "$dir" "$QR_PAYLOAD" && [[ ! -e "$QR_PAYLOAD" && ! -L "$QR_PAYLOAD" ]]; then
      D_QUEUE=missing-dispatch
    fi
    return 1
  fi
  if [ "$QR_READY" -gt "$now" ]; then
    D_QUEUE=deferred
    return 1
  fi
  D_QUEUE=eligible
}

# Cleanup must not remove a body still referenced by a mailbox, including
# a pre-binding row or one held over expiry. Index basenames rather than
# paths since provider roots can be different names for the same directory.
delivery_cleanup_snapshot() {
  local dir="$1" qf row
  D_CLEAN_KEEP=$'\n'
  if [ -e "$dir/queue" ] || [ -L "$dir/queue" ]; then
    _delivery_dir "$dir/queue" || return 1
    for qf in "$dir"/queue/*.tsv; do
      [ -e "$qf" ] || [ -L "$qf" ] || continue
      private_record_state "$qf" "$dir" "$dir/queue" || return 1
      while IFS= read -r row || [ -n "$row" ]; do
        parse_queue_record "$row" && [ "$QR_TYPE" = dispatch ] || continue
        D_CLEAN_KEEP="${D_CLEAN_KEEP}${QR_PAYLOAD##*/}"$'\n'
      done < "$qf" || return 1
    done
  fi
}

# Also withhold unresolved managed bodies whose row is already missing.
# A damaged ledger cannot establish that the file is safe to remove.
delivery_cleanup_eligible() {
  local dir="$1" base="${2##*/}" id
  case "$D_CLEAN_KEEP" in *$'\n'"$base"$'\n'*) return 1 ;; esac
  [[ "$base" =~ ^[0-9]+-[0-9]+-([a-f0-9]{8,16})- ]] || return 0
  id=${BASH_REMATCH[1]}
  if private_record_state "$dir/deliveries/$id" "$dir" "$dir/deliveries"; then
    _delivery_read "$dir" "$id" && [[ "$D_STATE" =~ ^(received|confirmed|superseded)$ ]]
  else
    [ "$?" = 1 ]
  fi
}

# _delivery_moved_on <recipient>: a task can move on while its notice waits. Read
# lines of MESSAGE:task:ID:STATE[:COUNT]. If the task did, print the message, a tab
# and the task with its state. One jq process checks all lines, because an inbox
# can hold very many notices. It gets each task before the notices of that task, so
# a missing or damaged task affects no other one. Bash reads the tasks, because it
# finds a NUL byte, which some awks take for the end of a line. The text must stay
# as it is, or a damaged task could become valid. The separator is never valid JSON.
#
# Only the mark of Scheduler makes a message a notice. Scheduler records a state
# before it sends the notice, and the mark counts how often the ledger had recorded
# that state. It records an assignment after sending it, together with the message
# ID. So an assignment stays current until the ledger names its message. The
# contract engine records everything first. Every notice stays current for the
# agent that has the task.
_delivery_moved_on() {
  [ -n "${SESSION_SCHEDULER_HOME:-}" ] && command -v jq >/dev/null 2>&1 || return 0
  awk -F: '
    !/\t/ && NF > 3 { notices[$3] = notices[$3] $0 "\n" }
    END { for (task in notices) printf "task\t%s\n%s", task, notices[task] }' 2>/dev/null | {
    # Read bytes. A damaged character must not take the NUL byte behind it.
    LC_ALL=C
    while IFS= read -r line; do
      if [[ "$line" == task$'\t'* ]]; then
        text=""
        # This succeeds only at a NUL byte. The end of the file is a failure.
        IFS= read -r -d '' text < "$SESSION_SCHEDULER_HOME/tasks/${line#*$'\t'}.json" && text=""
        [[ "$text" != *$'\036'* ]] || text=""
        line=task$'\t'$text
      fi
      printf '%s\036' "$line"
    done
  } 2>/dev/null | jq -Rsr --arg me "$1" '
    foreach split("\u001e")[:-1][] as $line (null;
      if $line | startswith("task\t") then $line[5:] | fromjson? // null else . end;
      ( select($line | startswith("task\t") | not)
        | ($line / ":") as [$message, $kind, $id, $was, $known]
        | select(.id == $id) | .status as $now | .assignee as $owner
        | select(($now == "assigned" and $owner == $me) | not)
        | select(if $was == "assigned" then has("contract") or any(.history[]?; .message == $message)
            else $now != $was or ($known != null and ([.history[]? | select(.event == $was)] | length) > ($known | tonumber)) end)
        | [$message, "\($id) is now " + (if $now == "assigned" then "assigned to \($owner)" elif $now == "review" then "in review" else $now end)]
        | @tsv )?)
  ' 2>/dev/null
}

# delivery_outdated <message-id>: print the task and its state if the task of the
# record that _delivery_read just read has moved on.
delivery_outdated() {
  local past
  [ -n "$D_TASK" ] || return 1
  past=$(printf '%s\n' "$1:task:$D_TASK:$D_WAS${D_COUNT:+:$D_COUNT}" | _delivery_moved_on "$D_TO")
  past=${past#"$1"$'\t'}
  [[ "$past" =~ ^[a-zA-Z0-9_.:\ -]+$ ]] && printf '%s\n' "$past"
}

# The full check of a row starts many processes. So first read all records in one
# pass, and keep the rows that wait for this instance. Print the rank and the place
# before each. Rank 0 can need action. Rank 1 is quiet and comes last. For a notice
# of rank 0, also print a line for _delivery_moved_on. It has no tab, and each row
# has. This only sorts and skips.
_delivery_waiting() {
  D_RECORDS="$MESSAGES_DIR/deliveries/" D_INSTANCE="$1" awk -F'\t' '
    $1 ~ /^[a-zA-Z0-9_-]+$/ {
      file = ENVIRON["D_RECORDS"] $1; state = reason = mark = ""
      while ((getline line < file) > 0) {
        split(line, field, /\t+/)
        if (state == "") {
          if (field[2] != ENVIRON["D_INSTANCE"]) break
          state = field[7]
        }
        else if (field[2] ~ /^(emitting|received|held|pending|confirmed|superseded)$/) state = field[2]
        else if (field[2] ~ /^(staged|submitted|blocked|uncertain)$/) reason = field[3]
        else if (field[2] == "adopted" &&
                 field[3] ~ /^task:[a-zA-Z0-9][a-zA-Z0-9_.-]*:(assigned|review|done|blocked)(:[0-9]+)?$/) mark = field[3]
      }
      close(file)
      if (state != "pending") next
      if (reason == "quiet") quiet[++q] = "1\t" NR "\t" $0
      else {
        active[++a] = "0\t" NR "\t" $0
        if (mark != "") print $1 ":" mark
      }
    }
    END {
      for (i = 1; i <= a; i++) print active[i]
      for (i = 1; i <= q; i++) print quiet[i]
    }' 2>/dev/null
}

# Give outdated notices rank 2 and put them last, so that a reader can stop before
# them. The inbox reader has ended by then, so it no longer holds the lock.
_delivery_ranked() {
  local rows
  rows=$(if declare -F peek_inbox >/dev/null; then
    peek_inbox "" "$1"
  else
    inbox_candidates "" "$1"
  fi | _delivery_waiting "$2")
  { printf '%s\n' "$rows" | _delivery_moved_on "$1"; printf '%s\n' "$rows"; } 2>/dev/null | awk -F'\t' '
    NF == 2 && $2 ~ /^[a-zA-Z0-9_.: -]+$/ { past[$1] }
    NF > 2 {
      if ($1 == 0 && ($3 in past)) { sub(/^0/, "2"); later[++n] = $0 }
      else print
    }
    END { for (i = 1; i <= n; i++) print later[i] }' 2>/dev/null
}

# Print rank, place, ID, type, sender, class and payload. Only the class "now" may
# wake an agent or continue its turn. "quiet" is the choice of the sender. "past"
# names the new state of a task that moved on. The rank only sorts. The class comes
# from the full check, because the task or the row can change after the sort.
delivery_candidates() {
  local recipient="$1" instance="$2" rank place id type from payload class past seen=""
  [ -n "$instance" ] || return 0
  _delivery_ranked "$recipient" "$instance" | while IFS=$'\t' read -r rank place id type from payload; do
    case " $seen " in *" $id "*) continue ;; esac
    _delivery_read "$MESSAGES_DIR" "$id" &&
      [ "$D_TO" = "$recipient" ] && [ "$D_TARGET" = "$instance" ] &&
      [ "$D_STATE" = pending ] && [ "$D_FROM" = "$from" ] && [ "$D_KIND" = "$type" ] || continue
    # Do not let ambiguous or otherwise blocked rows consume a batch or
    # prevent a separate, healthy ID from reaching this hook.
    _delivery_queue_state "$MESSAGES_DIR" "$id" && [ "$QR_PAYLOAD" = "$payload" ] || continue
    if [ "$type" = dispatch ]; then
      trusted_message_file "$payload" "$from" "$id" || continue
    fi
    seen="$seen $id"
    class=now
    [ "$D_REASON" != quiet ] || class=quiet
    if [ -n "$D_TASK" ] && past=$(delivery_outdated "$id"); then class="past $past"; fi
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$rank" "$place" "$id" "$type" "$from" "$class" "$payload" 2>/dev/null || break
  done
}

# Only one hook may reserve a given ID. On a crash after reservation,
# including after writing stdout but before committing receipt, leave the
# row held for explicit reconciliation. Never replay based on a timer.
# Return 2 only for a stale selection, before any reservation attempt.
delivery_transition() {
  local name="$1" pane="$2" identity="$3" ids="$4" phase="$5" id rc=0
  [ -n "${ids// /}" ] || return 0
  _delivery_lock "$MESSAGES_DIR" "$name" || return 1
  if [ "$(delivery_identity "$pane" "$name")" != "$identity" ]; then rc=1; fi
  for id in $ids; do
    if ! _delivery_read "$MESSAGES_DIR" "$id" || [ "$D_TO" != "$name" ] || [ "$D_TARGET" != "$identity" ]; then
      rc=1; break
    fi
    case "$phase:$D_STATE" in
      emitting:pending) _delivery_queue_state "$MESSAGES_DIR" "$id" || { rc=2; break; } ;;
      emitting:*) rc=2; break ;;
      received:emitting) [ "$D_DETAIL" = "$$" ] || rc=1 ;;
      *) rc=1; break ;;
    esac
  done
  if [ "$rc" = 0 ]; then
    for id in $ids; do
      _delivery_event "$MESSAGES_DIR" "$id" "$phase" "$$" || { rc=1; break; }
    done
  fi
  _delivery_unlock
  return "$rc"
}

# A pinned mailbox is exclusive. Otherwise the request can live in the
# provider-specific mailbox while its reply lives in the other provider's.
delivery_locate() {
  local id="$1" dir found="" dirs=("$MESSAGES_DIR")
  [[ "$id" =~ ^[a-zA-Z0-9_-]+$ ]] || return 2
  if [ -z "${SESSION_CHAT_TARGET_MESSAGES_DIR:-}" ]; then
    dirs=("${CLAUDE_HOME:-$HOME/.claude}/messages" "${CODEX_HOME:-$HOME/.codex}/messages")
  fi
  for dir in "${dirs[@]}"; do
    if private_record_state "$dir/deliveries/$id" "$dir" "$dir/deliveries"; then
      [ -z "$found" ] || [ "$dir" = "$found" ] || return 2
      found="$dir"
    else
      [ "$?" = 1 ] || return 2
    fi
  done
  [ -n "$found" ] || return 1
  printf '%s\n' "$found"
}

# Check the direction and both pane instances, not just the [re:] token.
# A stale reply is historical evidence only, never a current confirmation.
delivery_accept_reply() {
  local from="$1" body="$2" recipient="$3" id="$4" kind="$5"
  local bytes size truncated=0 dir request origin target rc=1
  if [ "$kind" = dispatch ]; then
    bytes=$(normalize_positive_int "${SESSION_CHAT_REPLY_SCAN_BYTES:-4096}" 4096)
    size=$(wc -c < "$body" | tr -d ' ') || return 1
    [ "$size" -gt "$bytes" ] && truncated=1
    body=$(head -c "$bytes" "$body") || return 1
  fi
  parse_reply_envelope "$body" "$truncated" && [ -n "$ENV_RE" ] || return 1
  request="$ENV_RE"
  # Only an absent request may use the legacy correlation rules.
  dir=$(delivery_locate "$request") || { [ "$?" = 1 ]; return $?; }
  _delivery_read "$MESSAGES_DIR" "$id" && [ "$D_STATE" = received ] || return 1
  origin=$D_ORIGIN target=$D_TARGET
  _delivery_lock "$dir" "$from" || return 1
  if _delivery_read "$dir" "$request" && [ "$D_TO" = "$from" ] && [ "$D_FROM" = "$recipient" ] &&
     [ "$D_TARGET" = "$origin" ] && [ "$D_ORIGIN" = "$target" ]; then
    case "$D_STATE" in
      superseded|held) _delivery_event "$dir" "$request" late-reply "$id" ;;
      *) _delivery_event "$dir" "$request" reply "$id" && rc=0 ;;
    esac
  fi
  _delivery_unlock
  return "$rc"
}
