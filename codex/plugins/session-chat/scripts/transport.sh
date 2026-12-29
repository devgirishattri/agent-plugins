#!/usr/bin/env bash
# Sourced by lib.sh. Only a short, non-executable wake travels through tmux.
# Task text always comes from the recipient's bound, durable inbox.

# Require a separated, structured footer. A narrow Claude status may end
# exactly at the right edge or continue on the next row.
wake_footer() {
  local glyph="$1" width="$2" rule="$3" count="$4" first="$5" second="$6" third="$7"
  local context='[0-9]{1,3}% (context )?left' path='((~/|/)[^[:cntrl:]]*|~)'
  local model="[a-zA-Z0-9._-]+( (low|medium|high|xhigh))?( fast)? · ($context( · $path)?|$path)"
  local common="^(\\? for shortcuts([ ]+$context)?|$context)$"
  local text expected prefix cells
  text="${first#"${first%%[! ]*}"}"
  if [ "$count" = 1 ] && [[ "$text" =~ $common ]]; then return 0; fi
  if [ "$glyph" = › ]; then
    [ "$count" = 1 ] && [[ "$text" =~ ^$model$ ]]
    return
  fi
  # A custom status row is only outside the input when the closing Claude
  # rule and a recognized mode footer bound it on both sides.
  if [ "$rule" = 1 ] && [ "$count" -ge 2 ] && [[ "$text" != ⏵⏵* && "$text" != ⏸* ]]; then
    first="$second"; second="$third"; count=$((count - 1))
    text="${first#"${first%%[! ]*}"}"
  fi
  [ "$count" -le 2 ] || return 1
  cells=${first//⏵/x}
  cells=${cells//⏸/x}
  for prefix in '⏵⏵ accept edits' '⏵⏵ bypass permissions' '⏵⏵ auto mode' '⏸ plan mode'; do
    expected="$prefix on (shift+tab to cycle)"
    if [ "$count" = 1 ] && [ "$text" = "$expected" ]; then return 0; fi
    if [ "${#cells}" = "$width" ] && [[ "$text" == "$prefix on ("* && "$expected" == "$text"* ]]; then
      [ "$count" = 1 ] || [ "$text$second" = "$expected" ] || [ "$text $second" = "$expected" ] || return 1
      return 0
    fi
  done
  return 1
}

# A known dim placeholder is empty only when every hint character is faint
# (the first may be a reverse-video cursor). A typed prefix, arbitrary ghost
# text, normal-intensity text, unknown styling or extra whitespace is a draft.
wake_hint() {
  local glyph="$1" line="$2" raw="$3" hint start tail claude='^Try "[^"]+"$'
  hint=${line#"$glyph "}
  if [ "$glyph" = › ]; then
    case "$hint" in
      "Explain this codebase"|"Ask anything"|"Summarize recent commits"|"Implement {feature}"|\
      "Find and fix a bug in @filename"|"Write tests for @filename") ;;
      *) return 1 ;;
    esac
  else
    [[ "$hint" =~ $claude ]] || return 1
  fi
  raw=${raw%$'\033[0m'}
  # The glyph itself may be bold. Require the reset immediately after it
  # so no unverified attribute can carry over into the suggestion.
  raw=${raw/#$'\033[1m'"$glyph"$'\033[0m'/"$glyph"}
  start="${hint:0:1}"; tail="${hint:1}"
  case "$raw" in
    "$glyph "$'\033[2m'"$hint"|"$glyph "$'\033[0;2m'"$hint"|\
    "$glyph "$'\033[7m'"$start"$'\033[0;2m'"$tail"|\
    "$glyph "$'\033[2;7m'"$start"$'\033[27m'"$tail") return 0 ;;
    *) return 1 ;;
  esac
}

