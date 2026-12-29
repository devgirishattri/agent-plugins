#!/usr/bin/env bash
# Sourced by lib.sh. Only a short, non-executable wake travels through tmux.
# Task text always comes from the recipient's bound, durable inbox.

# Always preserve trailing cells. A trimmed draft can look like an idle prompt.
wake_capture() {
  tmux capture-pane -t "$1" -p -N -T -e 2>/dev/null ||
    tmux capture-pane -t "$1" -p -N -e 2>/dev/null
}

wake_frame() {
  # A transcript can contain old prompt glyphs. Require the current cursor,
  # its exact line, a known foreground program and stable pane metadata.
  # Never return captured text in a diagnostic or use it as a shell command.
  local pane="$1" name="$2" identity="$3" wake="${4:-}" meta styled result state empty transcript
  local server created actual pid label cmd width height x y mode dead active zoom focus sync managed extra
  local glyph check
  local format='#{pid} #{session_created} #{pane_id} #{pane_pid} #{@name} #{pane_current_command} #{pane_width} #{pane_height} #{cursor_x} #{cursor_y} #{pane_in_mode} #{pane_dead} #{window_active} #{window_zoomed_flag} #{pane_active} #{pane_synchronized} #{@session_workspace_pane}:#{@session_workspace_runtime}:#{@session_workspace_launched}:#{@session_workspace_project}'
  FRAME_STATE=UNKNOWN
  FRAME_LAYOUT=""
  FRAME_TRANSCRIPT=0
  FRAME_EMPTY=0
  meta=$(tmux display-message -p -t "$pane" "$format" 2>/dev/null) || return 0
  read -r server created actual pid label cmd width height x y mode dead active zoom focus sync managed extra <<< "$meta"
  if [ "$label" != "$name" ] || [ "$server:$created:$actual:$pid" != "$identity" ]; then
    FRAME_STATE=CHANGED
    return 0
  fi
  [[ -z "$extra" && "$width:$height:$x:$y" =~ ^[0-9]+:[0-9]+:[0-9]+:[0-9]+$ ]] || return 0
  [ "$dead" = 0 ] || return 0
  # A targeted send-keys can still reach synchronized siblings. Absent or
  # unrecognised flags cannot establish a single destination.
  if [ "$sync" != 0 ]; then FRAME_STATE=SYNCHRONIZED; return 0; fi
  # A window need not be selected to inspect or address its pane by ID.
  # Copy mode and a zoomed sibling obscure the actual input surface.
  case "$active:$zoom:$focus:$mode" in
    [01]:0:[01]:0|[01]:1:1:0) ;;
    *) FRAME_STATE=HIDDEN; return 0 ;;
  esac
  case "$cmd" in
    # Some platforms shorten the native Codex binary to 15 characters.
    codex|codex-aarch64-[au]*|codex-x86_64-[au]*) glyph=› ;;
    claude|claude-code) glyph=❯ ;;
    *)
      # node and a version string are ambiguous. Accept only a matching
      # Workspace launch and runtime marker AND the matching Claude screen.
      [[ "$cmd" = node || "$cmd" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || return 0
      [[ "$managed" == "$name:claude:claude:"* && "${managed#"$name:claude:claude:"}" =~ ^[a-zA-Z0-9_-]+$ ]] || return 0
      glyph=❯ ;;
  esac
  [ "$width" -ge 26 ] && [ "$height" -gt "$y" ] || return 0
  styled=$(wake_capture "$pane") || return 0
  # Keep screen contents off argv and out of diagnostics. The same parser
  # ships with Workspace. A missing parser leaves the durable request queued.
  result=$(printf '%s\n' "$styled" | python3 -IB "$(dirname "${BASH_SOURCE[0]}")/composer.py" \
    "$glyph" "$width" "$height" "$x" "$y" "$wake" 2>/dev/null) || return 0
  read -r state empty transcript extra <<< "$result"
  [[ -z "$extra" && "$empty:$transcript" =~ ^[01]:[01]$ ]] || return 0
  # Typing can reflow the footer. Check the cursor and rules within each
  # observation, but only pin dimensions and process across observations.
  FRAME_LAYOUT="$width:$height:$cmd:$managed"
  # A repaint can replace the hint with a draft at Home without moving
  # the cursor. Verify the styled cells as well as identity and geometry.
  # BUSY never authorizes keys, because a working agent can open an approval
  # dialog at any moment. Its progress row animates even when the
  # input and transcript are stable. Still recheck metadata below.
  if [ "$state" = EMPTY ] || [ "$state" = EXACT ]; then
    if ! check=$(wake_capture "$pane") || [ "$check" != "$styled" ]; then
      FRAME_STATE=MOVING
      return 0
    fi
  fi
  if ! check=$(tmux display-message -p -t "$pane" "$format" 2>/dev/null) || [ "$check" != "$meta" ]; then
    FRAME_STATE=MOVING
    return 0
  fi
  FRAME_STATE="$state"
  FRAME_TRANSCRIPT="$transcript"
  FRAME_EMPTY="$empty"
  return 0
}

# The recipient's prompt hook can beat the screen capture. A Stop drain,
# another ID or a different recipient instance is not submission evidence.
wake_prompt_seen() {
  _delivery_read "$1" "$2" && [ "$D_TO" = "$3" ] && [ "$D_TARGET" = "$4" ] &&
    [ "$D_TRANSPORT" = submitted ] && [ "$D_REASON" = prompt ]
}

# The lock lives beside the bound inbox so senders with different providers
# and different TMPDIR values still serialize their checks and keystrokes.
wake_lock_path() {
  printf '%s.wake\n' "$(queue_lock_path "$1" "$2")"
}

# List the Codex processes in the foreground of a terminal, without stopped
# ones. An npm install starts Codex below node, so the command name of the pane
# is not enough.
codex_processes() {
  LC_ALL=C ps -t "$1" -o pid= -o pgid= -o tpgid= -o stat= -o comm= 2>/dev/null | awk '$2 == $3 && $4 !~ /^T/ {
    pid = $1
    sub(/^ *[0-9]+ +[0-9]+ +[0-9]+ +[^ ]+ +/, "")
    sub(/.*\//, "")
    if (/^codex/) print pid
  }'
}

# Fail unless the pane runs Codex. The recipient's hook records its session and
# its process on the pane at the first prompt. CODEX_THREAD stays empty until
# then, and also when another Codex replaced that process in the same shell.
codex_session() {
  local state tty bound running
  CODEX_THREAD="" CODEX_THREAD_HOME=""
  state=$(tmux display-message -p -t "$1" '#{pane_tty} #{@session_chat_thread}' 2>/dev/null) || return 1
  read -r tty bound CODEX_THREAD CODEX_THREAD_HOME <<< "$state"
  running=$(codex_processes "$tty") && [ -n "$running" ] || return 1
  [ "${bound%:*}" = "$2" ] && grep -qxF "${bound##*:}" <<< "$running" &&
    [[ "$CODEX_THREAD" =~ ^[0-9a-f-]{36}$ ]] || CODEX_THREAD=""
}

# A new Codex animates its input for about 15 seconds. It has run no hook yet,
# so nothing else would deliver this request. Wait here, before the wake lock.
# Fail if another program takes over the pane. The usual checks follow later.
await_new_codex() {
  local pane="$1" name="$2" identity="$3"
  codex_session "$pane" "$identity" || return 0
  for _ in {1..30}; do
    [ -z "$CODEX_THREAD" ] || return 0
    wake_frame "$pane" "$name" "$identity"
    case "$FRAME_STATE" in DRAFT|UNKNOWN|MOVING) ;; *) return 0 ;; esac
    sleep 1
    codex_session "$pane" "$identity" || return 1
  done
}

