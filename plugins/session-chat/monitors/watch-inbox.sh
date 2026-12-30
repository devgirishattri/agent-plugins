#!/usr/bin/env bash
# watch-inbox.sh — Claude Code plugin monitor. Each line printed here starts a
# turn without using the input line. The prompt hook then delivers the queued
# body. This script never reads, claims or prints a message body.
#
# A typed wake or the Stop hook normally delivers first. This covers what they
# leave queued: a pane that is too small to read, a draft in the input, or a
# request that arrived as a turn ended.

# Claude can run this through a shell. Follow Claude itself, so that the
# monitor never outlives the session.
owner=$PPID
case "$(ps -o comm= -p "$owner" 2>/dev/null)" in
  *sh) owner=$(ps -o ppid= -p "$owner" 2>/dev/null | tr -d ' ') ;;
esac
alive() { [ -n "$owner" ] && kill -0 "$owner" 2>/dev/null; }

# Claude reports a monitor that ends. With nothing to watch, stay quiet.
rest() { while alive; do sleep 30; done; exit 0; }

[ -n "${TMUX:-}" ] && [ -n "${TMUX_PANE:-}" ] || rest
# shellcheck source=/dev/null
source "$(dirname "${BASH_SOURCE[0]}")/../scripts/lib.sh" 2>/dev/null || rest

# The prompt hook verifies a dispatch file before it delivers the request.
trusted_message_file() { [ -f "$1" ]; }

# The prompt hook sets this to open. The Stop hook sets it to closed.
tmux set-option -p -t "$TMUX_PANE" @session_chat_turn closed 2>/dev/null || true
announced=" "
while alive; do
  sleep 2
  state=$(tmux display-message -p -t "$TMUX_PANE" '#{@name} #{@session_chat_turn}' 2>/dev/null) || continue
  read -r label turn <<< "$state"
  [ -n "$label" ] && [ -s "$(queue_file_for "$label")" ] || continue
  actor=$(get_my_name --with-id 2>/dev/null) || continue
  IFS=$'\t' read -r name pane <<< "$actor"
  instance=$(delivery_identity "$pane" "$name" 2>/dev/null) || continue
  while IFS=$'\t' read -r rank _ id _ _ class _; do
    [ "$rank" = 0 ] || break  # Only quiet and outdated rows follow.
    [ "$class" = now ] || continue
    case "$announced" in *" $id "*) continue ;; esac
    _delivery_read "$MESSAGES_DIR" "$id" || continue
    case "$turn:$D_TRANSPORT" in
      open:*) wait_ms=120000 ;;   # the hooks read the inbox during a turn
      *:blocked) wait_ms=2000 ;;  # no wake was typed
      *) wait_ms=20000 ;;         # a typed wake can still arrive
    esac
    [ $(($(now_ms) - D_CREATED)) -ge "$wait_ms" ] || continue
    announced="$announced$id "
    # One turn reads the whole inbox, so announce one request at a time.
    printf '[chat:%s] Session Chat request waiting.\n' "$id"
    break
  done < <(delivery_candidates "$name" "$instance" 2>/dev/null)
done