wake_frame() {
  # A transcript can contain old prompt glyphs. Require the current cursor,
  # its exact line, a known foreground program and a stable, visible pane.
  # Never return captured text in a diagnostic or use it as a shell command.
  local pane="$1" name="$2" identity="$3" wake="${4:-}" meta screen row="" raw styled
  local server created actual pid label cmd width height x y mode dead active zoom focus sync managed extra
  local glyph line i=0 separated=0 blocker rule=0 count=0 first="" second="" third=""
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
  case "$active:$zoom:$focus:$mode" in
    1:0:[01]:0|1:1:1:0) ;;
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
  FRAME_LAYOUT="$width:$height:$cmd:$y:$managed"
  [ "$width" -ge 26 ] && [ "$height" -gt "$y" ] || return 0
  # Older tmux may lack -T. Keep -N and the exact composer checks in both
  # captures so any extra padding remains ambiguous input.
  styled=$(tmux capture-pane -t "$pane" -p -N -T -e 2>/dev/null) ||
    styled=$(tmux capture-pane -t "$pane" -p -N -e 2>/dev/null) || return 0
  screen=$(printf '%s\n' "$styled" | awk '{gsub(/\033\[[0-9;:]*m/,""); print}') || return 0
  # Match dialog titles and actions rather than a word in ordinary
  # transcript prose. Emit only a fixed classification from the capture.
  blocker=$(printf '%s\n' "$screen" | awk '
    {
      row = tolower($0)
      turns = turns " " row
      if (row ~ /^[ ]*(›|❯)[ ]*[0-9]+[.)] /) setup=1
      sub(/^[^a-z0-9]*([0-9]+[.)][ ]*)?/, "", row)
      if (row ~ /^((do you|can you|please) )?trust (this|these|the|plugins?|hooks?|folder|workspace|project|changes|settings|files|updated)([^a-z]|$)/ ||
          row ~ /^(plugin trust|trust[?]|trust$)/) { print "TRUST"; exit }
      if (row ~ /^(hooks? (settings|configuration|setup|review)|(enable|review|configure) hooks?|approval (needed|required)|permission request|press enter|enter to confirm)([^a-z]|$)/) setup=1
    }
    END {
      # A queued block may separate the marker from the prompt. Wraps
      # within words in "esc to interrupt" or "esc to stop" also count.
      gsub(/ /, " ", turns)
      gsub(/[[:space:]]+/, " ", turns)
      if (setup) print "SETUP"
      else if (turns ~ /e ?s ?c t ?o (i ?n ?t ?e ?r ?r ?u ?p ?t|s ?t ?o ?p)([^a-z]|$)/) print "BUSY"
    }
  ') || return 0
  if [ -n "$blocker" ] && [ "$blocker" != BUSY ]; then FRAME_STATE="${blocker%%$'\n'*}"; return 0; fi
  # A line after the cursor may be a continuation of a multiline draft.
  # Recognise only known footer rows. Any other content is ambiguous.
  while IFS= read -r line; do
    if [ "$i" -lt "$y" ]; then
      if [ -n "$wake" ] && [ "$line" = "$glyph $wake" ]; then FRAME_TRANSCRIPT=1; fi
    elif [ "$i" -eq "$y" ]; then
      row="$line"
    elif [ -z "$line" ]; then
      separated=1
    elif [ "$i" -eq $((y+1)) ] && [[ "$line" = ───* && -z "${line//─/}" ]]; then
      separated=1
      rule=1
    elif [ "$separated" = 0 ]; then
      FRAME_STATE=DRAFT
      return 0
    else
      count=$((count + 1))
      case "$count" in
        1) first="$line" ;;
        2) second="$line" ;;
        3) third="$line" ;;
        *) FRAME_STATE=DRAFT; return 0 ;;
      esac
    fi
    i=$((i + 1))
  done <<< "$screen"
  if [ "$count" -gt 0 ] && ! wake_footer "$glyph" "$width" "$rule" "$count" "$first" "$second" "$third"; then
    FRAME_STATE=DRAFT
    return 0
  fi
  case "$row" in
    "$glyph"|"$glyph ")
      if [ "$x" = 2 ]; then FRAME_STATE=EMPTY; else FRAME_STATE=DRAFT; fi ;;
    "$glyph $wake")
      if [ -n "$wake" ] && [ "$x" -eq $((2 + ${#wake})) ]; then FRAME_STATE=EXACT; fi ;;
    "$glyph "[0-9][.\)]*) FRAME_STATE=SETUP ;;
    "$glyph [Pasted "*) FRAME_STATE=PLACEHOLDER ;;
    "$glyph [chat:"*|"$glyph [from:"*)
      if [[ "$row" =~ \[chat:[a-f0-9]{16}\] || "$row" =~ id:[a-f0-9]{8,16}\] ]]; then
        FRAME_STATE=UNSUBMITTED
      else
        FRAME_STATE=PARTIAL
      fi ;;
    "$glyph"*)
      FRAME_STATE=DRAFT
      if [ "$x" = 2 ]; then
        raw=$(printf '%s\n' "$styled" | sed -n "$((y+1))p") || return 0
        if wake_hint "$glyph" "$row" "$raw"; then FRAME_STATE=EMPTY; fi
      fi ;;
  esac
  # Recheck identity, cursor, dimensions and synchronization after parsing,
  # immediately before a caller may type. A moving pane warrants another
  # observation during staging, never another paste.
  if [ "$(tmux display-message -p -t "$pane" "$format" 2>/dev/null)" != "$meta" ]; then
    FRAME_STATE=MOVING
    return 0
  fi
  # A busy turn blocks input but can corroborate a successful submission if
  # the exact new echo is above an independently verified empty composer.
  if [ "$FRAME_STATE" = EMPTY ]; then FRAME_EMPTY=1; fi
  if [ "$blocker" = BUSY ]; then FRAME_STATE=BUSY; fi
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
  sleep_ms "$(submit_retry_delay_ms)"
  wake_frame "$pane" "$name" "$identity" "$wake"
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
  WAKE_REASON=lock
  publish_notice "$dir" "$name" "$id" "$wake" 2>/dev/null && noticed=1
  send_text "$pane" "$wake" "$name" "$dir" "$identity" "$id" || rc=$?
  case "$rc" in
    0) result=submitted ;;
    4) if [ "$WAKE_REASON" = visible ] || [ "$WAKE_REASON" = lock ]; then result=unsubmitted; else result=uncertain; fi ;;
    *)
      if [ "$noticed" = 1 ]; then drop_notice "$dir" "$name" "$id" 2>/dev/null || true; fi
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
    3) printf 'Queued%s to %s (blocked: %s%s). Wait for the recipient hook. Do not resend.' "$action" "$target" "${WAKE_REASON:-unknown}" "$pending" ;;
    4)
      if [ "${WAKE_REASON:-}" = visible ] || [ "${WAKE_REASON:-}" = lock ]; then noun=Unsubmitted; else noun=Uncertain; fi
      printf '%s%s to %s (%s). Check delivery-status.sh and the pane. Do not resend or press Enter.' "$noun" "$action" "$target" "${WAKE_REASON:-unknown}" ;;
    *) return 1 ;;
  esac
}