wake_once() {
  local pane="$1" wake="$2" name="$3" dir="$4" identity="$5" id="$6"
  local layout waited=0 timeout rc=0
  WAKE_REASON=pending
  WAKE_PENDING=$(delivery_pending_wake "$name" "$dir" "$identity") || rc=$?
  [ "$rc" = 1 ] || return 1
  wake_frame "$pane" "$name" "$identity" "$wake"
  WAKE_REASON="$FRAME_STATE"
  [ "$FRAME_STATE" = EMPTY ] && [ "$FRAME_TRANSCRIPT" = 0 ] || return 1
  layout="$FRAME_LAYOUT"
  # Reserve before the first key. A sender dying here leaves the inbox
  # usable but prevents another wake from appending to uncertain input.
  WAKE_REASON=record
  delivery_record "$name" "$id" "$dir" uncertain preparing || return 1
  wake_frame "$pane" "$name" "$identity" "$wake"
  WAKE_REASON=changed
  [ "$FRAME_LAYOUT" = "$layout" ] && [ "$FRAME_STATE" = EMPTY ] && [ "$FRAME_TRANSCRIPT" = 0 ] || return 1
  WAKE_REASON="paste"
  tmux send-keys -t "$pane" -l -- "$wake" || return 4
  timeout=$(normalize_positive_int "${SESSION_CHAT_VERIFY_TIMEOUT_MS:-4000}" 4000)
  while :; do
    wake_frame "$pane" "$name" "$identity" "$wake"
    WAKE_REASON=changed
    [ "$FRAME_LAYOUT" = "$layout" ] && [ "$FRAME_TRANSCRIPT" = 0 ] || return 4
    case "$FRAME_STATE" in
      EXACT) break ;;
      EMPTY|PARTIAL|MOVING)
        WAKE_REASON=partial
        [ "$waited" -lt "$timeout" ] || return 4
        sleep 0.05
        waited=$((waited + 50)) ;;
      *) return 4 ;;
    esac
  done
  # Settle the paste burst BEFORE the single Enter. A lost key or a changed
  # screen must never trigger another Enter, a repeated paste or an edit.
  # A status row can repaint during this check. Look again, but press Enter
  # only on the exact wake.
  sleep_ms "$(submit_retry_delay_ms)"
  for _ in 1 2 3 4 5 6; do
    wake_frame "$pane" "$name" "$identity" "$wake"
    [ "$FRAME_STATE" = MOVING ] || break
    sleep 0.1
  done
  [ "$FRAME_LAYOUT" = "$layout" ] && [ "$FRAME_STATE" = EXACT ] && [ "$FRAME_TRANSCRIPT" = 0 ] || return 4
  WAKE_REASON=enter
  tmux send-keys -t "$pane" Enter || return 4
  waited=0
  timeout=$(submit_verify_ms)
  while :; do
    wake_frame "$pane" "$name" "$identity" "$wake"
    WAKE_REASON=capture
    if [ "$FRAME_EMPTY" = 1 ] && [ "$FRAME_TRANSCRIPT" = 1 ]; then
      WAKE_REASON=transcript
      sleep_ms "${SESSION_CHAT_SETTLE_MS:-300}"
      return 0
    fi
    if wake_prompt_seen "$dir" "$id" "$name" "$identity"; then
      WAKE_REASON=prompt
      return 0
    fi
    if [ "$waited" -ge "$timeout" ]; then
      if [ "$FRAME_STATE" = EXACT ]; then WAKE_REASON=visible; fi
      return 4
    fi
    sleep 0.05
    waited=$((waited + 50))
  done
}

send_text() {
  local pane="$1" wake="$2" name="$3" dir="$4" identity="$5" id="$6" lock rc=0
  [[ "$id" =~ ^[a-f0-9]{16}$ && "$wake" = "[chat:$id]" ]] || return 1
  lock=$(wake_lock_path "$name" "$dir")
  WAKE_REASON=lock
  acquire_wake_lock "$pane" "$lock" || return 1
  wake_once "$@" || rc=$?
  record_wake_result "$rc" "$name" "$id" "$dir"
  if [ "$rc" = 4 ] && wake_prompt_seen "$dir" "$id" "$name" "$identity"; then
    WAKE_REASON=prompt
    rc=0
  fi
  release_wake_lock "$pane" "$lock"
  return "$rc"
}

record_wake_result() {
  local phase
  case "$1:$WAKE_REASON" in
    0:*) phase=submitted ;;
    4:visible) phase=staged ;;
    4:*) phase=uncertain ;;
    *) phase=blocked ;;
  esac
  delivery_record "$2" "$3" "$4" "$phase" "$WAKE_REASON" || {
    echo "WARNING: Could not record the wake result for $3. Check delivery-status.sh before acting." >&2
  }
}

# Codex can start a turn without its input line. Use that when the wake could
# not be typed. The pane size and a draft do not matter. A busy pane reads its
# inbox after the current step, and the queue of Codex waits for the whole turn.
queue_codex_wake() {
  local pane="$1" name="$2" identity="$3" wake="$4"
  [ "$WAKE_REASON" != lock ] || return 1
  # An earlier wake stopped this one before it read the pane.
  [ "$WAKE_REASON" != pending ] || wake_frame "$pane" "$name" "$identity"
  case "${FRAME_STATE:-}" in BUSY|CHANGED) return 1 ;; esac
  codex_session "$pane" "$identity" && [ -n "$CODEX_THREAD" ] || return 1
  CODEX_HOME="${CODEX_THREAD_HOME:-$HOME/.codex}" \
    codex queue --thread "$CODEX_THREAD" --message "$wake" < /dev/null > /dev/null 2>&1
}

# Accept the durable request first. Neither Enter nor a transcript echo removes
# it. Only the receiving hook can claim the body, including after a late wake.
queue_and_wake() {
  local name="$1" id="$2" kind="$3" from="$4" payload="$5" dir="$6"
  local pane="$7" identity="$8" origin="$9" body="${10}" wake="[chat:$2]"
  local rc=0 noticed=0 result
  if ! delivery_enqueue "$name" "$id" "$kind" "$from" "$payload" "$dir" "$identity" "$origin"; then
    echo "ERROR: cannot queue message for $name. Check the private inbox and pane identity." >&2
    return 1
  fi
  # shellcheck disable=SC2034  # consumed by send-message.sh
  CHAT_MESSAGE_ID="$id"
  WAKE_PENDING=""
  # A task can move on before its notice is sent. That needs no wake either.
  if [ "$DELIVERY_QUIET" = 1 ] || { _delivery_read "$dir" "$id" && delivery_outdated "$id" > /dev/null; }; then
    WAKE_REASON=quiet
    log_sent_message "$id" "$from" "$name" "$kind" queued "$body" private
    return 3
  fi
  WAKE_REASON=lock
  publish_notice "$dir" "$name" "$id" "$wake" 2>/dev/null && noticed=1
  if await_new_codex "$pane" "$name" "$identity"; then
    send_text "$pane" "$wake" "$name" "$dir" "$identity" "$id" || rc=$?
  else
    rc=1 WAKE_REASON=changed
    record_wake_result "$rc" "$name" "$id" "$dir"
  fi
  case "$rc" in
    0) result=submitted ;;
    4) if [ "$WAKE_REASON" = visible ] || [ "$WAKE_REASON" = lock ]; then result=unsubmitted; else result=uncertain; fi ;;
    *)
      if ! queue_codex_wake "$pane" "$name" "$identity" "$wake" && [ "$noticed" = 1 ]; then
        drop_notice "$dir" "$name" "$id" 2>/dev/null || true
      fi
      if [ "$WAKE_REASON" = lock ]; then record_wake_result 1 "$name" "$id" "$dir"; fi
      result=queued
      rc=3 ;;
  esac
  log_sent_message "$id" "$from" "$name" "$kind" "$result" "$body" private
  return "$rc"
}

report_wake() {
  local rc="$1" target="$2" action="" noun="" pending=""
  if [ "${3:-}" = dispatch ]; then action=" dispatch"; target="'$target'"; fi
  if [ -n "${WAKE_PENDING:-}" ]; then pending=" $WAKE_PENDING"; fi
  case "$rc" in
    0) printf 'Submitted%s wake to %s. Check delivery-status.sh for recipient receipt.' "$action" "$target" ;;
    3)
      if [ "${WAKE_REASON:-}" = quiet ]; then
        printf 'Queued%s to %s (quiet). It appears there with the next message or prompt.' "$action" "$target"
        return
      fi
      if [ "${WAKE_REASON:-}" = BUSY ]; then
        printf 'Queued%s to %s (blocked: BUSY). The agent is working and gets it after the current step. Do not resend.' "$action" "$target"
        return
      fi
      printf 'Queued%s to %s (blocked: %s%s). Wait for the recipient hook. Do not resend.' "$action" "$target" "${WAKE_REASON:-unknown}" "$pending" ;;
    4)
      if [ "${WAKE_REASON:-}" = visible ] || [ "${WAKE_REASON:-}" = lock ]; then noun=Unsubmitted; else noun=Uncertain; fi
      printf '%s%s to %s (%s). Check delivery-status.sh and the pane. Do not resend or press Enter.' "$noun" "$action" "$target" "${WAKE_REASON:-unknown}" ;;
    *) return 1 ;;
  esac
}
