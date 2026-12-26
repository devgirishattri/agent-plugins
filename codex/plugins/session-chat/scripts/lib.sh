#!/usr/bin/env bash
# lib.sh — Shared functions for session-chat plugin
# Source this file: source "$(dirname "$0")/lib.sh"
# Supported platforms: macOS, Linux

# Queue rows, dispatch bodies, archives, and reply ledgers can contain private
# task content. Every file created by session-chat must be owner-only.
umask 077

# --- tmux checks ---

ensure_tmux() {
  if ! command -v tmux >/dev/null 2>&1; then
    echo "tmux is required for this session-chat action." >&2
    echo "Install it with: brew install tmux (macOS) or apt install tmux (Ubuntu)." >&2
    exit 1
  fi
  if [ -z "${TMUX:-}" ]; then
    echo "This session-chat action needs to run inside tmux." >&2
    echo "Start one with: tmux new -s <name>" >&2
    exit 1
  fi
}

# --- Input validation ---

validate_label() {
  local label="$1"
  if [ -z "$label" ]; then
    echo "ERROR: Label cannot be empty." >&2
    return 1
  fi
  if ! [[ "$label" =~ ^[a-zA-Z0-9_-]+$ ]]; then
    echo "ERROR: Label must contain only alphanumeric characters, hyphens, and underscores." >&2
    return 1
  fi
}

validate_reply_id() {
  local reply_id="$1"
  if ! [[ "$reply_id" =~ ^[a-f0-9]{8,16}$ ]]; then
    echo "ERROR: Reply id must be 8-16 lowercase hexadecimal characters." >&2
    return 1
  fi
}

correlate_reply() {
  # Keep the provider's reply-id error and delegate body handling to the envelope.
  validate_reply_id "$1" || return 1
  apply_envelope "$1" "" "$2"
}

# Coerce free-form text (session titles, prompts) into a valid pane label:
# whitespace runs become single hyphens, every other invalid char is dropped,
# repeated/edge hyphens collapse, length capped at 48. Empty output means the
# input had nothing usable — caller should skip naming rather than set "".
sanitize_label() {
  printf '%s' "$1" \
    | tr -s '[:space:]' '-' \
    | tr -cd 'a-zA-Z0-9_-' \
    | sed 's/--*/-/g; s/^-*//; s/-*$//' \
    | cut -c1-48
}

# --- Message directory ---

CODEX_DIR="${CODEX_HOME:-$HOME/.codex}"
MESSAGES_DIR="${SESSION_CHAT_TARGET_MESSAGES_DIR:-$CODEX_DIR/messages}"

_require_private_message_dir() {
  local path="$1"
  if [ -L "$path" ]; then
    echo "ERROR: Refusing symbolic-link message directory: $path" >&2
    return 1
  fi
  if [ ! -e "$path" ]; then
    mkdir -p "$path" 2>/dev/null || return 1
  fi
  if [ ! -d "$path" ] || [ ! -O "$path" ]; then
    echo "ERROR: Refusing unsafe message directory: $path" >&2
    return 1
  fi
  chmod 700 "$path" 2>/dev/null || return 1
}

_require_private_message_file_or_absent() {
  local path="$1"
  _require_private_message_dir "$(dirname "$path")" || return 1
  if [ -L "$path" ]; then
    echo "ERROR: Refusing symbolic-link message file: $path" >&2
    return 1
  fi
  if [ -e "$path" ]; then
    if [ ! -f "$path" ] || [ ! -O "$path" ]; then
      echo "ERROR: Refusing unsafe message file: $path" >&2
      return 1
    fi
    local links
    links=$(stat -c '%h' "$path" 2>/dev/null || stat -f '%l' "$path" 2>/dev/null) || return 1
    if [ "$links" != "1" ]; then
      echo "ERROR: Refusing multiply-linked message file: $path" >&2
      return 1
    fi
    chmod 600 "$path" 2>/dev/null || return 1
  fi
}

_message_temp_file() {
  local target="$1"
  _require_private_message_dir "$(dirname "$target")" || return 1
  mktemp "${target}.tmp.XXXXXX" 2>/dev/null || {
    echo "ERROR: Could not create private message temp file beside: $target" >&2
    return 1
  }
}

_write_private_message_file() {
  local path="$1" text="$2"
  _require_private_message_file_or_absent "$path" || return 1
  if ! (set -o noclobber; umask 077; printf '%s\n' "$text" > "$path") 2>/dev/null; then
    echo "ERROR: Refusing to overwrite existing dispatch file: $path" >&2
    return 1
  fi
  _require_private_message_file_or_absent "$path" || { rm -f "$path" 2>/dev/null; return 1; }
}

harden_messages_dir() {
  local messages_dir="${1:-$MESSAGES_DIR}"
  if [ -L "$messages_dir" ] || [ ! -d "$messages_dir" ] || [ ! -O "$messages_dir" ]; then
    echo "ERROR: Refusing unsafe messages directory: $messages_dir" >&2
    return 1
  fi
  chmod 700 "$messages_dir" 2>/dev/null || return 1
  local marker="$messages_dir/.perms-hardened-v1"
  _require_private_message_file_or_absent "$marker" || return 1
  if [ ! -e "$marker" ]; then
    if find "$messages_dir" -type l -print -quit 2>/dev/null | grep . >/dev/null 2>&1; then
      echo "ERROR: Refusing symbolic link below messages directory: $messages_dir" >&2
      return 1
    fi
    find "$messages_dir" -type d -exec chmod 700 {} + 2>/dev/null || return 1
    find "$messages_dir" -type f -exec chmod 600 {} + 2>/dev/null || return 1
    : > "$marker" || return 1
    chmod 600 "$marker" 2>/dev/null || return 1
  fi
  local dir file
  for dir in "$messages_dir/queue" "$messages_dir/archive"; do
    [ ! -e "$dir" ] && [ ! -L "$dir" ] || _require_private_message_dir "$dir" || return 1
  done
  if [ -e "$messages_dir/queue" ]; then
    dir="$messages_dir/queue/.locks"
    [ ! -e "$dir" ] && [ ! -L "$dir" ] || _require_private_message_dir "$dir" || return 1
  fi
  for file in "$messages_dir/sent-log.tsv" "$messages_dir/replies-log.tsv"; do
    _require_private_message_file_or_absent "$file" || return 1
  done
}

ensure_messages_dir() {
  local messages_dir="${1:-$MESSAGES_DIR}"
  if [ ! -e "$messages_dir" ]; then
    mkdir -p "$messages_dir" || return 1
  fi
  harden_messages_dir "$messages_dir"
}

# --- Pane naming (smux @name pattern) ---

set_pane_name() {
  local pane_id="$1"
  local name="$2"
  # Invalid names (spaces etc.) would be unreachable via resolve_pane forever.
  validate_label "$name" || return 1
  tmux set-option -p -t "$pane_id" @name "$name"
}

# Build private runtime state under a physical, UID-scoped temp root. The
# root is intentionally predictable so every sender for this Unix account
# shares the same pane locks, but it is only trusted when it is a real 0700
# directory owned by this process's effective user. Canonicalizing TMPDIR
# before appending the root name avoids returning a path through a symlinked
# alias (notably /var -> /private/var on macOS).
_private_tmp_root() {
  local tmp_parent uid root canonical mode
  tmp_parent=$(cd "${TMPDIR:-/tmp}" 2>/dev/null && pwd -P) || {
    echo "ERROR: Refusing unusable session-chat temp parent: ${TMPDIR:-/tmp}" >&2
    return 1
  }
  uid="${EUID:-}"
  case "$uid" in
    ''|*[!0-9]*) uid=$(id -u 2>/dev/null) || return 1 ;;
  esac
  case "$uid" in
    ''|*[!0-9]*)
      echo "ERROR: Could not determine the current UID for session-chat temp state." >&2
      return 1
      ;;
  esac

  root="$tmp_parent/session-chat-$uid"
  if [ ! -e "$root" ]; then
    # Another sender may win this mkdir between the existence check and this
    # call. Accept that race only when the winner left a path for the strict
    # validation immediately below.
    if ! mkdir -m 700 "$root" 2>/dev/null && [ ! -e "$root" ]; then
      echo "ERROR: Could not create private session-chat temp root: $root" >&2
      return 1
    fi
  fi
  if [ ! -d "$root" ] || [ -L "$root" ] || [ ! -O "$root" ]; then
    echo "ERROR: Refusing unsafe session-chat temp root: $root" >&2
    return 1
  fi
  mode=$(stat -c '%a' "$root" 2>/dev/null || stat -f '%Lp' "$root" 2>/dev/null) || {
    echo "ERROR: Could not inspect session-chat temp root permissions: $root" >&2
    return 1
  }
  if [ "$mode" != "700" ]; then
    echo "ERROR: Refusing non-private session-chat temp root (mode $mode): $root" >&2
    return 1
  fi
  canonical=$(cd "$root" 2>/dev/null && pwd -P) || return 1
  if [ "$canonical" != "$root" ]; then
    echo "ERROR: Refusing non-canonical session-chat temp root: $root" >&2
    return 1
  fi
  printf '%s\n' "$root"
}

_private_tmp_subdir() {
  local name="$1" root dir mode canonical
  validate_label "$name" >/dev/null 2>&1 || return 1
  root=$(_private_tmp_root) || return 1
  dir="$root/$name"
  if [ ! -e "$dir" ]; then
    if ! mkdir -m 700 "$dir" 2>/dev/null && [ ! -e "$dir" ]; then
      echo "ERROR: Could not create private session-chat temp directory: $dir" >&2
      return 1
    fi
  fi
  if [ ! -d "$dir" ] || [ -L "$dir" ] || [ ! -O "$dir" ]; then
    echo "ERROR: Refusing unsafe session-chat temp directory: $dir" >&2
    return 1
  fi
  mode=$(stat -c '%a' "$dir" 2>/dev/null || stat -f '%Lp' "$dir" 2>/dev/null) || return 1
  if [ "$mode" != "700" ]; then
    echo "ERROR: Refusing non-private session-chat temp directory (mode $mode): $dir" >&2
    return 1
  fi
  canonical=$(cd "$dir" 2>/dev/null && pwd -P) || return 1
  if [ "$canonical" != "$dir" ]; then
    echo "ERROR: Refusing non-canonical session-chat temp directory: $dir" >&2
    return 1
  fi
  printf '%s\n' "$dir"
}

# Command substitutions share this PID-scoped private stderr directory.
_pane_name_scratch_dir() {
  _private_tmp_subdir scratch
}

# Per-tag stderr capture file inside the private scratch dir — one file per
# (tag, process) so unrelated tmux calls in the same process (e.g. the
# self-name query in get_my_name vs. the pane search in resolve_pane) don't
# clobber each other's captured stderr.
_tmux_err_file() {
  local tag="${1:-tmux}"
  local dir
  dir="$(_pane_name_scratch_dir)"
  [ -n "$dir" ] || return 1
  printf '%s/%s.%s' "$dir" "$tag" "$$"
}

# Read + clear the tmux stderr captured under <tag> by this process (see
# _tmux_err_file). Call once, right after the `x=$(...)` that ran the tmux
# command, to both retrieve and clean up.
_pop_tmux_err() {
  local tag="$1" err_file
  err_file="$(_tmux_err_file "$tag")"
  [ -f "$err_file" ] || return 0
  cat "$err_file" 2>/dev/null
  rm -f "$err_file" 2>/dev/null
}

resolve_pane_actor() {
  local panes actor pid=$$ parent pane_pid pane_id record
  local claimed=${SESSION_CHAT_PANE_NAME:-}
  if ! panes=$(tmux list-panes -a -F '#{pane_pid} #{pane_id}' 2>&1); then
    if [ "${1:-}" = --read-only ] && [[ "$claimed" =~ ^[A-Za-z0-9._-]+$ ]]; then
      printf '%s\n' "$claimed"
      return 0
    fi
    echo "ERROR: Cannot resolve the calling tmux pane: $panes" >&2
    case "$panes" in
      *'Operation not permitted'*|*'Permission denied'*)
        echo 'Re-run this command escalated/approved to access the tmux socket.' >&2 ;;
    esac
    return 1
  fi
  while [ "$pid" -gt 1 ]; do
    while read -r pane_pid pane_id; do
      [ "$pane_pid" = "$pid" ] || continue
      [[ "$pane_id" =~ ^%[0-9]+$ ]] || break
      # Read the name only for the matched pane. Recheck its PID in the
      # same response in case the pane was respawned during the walk.
      record=$(tmux display-message -p -t "$pane_id" '#{pane_pid} #{@name}') || return 1
      if [[ "$record" != "$pid "* ]]; then
        echo 'ERROR: The calling tmux pane changed while resolving its actor.' >&2
        return 1
      fi
      actor=${record#* }
      if [ -n "$claimed" ] && [ "$claimed" != "$actor" ]; then
        echo 'ERROR: SESSION_CHAT_PANE_NAME disagrees with the calling tmux pane.' >&2
        return 1
      fi
      if [ "${1:-}" = --read-only ] && [ -z "$actor" ]; then
        return 0
      fi
      if ! [[ "$actor" =~ ^[A-Za-z0-9._-]+$ ]]; then
        echo 'ERROR: The calling tmux pane has an empty or unsafe externally assigned name.' >&2
        return 1
      fi
      if [ "${1:-}" = --with-id ]; then
        printf '%s\t%s\n' "$actor" "$pane_id"
      else
        printf '%s\n' "$actor"
      fi
      return 0
    done <<< "$panes"
    if ! parent=$(/bin/ps -o ppid= -p "$pid" 2>&1); then
      echo "ERROR: Cannot read the calling process ancestry: $parent" >&2
      case "$parent" in
        *'Operation not permitted'*|*'Permission denied'*)
          echo 'Re-run this command escalated/approved to read process ancestry.' >&2 ;;
      esac
      return 1
    fi
    parent=${parent//[[:space:]]/}
    [[ "$parent" =~ ^[0-9]+$ ]] && [ "$parent" != "$pid" ] || break
    pid=$parent
  done
  echo 'ERROR: No tmux pane owns the calling process or its ancestors.' >&2
  return 1
}

# Chat labels are also mailbox identifiers. Apply their existing grammar
# after resolving the pane, including when returning its transport pane ID.
get_my_name() {
  local origin
  origin=$(resolve_pane_actor "$@") || return 1
  if ! validate_label "${origin%%$'\t'*}" 2>/dev/null; then
    echo 'ERROR: The calling tmux pane has an empty or unsafe externally assigned name.' >&2
    return 1
  fi
  printf '%s\n' "$origin"
}

# Format the "(tmux: ...)" suffix for a tmux-command error. Permission errors
# are the signature of a sandboxed exec denying the tmux socket outright. This
# is not fixable inside the current process: the caller must rerun the whole
# command escalated/approved, not merely retry one tmux call.
tmux_err_detail() {
  local tmux_err="$1"
  [ -n "$tmux_err" ] || return 0
  local hint=""
  case "$tmux_err" in
    *"Operation not permitted"*|*"Permission denied"*)
      hint=" — looks like a sandboxed exec denied the tmux socket; re-run this command escalated/approved"
      ;;
  esac
  printf ' (tmux: %s)%s' "$tmux_err" "$hint"
}

# Run a tmux command whose stdout is data consumed by a user-facing script.
# On failure, preserve stderr, print one actionable error, and return non-zero.
# Legitimate empty stdout remains a successful empty result.
tmux_capture_checked() {
  local tag="$1"
  local action="$2"
  shift 2

  local err_file output rc tmux_err
  if err_file="$(_tmux_err_file "$tag")"; then
    output=$(tmux "$@" 2>"$err_file")
    rc=$?
    tmux_err=$(_pop_tmux_err "$tag")
  else
    output=$(tmux "$@" 2>&1)
    rc=$?
    if [ "$rc" -ne 0 ]; then
      tmux_err="$output"
      output=""
    else
      tmux_err=""
    fi
  fi

  if [ "$rc" -ne 0 ]; then
    echo "ERROR: ${action}$(tmux_err_detail "$tmux_err")" >&2
    return "$rc"
  fi
  printf '%s' "$output"
}

# --- Pane resolution (searches ALL tmux sessions) ---

resolve_pane() {
  local label="$1"
  validate_label "$label" || return 1
  local matches
  local count
  local panes
  local err_file tmux_err
  # Tab delimiter: a legacy/manually-set name containing whitespace must not
  # shift awk fields and silently become unreachable.
  if err_file="$(_tmux_err_file resolve-pane)"; then
    matches=$(tmux list-panes -a -F $'#{pane_id}\t#{@name}' 2>"$err_file" | awk -F'\t' -v label="$label" '$2 == label { print $1 }')
  else
    matches=$(tmux list-panes -a -F $'#{pane_id}\t#{@name}' 2>/dev/null | awk -F'\t' -v label="$label" '$2 == label { print $1 }')
  fi
  tmux_err=$(_pop_tmux_err resolve-pane)
  count=$(printf '%s\n' "$matches" | sed '/^$/d' | wc -l | tr -d ' ')

  if [ "$count" -eq 0 ]; then
    # An empty result here is ambiguous by itself: either no pane is named
    # $label, or `tmux list-panes` itself failed (e.g. a sandboxed exec
    # denying the socket) and silently returned nothing. Surface the real
    # cause when we have one instead of always implying the target is
    # unregistered — confirmed live 2026-07-09 in fresh Codex sessions: this
    # was the actual, and only, failure point in 4/4 attempts.
    if [ -n "$tmux_err" ]; then
      echo "ERROR: Cannot resolve tmux pane '$label'$(tmux_err_detail "$tmux_err")" >&2
    else
      echo "ERROR: No pane named '$label'. Run \$session-chat:panes all to see all available named panes." >&2
    fi
    return 1
  fi
  if [ "$count" -gt 1 ]; then
    panes=$(printf '%s\n' "$matches" | sed '/^$/d' | awk 'BEGIN { out="" } { out = out (out ? ", " : "") $0 } END { print out }')
    echo "ERROR: Multiple panes named '$label' ($panes). Rename one with \$session-chat:whoami in that pane." >&2
    return 1
  fi

  printf '%s\n' "$matches" | sed '/^$/d' | head -1
}

target_messages_dir_for_pane() {
  local pane_id="$1"
  if [ -n "${SESSION_CHAT_TARGET_MESSAGES_DIR:-}" ]; then
    printf '%s\n' "$SESSION_CHAT_TARGET_MESSAGES_DIR"
    return 0
  fi

  local command
  command=$(tmux display-message -p -t "$pane_id" '#{pane_current_command}' 2>/dev/null || true)
  case "$command" in
    codex|codex-*|*codex*)
      printf '%s\n' "$MESSAGES_DIR"
      ;;
    claude|claude-*|*claude*|node|*node*|[0-9]*.[0-9]*.[0-9]*)
      printf '%s/messages\n' "${CLAUDE_HOME:-$HOME/.claude}"
      ;;
    *)
      printf '%s\n' "$MESSAGES_DIR"
      ;;
  esac
}

# --- Communication ---

SEND_MAX_LEN="${SESSION_CHAT_SEND_MAX_LEN:-1024}"

normalize_positive_int() {
  local value="$1"
  local fallback="$2"
  case "$value" in
    ''|*[!0-9]*) printf '%s\n' "$fallback" ;;
    *) printf '%s\n' "$value" ;;
  esac
}

sleep_ms() {
  local ms
  ms=$(normalize_positive_int "${1:-0}" 0)
  local sec=$((ms / 1000))
  local rem=$((ms % 1000))
  sleep "${sec}.$(printf '%03d' "$rem")"
}

clear_partial_input() {
  local pane_id="$1"
  # Claude/Codex TUIs can leave wrapped tail text behind if we only kill from
  # the prompt start. Move to the logical end first, then kill backward.
  tmux send-keys -t "$pane_id" C-e C-u >/dev/null 2>&1 || true
  tmux send-keys -t "$pane_id" C-a C-k >/dev/null 2>&1 || true
  tmux send-keys -t "$pane_id" C-e C-u >/dev/null 2>&1 || true
}

count_paste_placeholders() {
  awk '{
    while (match($0, /\[Pasted text #[0-9]+\]/)) {
      count++
      $0 = substr($0, RSTART + RLENGTH)
    }
  } END { print count + 0 }'
}

capture_paste_placeholder_count() {
  local pane_id="$1"
  tmux capture-pane -t "$pane_id" -p -S -200 2>/dev/null | count_paste_placeholders
}

# --- Submit verification ---
# A successful `tmux send-keys Enter` only means tmux wrote the key to the pane,
# not that the agent submitted the prompt. Codex buffers fast input as a paste
# burst and turns an Enter that arrives inside the burst into a newline, which
# leaves the whole message staged in its input line while the sender reports
# success. These helpers read the agent's composer (input box) from the visible
# screen so the transport can tell "submitted" from "still staged".

submit_verify_ms() { normalize_positive_int "${SESSION_CHAT_SUBMIT_VERIFY_MS:-1000}" 1000; }
submit_retry_delay_ms() { normalize_positive_int "${SESSION_CHAT_SUBMIT_RETRY_DELAY_MS:-250}" 250; }

# Whitespace-free copy, so a marker the TUI wrapped across lines still matches.
squash_ws() { printf '%s' "$1" | tr -d ' \t\r\n'; }

# squashed_contains <haystack> <needle>: 0 when <needle> occurs in <haystack>,
# ignoring whitespace in both.
squashed_contains() {
  local hay needle
  hay=$(squash_ws "$1")
  needle=$(squash_ws "$2")
  [ -n "$needle" ] && [[ "$hay" == *"$needle"* ]]
}

# read_composer <pane_id>: set COMPOSER_KIND (codex | claude) and COMPOSER_TEXT
# (the composer's first line through the bottom of the visible screen), or
# return 1 when no known composer is on screen. The composer is the LAST prompt
# line: Codex draws `›` at column 0; Claude Code draws `❯` (older versions:
# `> ` under a rule, or `│ > ` inside a box). Both TUIs echo every submitted
# prompt into the transcript with the same glyph, but always above the
# composer, so taking the last one keeps the transcript copy out of the check.
COMPOSER_KIND=""
COMPOSER_TEXT=""
read_composer() {
  local pane_id="$1" screen out
  COMPOSER_KIND=""
  COMPOSER_TEXT=""
  screen=$(tmux capture-pane -t "$pane_id" -p 2>/dev/null) || return 1
  out=$(printf '%s\n' "$screen" | awk '
    {
      # index() keeps the glyph tests byte-safe in any locale; Claude Code
      # follows its glyph with a no-break space, so nothing after it is assumed.
      line[NR] = $0; k = ""
      if (index($0, "›") == 1) k = "codex"
      else if (index($0, "❯") == 1 || index($0, "│ >") == 1) k = "claude"
      else if (index($0, ">") == 1 && index(prev, "─") == 1) k = "claude"
      if (k != "") { last = NR; kind = k }
      prev = $0
    }
    END {
      if (!last) exit 1
      print kind
      for (i = last; i <= NR; i++) print line[i]
    }') || return 1
  # shellcheck disable=SC2034  # an output for callers, like COMPOSER_TEXT
  COMPOSER_KIND="${out%%$'\n'*}"
  COMPOSER_TEXT="${out#*$'\n'}"
  return 0
}

# composer_holds <pane_id> <marker>: 0 when the composer holds <marker>
# (staged), 1 when a composer is on screen without it, 2 when none is visible.
composer_holds() {
  read_composer "$1" || return 2
  squashed_contains "$COMPOSER_TEXT" "$2" && return 0
  return 1
}

# await_submit <pane_id> <marker> <window_ms>: 0 once the composer no longer
# holds <marker> (the TUI moved the text into its transcript or its queue), 1
# when it still holds it after <window_ms>. A screen that shows no composer at
# the end of the window cannot prove the text is staged, so it counts as 0.
await_submit() {
  local pane_id="$1" marker="$2" window_ms="$3" waited=0 rc
  while :; do
    composer_holds "$pane_id" "$marker"
    rc=$?
    [ "$rc" -eq 1 ] && return 0
    if [ "$waited" -ge "$window_ms" ]; then
      [ "$rc" -eq 0 ] && return 1
      return 0
    fi
    sleep 0.05
    waited=$((waited + 50))
  done
}

# composer_staged_id <pane_id>: print the id of a session-chat message that sits
# unsubmitted in the pane's composer; return 1 when there is none.
composer_staged_id() {
  local squashed re='\[from:[A-Za-z0-9_:-]+pane:%[0-9]+.*id:([a-f0-9]{8,16})\]'
  read_composer "$1" || return 1
  squashed=$(squash_ws "$COMPOSER_TEXT")
  [[ "$squashed" =~ $re ]] || return 1
  printf '%s\n' "${BASH_REMATCH[1]}"
}

# --- Message id for verify markers and reply correlation ---

# 16 lowercase hex chars (64 bits) from /dev/urandom via od — nothing else.
# There is deliberately no PID/RANDOM fallback: a predictable id would weaken
# reply correlation. Random bits make a collision unlikely; they do not prove
# uniqueness. On a missing od/urandom, a failing od, a short read or malformed
# output this prints NOTHING and returns non-zero; every caller must abort on
# failure before it writes or sends anything. od's own exit status is checked
# first, in a plain assignment, so the result never depends on the caller's
# pipefail setting (a pipe into tr would hide a failing od).
generate_id() {
  local raw
  command -v od >/dev/null 2>&1 || return 1
  raw=$(od -An -N8 -tx1 /dev/urandom 2>/dev/null) || return 1
  raw=$(printf '%s' "$raw" | tr -d ' \n')
  [[ "$raw" =~ ^[a-f0-9]{16}$ ]] || return 1
  printf '%s' "$raw"
}

# parse_message_filename <basename> — split a dispatch task file name into
# MF_EPOCH, MF_FROM and MF_TO. Two forms are supported, nothing else is guessed:
#   current  <epoch>-<pid>-<id>-<from>-to-<to>.md   (id = ONE 8-16 hex segment)
#   legacy   <epoch>-<from>-to-<to>.md
# After the epoch, exactly one <pid>-<id>- prefix is removed (current form); the
# rest is <from>-to-<to> verbatim, so a sender whose own name starts with hex or
# digits keeps every byte of it. Returns 1 when the name has no numeric epoch or
# no unique -to- split. Do not guess which pane owns ambiguous old files.
parse_message_filename() {
  local base="${1%.md}" rest
  MF_EPOCH=""; MF_FROM=""; MF_TO=""
  MF_EPOCH="${base%%-*}"
  [[ "$MF_EPOCH" =~ ^[0-9]+$ ]] || return 1
  rest="${base#*-}"
  [[ "$rest" == *-to-* ]] || return 1
  if [[ "$rest" =~ ^[0-9]+-[a-f0-9]{8,16}-(.+-to-.+)$ ]]; then
    rest="${BASH_REMATCH[1]}"
  fi
  # Shortest and longest suffix removal differ even for a-to-to-b, where
  # both possible separators share a hyphen. Leave ambiguous files untouched.
  if [ "${rest%%-to-*}" != "${rest%-to-*}" ]; then
    echo "WARN: Skipping a dispatch with ambiguous pane names." >&2
    return 1
  fi
  MF_FROM="${rest%-to-*}"
  MF_TO="${rest##*-to-}"
  [[ "$MF_FROM" =~ ^[a-zA-Z0-9_-]+$ && "$MF_TO" =~ ^[a-zA-Z0-9_-]+$ ]]
}

send_lock_path() {
  local pane_id="$1"
  local safe_id lock_root
  safe_id=$(printf '%s' "$pane_id" | tr -c 'a-zA-Z0-9_.-' '_')
  lock_root=$(_private_tmp_subdir send-locks) || return 1
  printf '%s/%s.lock\n' "$lock_root" "${safe_id:-pane}"
}

queue_lock_path() {
  local recipient="$1"
  local messages_dir="${2:-$MESSAGES_DIR}"
  local safe
  safe=$(printf '%s' "$recipient" | tr -c 'a-zA-Z0-9._-' '_')
  printf '%s/queue/.locks/%s.lock\n' "$messages_dir" "${safe:-pane}"
}

process_is_alive() {
  local pid="$1"
  case "$pid" in
    ''|*[!0-9]*) return 1 ;;
  esac
  kill -0 "$pid" 2>/dev/null
}

is_nonnegative_int() {
  case "$1" in
    ''|*[!0-9]*) return 1 ;;
    *) return 0 ;;
  esac
}

now_ms() {
  local seconds
  seconds=$(date +%s 2>/dev/null || printf '0')
  case "$seconds" in
    ''|*[!0-9]*) seconds=0 ;;
  esac
  printf '%s000\n' "$seconds"
}

# Worst-case duration of one send_text call: (retries+1) verify windows, the
# two submit-verification windows and the pause before the extra Enter, plus a
# little headroom. Lock waits derive from this so fan-in (many panes acking one
# orchestrator) queues instead of failing.
per_send_budget_ms() {
  local retries verify_ms
  retries=$(normalize_positive_int "${SESSION_CHAT_SEND_RETRIES:-2}" 2)
  verify_ms=$(normalize_positive_int "${SESSION_CHAT_VERIFY_TIMEOUT_MS:-4000}" 4000)
  printf '%s\n' "$(( (retries + 1) * verify_ms + 2 * $(submit_verify_ms) + $(submit_retry_delay_ms) + 1500 ))"
}

# --- Per-target send lock and per-recipient queue lock ---
# The lock is a directory; the exclusive create of its pid file is the atomic
# acquire (see _session_chat_claim_lock). Stale locks (owner PID gone) are
# taken over in place, and a release renames the whole directory away.

# Claim, stale-lock takeover and release helpers. Bodies are IDENTICAL in the
# Claude and Codex libs (scripts/test-session-chat-locks.py checks), because a
# sender of either runtime can take a recipient's queue lock. The protocol is
# the one session-scheduler uses for its task locks.
#
# None of them trusts mkdir as a test-and-set. uutils mkdir (Rust coreutils,
# the default on Ubuntu 25.10 and later) through 0.10.0 exits 0 when another
# process creates the directory between its existence check and its own
# mkdir(2), so two senders could both hold one lock. The claim is the
# exclusive create (O_EXCL, via noclobber) of the pid file inside it.
#
# _session_chat_claim_lock <lock-dir>: publish $$ as the holder of a lock
# directory this process just created, or believes it did. 0 = claimed;
# 1 = another acquirer published first, or the directory vanished, so keep
# waiting; 2 = the pid file cannot be written (the empty directory is removed).
# A directory can lack a pid file for a moment: a new generation whose creator
# has not claimed it yet, or a lock an older release is deleting pid file
# first. The second attempt claims that directory or sees it gone.
_session_chat_claim_lock() {
  local path="$1" _
  for _ in 1 2; do
    ( set -o noclobber; printf '%s\n' "$$" > "$path/pid" ) 2>/dev/null && return 0
    if [ -e "$path/pid" ] || [ -L "$path/pid" ] || [ ! -d "$path" ]; then
      return 1
    fi
  done
  rmdir "$path" 2>/dev/null || true
  return 2
}

# _session_chat_reclaim_lock <lock-dir> <expected-dead-pid> -> 0 only on a
# successful takeover. A stale lock is taken over in place, never deleted:
# between a waiter reading a dead pid and acting on it, that holder's lock can
# be released and claimed again by another sender, and deleting the directory
# then would give the lock two holders. The takeover re-reads the pid under an
# exclusively created reclaim marker, so of several waiters that saw the same
# dead pid only one succeeds, and none touches a newer holder's lock. It runs
# in a subshell anchored with `cd -P` to the directory's inode, so a release
# that renames the directory away leaves it operating on the old generation.
# `$$` inside the subshell is still the caller's pid.
_session_chat_reclaim_lock() (
  # Keep every access on this directory generation, even if release renames it.
  local path="$1" expected="$2" result=1
  [ ! -L "$path" ] && cd -P "$path" 2>/dev/null || return 1
  set -o noclobber
  { : > reclaim; } 2>/dev/null || return 1
  if [ "$(cat pid 2>/dev/null)" = "$expected" ]; then
    printf '%s\n' "$$" >| pid 2>/dev/null && result=0
  fi
  rm -f reclaim 2>/dev/null || true
  return "$result"
)

# _session_chat_release_lock <lock-dir>: release a lock THIS process holds
# (pid file == $$) with ONE atomic rename of the whole directory into a
# private retirement directory beside it, then delete that copy. The pid file
# stays in place until the rename, so no waiter sees the lock path as a
# directory without a holder, and an in-flight reclaim marker leaves with the
# directory instead of making an rmdir fail and stranding the lock.
_session_chat_release_lock() {
  local path="$1" retired
  [ ! -L "$path" ] && [ ! -L "$path/pid" ] || return 1
  [ "$(cat "$path/pid" 2>/dev/null)" = "$$" ] || return 1
  retired=$(mktemp -d "$(dirname "$path")/.release.XXXXXXXX") || return 1
  # The destination does not exist, so this is a rename of the directory.
  if ! mv "$path" "$retired/lock" 2>/dev/null; then
    rmdir "$retired" 2>/dev/null || true
    return 1
  fi
  rm -rf "$retired"
}

# A symlink, a non-directory, or a directory another user owns.
_send_lock_entry_unsafe() {
  [ -L "$1" ] || { [ -e "$1" ] && { [ ! -d "$1" ] || [ ! -O "$1" ]; }; }
}

acquire_send_lock() {
  local lock_dir="$1"
  local pane_id="$2"
  local default_ms timeout_ms explicit_timeout=0
  default_ms=$(( $(per_send_budget_ms) * 4 ))
  timeout_ms=$(normalize_positive_int "${SESSION_CHAT_LOCK_TIMEOUT_MS:-$default_ms}" "$default_ms")
  if [ "${SESSION_CHAT_LOCK_TIMEOUT_MS+x}" = "x" ]; then
    explicit_timeout=1
  fi
  local elapsed=0
  local last_owner=""
  local pid claim

  local lock_parent
  lock_parent=$(dirname "$lock_dir")
  _require_private_message_dir "$lock_parent" || return 1
  # A holder can release between these tests, and a lock that vanished after
  # -e fails -d. Refuse only an entry that is unsafe on a second look too.
  if _send_lock_entry_unsafe "$lock_dir" && _send_lock_entry_unsafe "$lock_dir"; then
    echo "ERROR: Refusing unsafe send lock: $lock_dir" >&2
    return 1
  fi
  while [ "$elapsed" -lt "$timeout_ms" ]; do
    # mkdir success alone does not prove ownership; the pid claim does.
    if mkdir "$lock_dir" 2>/dev/null; then
      claim=0; _session_chat_claim_lock "$lock_dir" || claim=$?
      case "$claim" in
        0) return 0 ;;
        2)
          echo "ERROR: could not record the send-lock holder pid in $lock_dir." >&2
          return 1
          ;;
      esac
    fi

    pid=""
    [ -f "$lock_dir/pid" ] && pid=$(cat "$lock_dir/pid" 2>/dev/null || true)
    if [ -n "$pid" ] && ! process_is_alive "$pid"; then
      # Stale holder: take it over in place (see _session_chat_reclaim_lock).
      _session_chat_reclaim_lock "$lock_dir" "$pid" && return 0
    fi

    # Holder changed => the queue is moving; reset patience so legitimate
    # fan-in of many senders to one pane never trips the auto-sized timeout.
    # When the user sets SESSION_CHAT_LOCK_TIMEOUT_MS, treat it as a hard cap.
    if [ "$explicit_timeout" = "0" ] && [ -n "$pid" ] && [ "$pid" != "$last_owner" ]; then
      last_owner="$pid"
      elapsed=0
    fi

    sleep 0.05
    elapsed=$((elapsed + 50))
  done

  echo "ERROR: timed out waiting for send lock for $pane_id after ${timeout_ms}ms." >&2
  return 1
}

release_send_lock() {
  local lock_dir="$1"
  # Best effort, as callers expect: a lock this process cannot release keeps
  # its pid, which goes stale when the process exits, and the next sender
  # takes it over.
  _session_chat_release_lock "$lock_dir" || true
}

# --- Durable per-recipient inbox (delivery fallback) ---
# Every message is enqueued BEFORE the live paste. A successful paste delivers
# it live and the entry is removed; a failed paste (busy recipient) leaves the
# entry so the recipient's UserPromptSubmit/Stop hooks recover it later.
# Records are single-line TAB-separated. Canonical layout:
#   <id>\t<type>\t<from>\t<ready_at>\tp<prio>:x<expires_ms>\t<payload>
#   type=send     -> payload = the (single-line) message text
#   type=dispatch -> payload = the trusted msg file path
#   prio          -> 0 normal, 1 high; high rows surface first during recovery
#   expires_ms    -> 0 never; expired rows are dropped without surfacing
# Legacy rows (no meta column, or no ready_at column) parse as normal-priority,
# never-expiring, ready-now.
# Each new record carries a ready-at timestamp so an in-flight live send gets a
# grace window to win before the recipient hook surfaces the durable fallback.
# A per-recipient "recent ids" ledger (TTL'd) dedups across turns so a queued
# entry and its later live paste never both surface.

queue_file_for() {
  local name="$1"
  local messages_dir="${2:-$MESSAGES_DIR}"
  local safe
  safe=$(printf '%s' "$name" | tr -c 'a-zA-Z0-9._-' '_')
  printf '%s/queue/%s.tsv\n' "$messages_dir" "$safe"
}

recent_file_for() {
  local name="$1"
  local messages_dir="${2:-$MESSAGES_DIR}"
  local safe
  safe=$(printf '%s' "$name" | tr -c 'a-zA-Z0-9._-' '_')
  printf '%s/queue/.recent-%s.tsv\n' "$messages_dir" "$safe"
}

queue_recovery_delay_ms() {
  local send_budget default_lock_budget default_delay
  send_budget=$(per_send_budget_ms)
  default_lock_budget=$(normalize_positive_int "${SESSION_CHAT_LOCK_TIMEOUT_MS:-$((send_budget * 4))}" "$((send_budget * 4))")
  default_delay=$((default_lock_budget + send_budget + 1000))
  normalize_positive_int "${SESSION_CHAT_QUEUE_RECOVERY_GRACE_MS:-$default_delay}" "$default_delay"
}

recent_id_ttl_ms() {
  normalize_positive_int "${SESSION_CHAT_RECENT_ID_TTL_MS:-600000}" 600000
}

queue_ready_at_ms() {
  printf '%s\n' "$(( $(now_ms) + $(queue_recovery_delay_ms) ))"
}

# parse_queue_record <line> — fills QR_ID QR_TYPE QR_FROM QR_READY QR_PRIO
# QR_EXPIRES QR_PAYLOAD from any record vintage. Returns 1 on blank lines.
# Canonical layout: <id>\t<type>\t<from>\t<ready_at>\tp<prio>:x<expires>\t<payload>
# The meta column is identified by its strict p<0|1>:x<digits> shape, so a
# legacy payload sitting in that position cannot be mistaken for it.
parse_queue_record() {
  local line="$1"
  QR_ID=""; QR_TYPE=""; QR_FROM=""; QR_READY=0; QR_PRIO=0; QR_EXPIRES=0; QR_PAYLOAD=""
  [ -n "$line" ] || return 1
  local f5="" rest=""
  IFS=$'\t' read -r QR_ID QR_TYPE QR_FROM QR_READY f5 rest <<<"$line"
  [ -n "$QR_ID" ] || return 1
  if ! is_nonnegative_int "$QR_READY"; then
    # Legacy 4-field row: no ready_at column; everything after <from> is payload.
    QR_PAYLOAD="$QR_READY"
    [ -n "$f5" ] && QR_PAYLOAD="${QR_PAYLOAD}	${f5}"
    [ -n "$rest" ] && QR_PAYLOAD="${QR_PAYLOAD}	${rest}"
    QR_READY=0
    return 0
  fi
  # Numeric column 4 with nothing after it: enqueue never writes an empty
  # payload, so this can only be a legacy 4-field row whose payload happens
  # to be all digits — treat the number as payload, not ready_at.
  if [ -z "$f5" ] && [ -z "$rest" ]; then
    QR_PAYLOAD="$QR_READY"
    QR_READY=0
    return 0
  fi
  if [[ "$f5" =~ ^p[01]:x[0-9]+$ ]]; then
    QR_PRIO="${f5#p}"; QR_PRIO="${QR_PRIO%%:*}"
    QR_EXPIRES="${f5#*x}"
    QR_PAYLOAD="$rest"
  else
    # Legacy 5-field row: payload starts at column 5.
    QR_PAYLOAD="$f5"
    [ -n "$rest" ] && QR_PAYLOAD="${QR_PAYLOAD}	${rest}"
  fi
  return 0
}

emit_queue_record() {
  # emit_queue_record <id> <type> <from> <ready> <prio> <expires> <payload>
  printf '%s\t%s\t%s\t%s\tp%s:x%s\t%s\n' "$1" "$2" "$3" "$4" "$5" "$6" "$7"
}

queue_priority_value() {
  case "${SESSION_CHAT_PRIORITY:-normal}" in
    high|1) printf '1' ;;
    *) printf '0' ;;
  esac
}

queue_expires_at_ms() {
  local ttl
  ttl=$(normalize_positive_int "${SESSION_CHAT_TTL_MS:-0}" 0)
  if [ "$ttl" -gt 0 ]; then
    printf '%s' "$(( $(now_ms) + ttl ))"
  else
    printf '0'
  fi
}

prune_recent_ids_unlocked() {
  local recipient="$1" now="$2"
  local messages_dir="${3:-$MESSAGES_DIR}"
  local rf tmp
  rf=$(recent_file_for "$recipient" "$messages_dir")
  _require_private_message_file_or_absent "$rf" || return 1
  [ -f "$rf" ] || return 0
  tmp=$(_message_temp_file "$rf") || return 1
  awk -F'\t' -v now="$now" '$1 != "" && $2 ~ /^[0-9]+$/ && $2 > now' "$rf" > "$tmp" 2>/dev/null || true
  mv -f "$tmp" "$rf" 2>/dev/null || rm -f "$tmp" 2>/dev/null
}

recent_ids_unlocked() {
  local recipient="$1"
  local messages_dir="${2:-$MESSAGES_DIR}"
  local rf
  rf=$(recent_file_for "$recipient" "$messages_dir")
  _require_private_message_file_or_absent "$rf" || return 1
  [ -f "$rf" ] || return 0
  awk -F'\t' '$1 != "" { print $1 }' "$rf" 2>/dev/null || true
}

mark_recent_id_unlocked() {
  local recipient="$1" id="$2" now="$3"
  local messages_dir="${4:-$MESSAGES_DIR}"
  [ -n "$recipient" ] && [ -n "$id" ] || return 0
  local rf expires tmp
  rf=$(recent_file_for "$recipient" "$messages_dir")
  _require_private_message_dir "$(dirname "$rf")" || return 1
  _require_private_message_file_or_absent "$rf" || return 1
  expires=$((now + $(recent_id_ttl_ms)))
  tmp=$(_message_temp_file "$rf") || return 1
  awk -F'\t' -v id="$id" '$1 != id' "$rf" > "$tmp" 2>/dev/null || true
  mv -f "$tmp" "$rf" 2>/dev/null || rm -f "$tmp" 2>/dev/null
  printf '%s\t%s\n' "$id" "$expires" >> "$rf"
}

recent_id_seen() {
  local recipient="$1" id="$2"
  [ -n "$recipient" ] && [ -n "$id" ] || return 1
  ensure_messages_dir || return 1
  local lock now found=1
  lock=$(queue_lock_path "$recipient")
  acquire_send_lock "$lock" "queue:${recipient}" || return 1
  now=$(now_ms)
  prune_recent_ids_unlocked "$recipient" "$now"
  if recent_ids_unlocked "$recipient" | grep -Fx "$id" >/dev/null 2>&1; then
    found=0
  fi
  release_send_lock "$lock"
  return "$found"
}

mark_recent_id() {
  local recipient="$1" id="$2"
  [ -n "$recipient" ] && [ -n "$id" ] || return 0
  ensure_messages_dir || return 1
  local lock now
  lock=$(queue_lock_path "$recipient")
  acquire_send_lock "$lock" "queue:${recipient}" || return 1
  now=$(now_ms)
  prune_recent_ids_unlocked "$recipient" "$now"
  mark_recent_id_unlocked "$recipient" "$id" "$now"
  release_send_lock "$lock"
}

# Atomic check-and-mark: prune expired ids, test whether <id> was already
# surfaced, and (only if fresh) mark it — all under one queue lock, so two
# surfacing paths can never both claim the same id (the separate seen+mark
# pair leaves a gap between lock releases).
# Returns 0 if already seen (caller must NOT surface), 1 if fresh (now marked).
# Lock-acquisition failure returns 1: surfacing twice beats losing a message.
recent_id_seen_or_mark() {
  local recipient="$1" id="$2"
  [ -n "$recipient" ] && [ -n "$id" ] || return 1
  ensure_messages_dir || return 1
  local lock now seen=1
  lock=$(queue_lock_path "$recipient")
  acquire_send_lock "$lock" "queue:${recipient}" || return 1
  now=$(now_ms)
  prune_recent_ids_unlocked "$recipient" "$now"
  if recent_ids_unlocked "$recipient" | grep -Fx "$id" >/dev/null 2>&1; then
    seen=0
  else
    mark_recent_id_unlocked "$recipient" "$id" "$now"
  fi
  release_send_lock "$lock"
  return "$seen"
}

enqueue_message() {
  local recipient="$1" id="$2" type="$3" from="$4" payload="$5"
  local messages_dir="${6:-$MESSAGES_DIR}"
  ensure_messages_dir "$messages_dir" || return 1
  local qf lock ready_at
  qf=$(queue_file_for "$recipient" "$messages_dir")
  _require_private_message_dir "$(dirname "$qf")" || return 1
  _require_private_message_file_or_absent "$qf" || return 1
  ready_at=$(queue_ready_at_ms)
  lock=$(queue_lock_path "$recipient" "$messages_dir")
  acquire_send_lock "$lock" "queue:${recipient}" || return 1
  _require_private_message_file_or_absent "$qf" || { release_send_lock "$lock"; return 1; }
  emit_queue_record "$id" "$type" "$from" "$ready_at" "$(queue_priority_value)" "$(queue_expires_at_ms)" "$payload" >> "$qf"
  release_send_lock "$lock"
}

dequeue_message_id() {
  local recipient="$1" id="$2"
  local messages_dir="${3:-$MESSAGES_DIR}"
  local qf lock tmp
  qf=$(queue_file_for "$recipient" "$messages_dir")
  _require_private_message_file_or_absent "$qf" || return 1
  [ -f "$qf" ] || return 0
  lock=$(queue_lock_path "$recipient" "$messages_dir")
  acquire_send_lock "$lock" "queue:${recipient}" || return 1
  _require_private_message_file_or_absent "$qf" || { release_send_lock "$lock"; return 1; }
  tmp=$(_message_temp_file "$qf") || { release_send_lock "$lock"; return 1; }
  awk -F'\t' -v id="$id" '$1 != id' "$qf" > "$tmp" 2>/dev/null || true
  mv -f "$tmp" "$qf" 2>/dev/null || rm -f "$tmp" 2>/dev/null
  release_send_lock "$lock"
}

mark_message_ready() {
  local recipient="$1" id="$2"
  local messages_dir="${3:-$MESSAGES_DIR}"
  local qf lock tmp now line
  qf=$(queue_file_for "$recipient" "$messages_dir")
  _require_private_message_file_or_absent "$qf" || return 1
  [ -f "$qf" ] || return 0
  lock=$(queue_lock_path "$recipient" "$messages_dir")
  acquire_send_lock "$lock" "queue:${recipient}" || return 1
  _require_private_message_file_or_absent "$qf" || { release_send_lock "$lock"; return 1; }
  tmp=$(_message_temp_file "$qf") || { release_send_lock "$lock"; return 1; }
  now=$(now_ms)
  : > "$tmp"
  while IFS= read -r line; do
    parse_queue_record "$line" || continue
    if [ "$QR_ID" = "$id" ]; then
      emit_queue_record "$QR_ID" "$QR_TYPE" "$QR_FROM" "$now" "$QR_PRIO" "$QR_EXPIRES" "$QR_PAYLOAD" >> "$tmp"
    else
      emit_queue_record "$QR_ID" "$QR_TYPE" "$QR_FROM" "$QR_READY" "$QR_PRIO" "$QR_EXPIRES" "$QR_PAYLOAD" >> "$tmp"
    fi
  done < "$qf"
  mv -f "$tmp" "$qf" 2>/dev/null || rm -f "$tmp" 2>/dev/null
  release_send_lock "$lock"
}

# claim_inbox_ids <recipient_name> <space-separated ids>: atomically remove
# exactly the rows whose ids were already emitted by the incoming hook, and
# mark every listed id recent even when its durable row was concurrently
# removed (or never existed, as with a live-only paste). Expired rows are also
# pruned under the same lock as normal TTL maintenance. Call this only AFTER a
# successful hook emit: a crash before the claim can then duplicate a message
# on the next hook, but can never lose one.
claim_inbox_ids() {
  local recipient="$1"
  local claim_ids="$2"
  [ -n "$recipient" ] || return 0
  [ -n "${claim_ids// /}" ] || return 0
  ensure_messages_dir || return 1

  local qf lock now tmp line claim_id
  qf=$(queue_file_for "$recipient")
  _require_private_message_file_or_absent "$qf" || return 1
  lock=$(queue_lock_path "$recipient")
  acquire_send_lock "$lock" "queue:${recipient}" || return 1
  _require_private_message_file_or_absent "$qf" || { release_send_lock "$lock"; return 1; }
  now=$(now_ms)
  prune_recent_ids_unlocked "$recipient" "$now"

  # Mark the full emitted set, including a LIVE_ID whose queue copy is absent.
  # IDs are generated as lowercase hex; ignore malformed legacy values rather
  # than letting whitespace or glob characters affect this loop.
  while IFS= read -r claim_id; do
    case "$claim_id" in
      ''|*[!a-f0-9]*) continue ;;
    esac
    mark_recent_id_unlocked "$recipient" "$claim_id" "$now"
  done < <(printf '%s\n' "$claim_ids" | tr ' ' '\n')

  if [ -f "$qf" ]; then
    tmp=$(_message_temp_file "$qf") || { release_send_lock "$lock"; return 1; }
    : > "$tmp"
    while IFS= read -r line; do
      parse_queue_record "$line" || continue
      case " $claim_ids " in *" $QR_ID "*) continue ;; esac
      if [ "$QR_EXPIRES" -gt 0 ] && [ "$QR_EXPIRES" -le "$now" ]; then
        mark_recent_id_unlocked "$recipient" "$QR_ID" "$now"
        continue
      fi
      emit_queue_record "$QR_ID" "$QR_TYPE" "$QR_FROM" "$QR_READY" "$QR_PRIO" "$QR_EXPIRES" "$QR_PAYLOAD" >> "$tmp"
    done < "$qf"
    mv -f "$tmp" "$qf" 2>/dev/null || {
      rm -f "$tmp" 2>/dev/null
      release_send_lock "$lock"
      return 1
    }
  fi
  release_send_lock "$lock"
}

# drain_inbox <skip_ids> <recipient_name>: print queued records whose id is not
# in the space-separated <skip_ids>, then remove every surfaced/skipped id.
# High-priority rows surface before normal ones; expired rows drop unsurfaced.
drain_inbox() {
  local skip_ids="$1"
  local recipient="$2"
  [ -n "$recipient" ] || return 0
  local qf lock now recent_ids
  qf=$(queue_file_for "$recipient")
  _require_private_message_file_or_absent "$qf" || return 1
  [ -f "$qf" ] || return 0
  lock=$(queue_lock_path "$recipient")
  acquire_send_lock "$lock" "queue:${recipient}" || return 0
  _require_private_message_file_or_absent "$qf" || { release_send_lock "$lock"; return 1; }
  now=$(now_ms)
  prune_recent_ids_unlocked "$recipient" "$now"
  recent_ids=$(recent_ids_unlocked "$recipient" | tr '\n' ' ')
  local remove_ids="" line pass_prio
  for pass_prio in 1 0; do
    while IFS= read -r line; do
      parse_queue_record "$line" || continue
      [ "$QR_PRIO" = "$pass_prio" ] || continue
      case " $skip_ids $remove_ids " in
        *" $QR_ID "*)
          mark_recent_id_unlocked "$recipient" "$QR_ID" "$now"
          remove_ids="$remove_ids $QR_ID"
          continue
          ;;
      esac
      case " $recent_ids " in
        *" $QR_ID "*)
          remove_ids="$remove_ids $QR_ID"
          continue
          ;;
      esac
      # Past its TTL: the sender's relevance window closed; drop unsurfaced.
      if [ "$QR_EXPIRES" -gt 0 ] && [ "$QR_EXPIRES" -le "$now" ]; then
        mark_recent_id_unlocked "$recipient" "$QR_ID" "$now"
        remove_ids="$remove_ids $QR_ID"
        continue
      fi
      if [ "$QR_READY" -gt "$now" ]; then
        continue
      fi
      printf '%s\t%s\t%s\t%s\n' "$QR_ID" "$QR_TYPE" "$QR_FROM" "$QR_PAYLOAD"
      mark_recent_id_unlocked "$recipient" "$QR_ID" "$now"
      remove_ids="$remove_ids $QR_ID"
    done < "$qf"
  done
  local tmp
  tmp=$(_message_temp_file "$qf") || { release_send_lock "$lock"; return 1; }
  : > "$tmp"
  while IFS= read -r line; do
    parse_queue_record "$line" || continue
    case " $skip_ids $remove_ids " in *" $QR_ID "*) continue ;; esac
    emit_queue_record "$QR_ID" "$QR_TYPE" "$QR_FROM" "$QR_READY" "$QR_PRIO" "$QR_EXPIRES" "$QR_PAYLOAD" >> "$tmp"
  done < "$qf"
  mv -f "$tmp" "$qf" 2>/dev/null || rm -f "$tmp" 2>/dev/null
  release_send_lock "$lock"
}

# inbox_candidates <skip_ids> <recipient_name>: print a read-only, priority-
# ordered snapshot of rows that are currently eligible to surface. The caller
# may render these rows and choose a context-sized subset before claiming them
# with claim_inbox_ids after a successful emit. Keeping selection separate from
# mutation prevents a hook from deleting fan-in rows that would only be hidden
# by output truncation, or selected rows when output itself fails.
inbox_candidates() {
  local skip_ids="$1"
  local recipient="$2"
  [ -n "$recipient" ] || return 0
  local qf lock now recent_ids recent_file line pass_prio
  qf=$(queue_file_for "$recipient")
  _require_private_message_file_or_absent "$qf" || return 1
  [ -f "$qf" ] || return 0
  lock=$(queue_lock_path "$recipient")
  acquire_send_lock "$lock" "queue:${recipient}" || return 0
  _require_private_message_file_or_absent "$qf" || { release_send_lock "$lock"; return 1; }
  now=$(now_ms)
  recent_file=$(recent_file_for "$recipient")
  _require_private_message_file_or_absent "$recent_file" || { release_send_lock "$lock"; return 1; }
  recent_ids=""
  if [ -f "$recent_file" ]; then
    recent_ids=$(awk -F'\t' -v now="$now" '$1 != "" && $2 ~ /^[0-9]+$/ && $2 > now { print $1 }' "$recent_file" 2>/dev/null | tr '\n' ' ')
  fi
  for pass_prio in 1 0; do
    while IFS= read -r line; do
      parse_queue_record "$line" || continue
      [ "$QR_PRIO" = "$pass_prio" ] || continue
      case " $skip_ids " in *" $QR_ID "*) continue ;; esac
      case " $recent_ids " in *" $QR_ID "*) continue ;; esac
      if [ "$QR_EXPIRES" -gt 0 ] && [ "$QR_EXPIRES" -le "$now" ]; then
        continue
      fi
      [ "$QR_READY" -le "$now" ] || continue
      printf '%s\t%s\t%s\t%s\n' "$QR_ID" "$QR_TYPE" "$QR_FROM" "$QR_PAYLOAD"
    done < "$qf"
  done
  release_send_lock "$lock"
}

# drain_inbox_ids <claim_ids> <skip_ids> <recipient_name>: atomically claim
# only the eligible IDs selected from inbox_candidates. Rows claimed by a
# concurrent hook are not emitted twice; unclaimed ready rows remain queued.
# Skipped, recently surfaced, and expired rows retain drain_inbox semantics.
drain_inbox_ids() {
  local claim_ids="$1"
  local skip_ids="$2"
  local recipient="$3"
  [ -n "$recipient" ] || return 0
  local qf lock now recent_ids remove_ids line pass_prio tmp
  qf=$(queue_file_for "$recipient")
  _require_private_message_file_or_absent "$qf" || return 1
  [ -f "$qf" ] || return 0
  lock=$(queue_lock_path "$recipient")
  acquire_send_lock "$lock" "queue:${recipient}" || return 0
  _require_private_message_file_or_absent "$qf" || { release_send_lock "$lock"; return 1; }
  now=$(now_ms)
  prune_recent_ids_unlocked "$recipient" "$now"
  recent_ids=$(recent_ids_unlocked "$recipient" | tr '\n' ' ')
  remove_ids=""
  for pass_prio in 1 0; do
    while IFS= read -r line; do
      parse_queue_record "$line" || continue
      [ "$QR_PRIO" = "$pass_prio" ] || continue
      case " $skip_ids $remove_ids " in
        *" $QR_ID "*)
          mark_recent_id_unlocked "$recipient" "$QR_ID" "$now"
          remove_ids="$remove_ids $QR_ID"
          continue
          ;;
      esac
      case " $recent_ids " in
        *" $QR_ID "*)
          remove_ids="$remove_ids $QR_ID"
          continue
          ;;
      esac
      if [ "$QR_EXPIRES" -gt 0 ] && [ "$QR_EXPIRES" -le "$now" ]; then
        mark_recent_id_unlocked "$recipient" "$QR_ID" "$now"
        remove_ids="$remove_ids $QR_ID"
        continue
      fi
      [ "$QR_READY" -le "$now" ] || continue
      case " $claim_ids " in *" $QR_ID "*) ;; *) continue ;; esac
      printf '%s\t%s\t%s\t%s\n' "$QR_ID" "$QR_TYPE" "$QR_FROM" "$QR_PAYLOAD"
      mark_recent_id_unlocked "$recipient" "$QR_ID" "$now"
      remove_ids="$remove_ids $QR_ID"
    done < "$qf"
  done
  tmp=$(_message_temp_file "$qf") || { release_send_lock "$lock"; return 1; }
  : > "$tmp"
  while IFS= read -r line; do
    parse_queue_record "$line" || continue
    case " $skip_ids $remove_ids " in *" $QR_ID "*) continue ;; esac
    emit_queue_record "$QR_ID" "$QR_TYPE" "$QR_FROM" "$QR_READY" "$QR_PRIO" "$QR_EXPIRES" "$QR_PAYLOAD" >> "$tmp"
  done < "$qf"
  mv -f "$tmp" "$qf" 2>/dev/null || rm -f "$tmp" 2>/dev/null
  release_send_lock "$lock"
}

# --- Outbound ledger (reply correlation) ---
# Append-only TSVs in *this* runtime's messages dir, written with single
# O_APPEND printf calls (atomic for short lines). Readers tolerate a partial
# view; the occasional lost row under a concurrent trim is acceptable — this
# ledger powers /check-replies reporting, not delivery.
#   sent-log.tsv:    <ts_ms>\t<id>\t<from>\t<to>\t<type>\t<delivery>\t<excerpt>\t<task_id>
#   replies-log.tsv: <ts_ms>\t<reply_to_id>\t<from>\t<task_id>\t<recipient>\t<incoming_id>
# Older rows have 7 sent columns (no task_id) and 3 reply columns (no task,
# recipient or incoming id); readers key on the field count and never assume the
# newer columns exist. <recipient> is the pane that RECEIVED the reply (the hook's
# own name); /check-replies verifies it against the original request's sender.

sent_log_file() { printf '%s/sent-log.tsv' "$MESSAGES_DIR"; }
replies_log_file() { printf '%s/replies-log.tsv' "$MESSAGES_DIR"; }

log_excerpt() {
  printf '%s' "$1" | tr '\t\n\r' '   ' | cut -c1-80
}

trim_log_file() {
  local f="$1"
  local max=5000 keep=2500
  [ -f "$f" ] || return 0
  local lines
  lines=$(wc -l < "$f" 2>/dev/null | tr -d ' ')
  is_nonnegative_int "$lines" || return 0
  [ "$lines" -gt "$max" ] || return 0
  local tmp
  tmp=$(_message_temp_file "$f") || return 0
  tail -n "$keep" "$f" > "$tmp" 2>/dev/null && mv -f "$tmp" "$f" 2>/dev/null || rm -f "$tmp" 2>/dev/null
}

log_sent_message() {
  # log_sent_message <id> <from> <to> <type> <delivery> <excerpt-source>
  local id="$1" from="$2" to="$3" type="$4" delivery="$5"
  local excerpt slf task=""
  excerpt=$(log_excerpt "$6")
  # Read task association from the leading envelope, including --task.
  if parse_reply_envelope "$6"; then task="$ENV_TASK"; fi
  ensure_messages_dir || return 0
  slf=$(sent_log_file)
  # Never append the outbound ledger through a redirected leaf.
  _require_private_message_file_or_absent "$slf" || return 0
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
    "$(now_ms)" "$id" "$from" "$to" "$type" "$delivery" "$excerpt" "$task" >> "$slf" 2>/dev/null || true
  trim_log_file "$slf"
  archive_message "out" "$to" "$type" "$id" "$6"
}

# --- Leading reply envelope ---
# A message body may START with an envelope: an optional [re:<hex8-16>] then an
# optional [task:<id>], single-space separated, in that fixed order. Only this
# leading run is ever interpreted. A [re:...] or [task:...] anywhere later in the
# body is ordinary quoted text: it never correlates, conflicts, or gets rewritten.

# parse_reply_envelope <body> [truncated] — fills ENV_RE, ENV_TASK and ENV_REST
# (the body after the envelope; empty when there is none). Consumes the FULL
# leading run of well-formed tokens before deciding, then returns 1 with ENV_ERR
# set (and ENV_RE / ENV_TASK cleared) when the run is unusable:
#   - two different [re:] ids, or two different [task:] ids   (conflict)
#   - a [re:] after a [task:]                                  (reordered)
# Identical repeated tokens collapse to one. A token must be followed by a space,
# whitespace or the end of the body; one glued to following text, or a malformed
# [re:]/[task:], ends the run and is left in ENV_REST verbatim.
# With <truncated>=1 the input is only a PREFIX of a longer body (the read stopped
# at a byte budget), so its end is not a boundary: the run counts as decided only
# when it ended strictly inside the bytes read, at text that cannot grow into a
# token. If the prefix ends at (or inside) a token, or right after a token's
# separator, the full run is unknown and this returns 1 with ENV_UNDECIDED=1 — a
# caller must then record nothing.
parse_reply_envelope() {
  local rest="$1" truncated="${2:-0}" kind val after term
  ENV_RE=""; ENV_TASK=""; ENV_REST=""; ENV_ERR=""; ENV_UNDECIDED=0
  while :; do
    if [[ "$rest" =~ ^\[re:([a-f0-9]{8,16})\] ]]; then
      kind="re"
    elif [[ "$rest" =~ ^\[task:([a-zA-Z0-9_-]+)\] ]]; then
      kind="task"
    else
      break
    fi
    val="${BASH_REMATCH[1]}"
    after="${rest:${#BASH_REMATCH[0]}}"
    case "$after" in
      '') term="end" ;;
      ' '*) term="space" ;;
      [[:space:]]*) term="ws" ;;
      *) break ;;
    esac
    if [ "$kind" = "re" ]; then
      if [ -n "$ENV_TASK" ]; then
        [ -n "$ENV_ERR" ] || ENV_ERR="[re:$val] follows a [task:] token (reordered envelope; the order is [re:] then [task:])"
      elif [ -n "$ENV_RE" ] && [ "$ENV_RE" != "$val" ]; then
        [ -n "$ENV_ERR" ] || ENV_ERR="conflicting [re:] tokens ([re:$ENV_RE] and [re:$val])"
      else
        ENV_RE="$val"
      fi
    else
      if [ -n "$ENV_TASK" ] && [ "$ENV_TASK" != "$val" ]; then
        [ -n "$ENV_ERR" ] || ENV_ERR="conflicting [task:] tokens ([task:$ENV_TASK] and [task:$val])"
      else
        ENV_TASK="$val"
      fi
    fi
    case "$term" in
      space) rest="${after# }" ;;
      ws) rest="$after"; break ;;
      *) rest=""; break ;;
    esac
  done
  ENV_REST="$rest"
  if [ "$truncated" = "1" ] && [ -z "$ENV_ERR" ]; then
    # The run is open at the end of the prefix when nothing follows the last
    # consumed token, a token is complete but touches the end, or the tail is a
    # proper start of a token ("[", "[re:aaa", "[task:abc" ... no closing yet).
    if [ -z "$rest" ] || [ "$rest" = "[" ] || [[ "$rest" =~ ^\[(r|re|re:[a-f0-9]{0,16}|t|ta|tas|task|task:[a-zA-Z0-9_-]*)$ ]] \
       || [[ "$rest" =~ ^\[re:[a-f0-9]{8,16}\]$ ]] || [[ "$rest" =~ ^\[task:[a-zA-Z0-9_-]+\]$ ]]; then
      # shellcheck disable=SC2034  # part of the parser's result contract
      ENV_UNDECIDED=1
      ENV_ERR="the envelope run reaches the end of the bytes read, so its full extent is unknown"
    fi
  fi
  if [ -n "$ENV_ERR" ]; then
    ENV_RE=""; ENV_TASK=""
    return 1
  fi
  return 0
}

# Compose the leading envelope onto a message. <reply_id> and <task_id> are
# either empty or validated here (8-16 lowercase hex / [a-zA-Z0-9_-]+). Only the
# message's EXISTING LEADING envelope is inspected and normalized (same-id
# duplicates collapse to one, the order is re-before-task); tokens later in the
# body are left untouched. A leading token for a DIFFERENT id, or a malformed
# leading run (conflict/reorder), is refused rather than silently resolved.
# Prints the message on stdout; on any refusal prints an error to stderr and
# returns 1 WITHOUT printing a message, so callers can fail closed.
apply_envelope() {
  local id="$1" task="$2" message="$3"
  if [ -n "$id" ] && ! printf '%s' "$id" | grep -qE '^[a-f0-9]{8,16}$'; then
    echo "ERROR: --reply-to expects an 8-16 char lowercase hex message id (got '$id')." >&2
    return 1
  fi
  if [ -n "$task" ] && ! [[ "$task" =~ ^[a-zA-Z0-9_-]+$ ]]; then
    echo "ERROR: --task expects a task id of letters, digits, _ and - (got '$task')." >&2
    return 1
  fi
  if ! parse_reply_envelope "$message"; then
    echo "ERROR: message starts with an unusable correlation envelope: $ENV_ERR." >&2
    return 1
  fi
  local re_out="$ENV_RE" task_out="$ENV_TASK" rest="$ENV_REST"
  if [ -n "$id" ]; then
    if [ -n "$re_out" ] && [ "$re_out" != "$id" ]; then
      echo "ERROR: message already carries a conflicting correlation token ([re:$re_out]); refusing to add [re:$id]." >&2
      return 1
    fi
    re_out="$id"
  fi
  if [ -n "$task" ]; then
    if [ -n "$task_out" ] && [ "$task_out" != "$task" ]; then
      echo "ERROR: message already carries a conflicting task token ([task:$task_out]); refusing to add [task:$task]." >&2
      return 1
    fi
    task_out="$task"
  fi
  local env=""
  [ -n "$re_out" ] && env="[re:$re_out]"
  [ -n "$task_out" ] && env="${env:+$env }[task:$task_out]"
  case "$rest" in
    '') printf '%s' "$env" ;;
    [[:space:]]*) printf '%s%s' "$env" "$rest" ;;
    *) printf '%s %s' "$env" "$rest" ;;
  esac
}

# apply_reply_to <id> <message> — the reply-only form of apply_envelope.
apply_reply_to() {
  apply_envelope "$1" "" "$2"
}

# --- Incoming body normalization ---
# The envelope is only meaningful at the start of the message BODY, but what the
# hook sees is wrapped in transport framing. detect-incoming-message.sh reduces
# each supported form to a bound (sender, id, body) triple ONCE, from a single
# authoritative text, before anything here runs; nothing ever searches the raw
# input for a [re:] token:
#   live send     the "prompt" string of the provider hook JSON (or raw pasted
#                 text) must START with one [from:NAME pane:%N id:HEX] header; the
#                 body is what follows it
#   queued send   the queue row payload IS the body
#   dispatch file the file contents ARE the body (see log_reply_ids_from_file)
# A live dispatch notification has no body: its envelope is read from the
# trusted file named in that same header.

# log_reply_ids <from> <body> [recipient] [incoming_id] [truncated] — record the leading
# [re:<id>] of <body> (already normalized: see above) as a reply from <from>,
# with its optional [task:] association, the receiving pane <recipient> and the
# incoming message's own transport id. A refused (conflicting/reordered) or
# re-less envelope records nothing. The bracketed form is required: a bare "re:"
# inside an arbitrary word (e.g. "more:<hex>") never registers as a reply.
# <truncated>=1 says <body> is only a read-limited prefix (see
# parse_reply_envelope): an envelope whose extent is not known records nothing.
log_reply_ids() {
  local from="$1" body="$2" recipient="${3:-}" incoming_id="${4:-}" truncated="${5:-0}"
  [ -n "$from" ] || return 0
  parse_reply_envelope "$body" "$truncated" || return 0
  [ -n "$ENV_RE" ] || return 0
  local rf
  rf=$(replies_log_file)
  ensure_messages_dir || return 0
  # Never append the replies ledger through a redirected leaf.
  _require_private_message_file_or_absent "$rf" || return 0
  [[ "$incoming_id" =~ ^[a-f0-9]{8,16}$ ]] || incoming_id=""
  recipient=$(printf '%s' "$recipient" | tr '\t\n\r' '   ')
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$(now_ms)" "$ENV_RE" "$from" "$ENV_TASK" "$recipient" "$incoming_id" >> "$rf" 2>/dev/null || true
  trim_log_file "$rf"
}

log_reply_ids_from_file() {
  # log_reply_ids_from_file <from> <file> [recipient] [incoming_id] — correlate the
  # leading envelope of a dispatched task body. Dispatch queue rows store only the
  # file path (not the body), so live AND queued dispatch replies are correlated by
  # reading a bounded prefix of the file here (the file contents ARE the body).
  # The caller MUST have already validated the file as trusted
  # (trusted_message_file) before calling this — we read its contents, so an
  # untrusted/symlinked path must never reach it.
  #
  # Only a bounded prefix is read, to cap cost and blast radius for a large or
  # hostile body. Override with the byte budget SESSION_CHAT_REPLY_SCAN_BYTES
  # (default 4096). A prefix does NOT always contain the whole envelope: when the
  # file is longer than the budget the parser is told so, and an envelope run
  # that is not decided strictly inside the bytes read records no correlation.
  local from="$1" file="$2" recipient="${3:-}" incoming_id="${4:-}"
  [ -n "$from" ] || return 0
  [ -f "$file" ] || return 0
  local bytes prefix size truncated=0
  bytes=$(normalize_positive_int "${SESSION_CHAT_REPLY_SCAN_BYTES:-4096}" 4096)
  size=$(wc -c < "$file" 2>/dev/null | tr -d ' ')
  is_nonnegative_int "$size" || return 0
  [ "$size" -gt "$bytes" ] && truncated=1
  prefix=$(head -c "$bytes" "$file" 2>/dev/null) || return 0
  [ -n "$prefix" ] || return 0
  log_reply_ids "$from" "$prefix" "$recipient" "$incoming_id" "$truncated"
}

# --- Message archive (search) ---
# Daily TSVs under $MESSAGES_DIR/archive/<YYYY-MM-DD>.tsv:
#   <ts_ms>\t<direction in|out>\t<peer>\t<type>\t<id>\t<excerpt 200ch>
# Written best-effort on every send and on every surfaced incoming message;
# message-search greps these (plus dispatch file bodies). Files older than
# the retention window are pruned opportunistically on append.

archive_retention_days() {
  normalize_positive_int "${SESSION_CHAT_ARCHIVE_RETENTION_DAYS:-30}" 30
}

archive_message() {
  # archive_message <direction> <peer> <type> <id> <text>
  local direction="$1" peer="$2" type="$3" id="$4" text="$5"
  local dir day f
  ensure_messages_dir || return 0
  dir="$MESSAGES_DIR/archive"
  _require_private_message_dir "$dir" || return 0
  day=$(date +%Y-%m-%d 2>/dev/null) || return 0
  f="$dir/${day}.tsv"
  _require_private_message_file_or_absent "$f" || return 0
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$(now_ms)" "$direction" "$peer" "$type" "$id" \
    "$(printf '%s' "$text" | tr '\t\n\r' '   ' | cut -c1-200)" >> "$f" 2>/dev/null || true
  find "$dir" -name '*.tsv' -type f -mtime +"$(archive_retention_days)" -delete 2>/dev/null || true
}

# Single paste→verify→Enter→submit-check attempt. Returns 0 submitted (or
# unverifiable on a screen with no known composer), 2 retryable (paste failed
# or never landed; partial input cleared), 1 Enter itself failed, 4 landed but
# still unsubmitted after one extra Enter (text left staged).
send_text_once() {
  local pane_id="$1"
  local text="$2"
  local marker_supplied="${3+x}"
  local marker="${3:-$text}"
  local settle_ms="${SESSION_CHAT_SETTLE_MS:-300}"
  local paste_placeholders_before=0
  local verify_submit=0
  if [ "${SESSION_CHAT_SKIP_VERIFY:-}" != "1" ]; then
    paste_placeholders_before=$(capture_paste_placeholder_count "$pane_id")
  fi
  # Literal mode + split text/Enter for TUI safety (smux pattern).
  # A failed paste is RETRYABLE (return 2): clear any partial staging first so
  # the retry starts from a clean composer rather than duplicating text.
  if ! tmux send-keys -t "$pane_id" -l -- "$text"; then
    clear_partial_input "$pane_id"
    return 2
  fi

  if [ "${SESSION_CHAT_SKIP_VERIFY:-}" != "1" ]; then
    local timeout_ms="${SESSION_CHAT_VERIFY_TIMEOUT_MS:-4000}"
    local captured
    local attempts
    local i

    case "$timeout_ms" in
      ''|*[!0-9]*) timeout_ms=4000 ;;
    esac

    if [ -z "$marker_supplied" ] && [ "${#marker}" -gt 40 ]; then
      marker="${marker: -40}"
    fi

    # Wait for the END of the payload, not just the marker. Send and dispatch
    # lines carry id:<uid> in the header and again at the end. A payload that
    # reaches the TUI in two pieces shows the header's copy before the tail has
    # arrived, and an Enter sent then submits the header alone, or (Codex)
    # lands inside the tail's paste burst as a newline. Whitespace is ignored
    # so a tail the TUI wrapped across lines still matches.
    local tail="${text: -40}" landed=0
    attempts=$(( (timeout_ms + 49) / 50 ))
    i=0
    while [ "$i" -lt "$attempts" ]; do
      captured=$(tmux capture-pane -t "$pane_id" -p -S -200 2>/dev/null || true)
      if squashed_contains "$captured" "$marker" && squashed_contains "$captured" "$tail"; then
        landed=1
        break
      fi
      if [ "$(printf '%s\n' "$captured" | count_paste_placeholders)" -gt "$paste_placeholders_before" ]; then
        landed=2
        break
      fi
      sleep 0.05
      i=$((i + 1))
    done

    if [ "$landed" -eq 0 ]; then
      clear_partial_input "$pane_id"
      return 2
    fi
    # Check the submit only when the text is visibly inside a composer this
    # library recognizes; anywhere else (a shell, a paste placeholder, an
    # unknown TUI) there is nothing reliable to read, so keep the old contract.
    if [ "$landed" -eq 1 ] && [ "$(submit_verify_ms)" -gt 0 ] \
      && composer_holds "$pane_id" "$marker"; then
      verify_submit=1
    fi
  fi

  # Enter is the SUBMIT. If it fails, the text is staged but was never sent;
  # this is NON-retryable (return 1) — retrying the whole paste would duplicate
  # text in the composer. The caller (send_text -> send_message) must treat this
  # as a failed live send and leave the durable copy queued, never dequeue it.
  # Best-effort clear the staged (unsubmitted) text so it doesn't linger.
  if ! tmux send-keys -t "$pane_id" Enter; then
    clear_partial_input "$pane_id"
    return 1
  fi
  if [ "$verify_submit" -eq 1 ] && ! await_submit "$pane_id" "$marker" "$(submit_verify_ms)"; then
    # Still staged: the Enter most likely landed inside the TUI's paste burst
    # and became a newline. Let the burst window close, then press Enter ONCE
    # more. Never paste again: that would stage a second copy of the message.
    sleep_ms "$(submit_retry_delay_ms)"
    if ! tmux send-keys -t "$pane_id" Enter \
      || ! await_submit "$pane_id" "$marker" "$(submit_verify_ms)"; then
      return 4
    fi
  fi

  case "$settle_ms" in
    ''|*[!0-9]*) settle_ms=300 ;;
  esac
  sleep_ms "$settle_ms"
}

send_text() {
  local pane_id="$1"
  local text="$2"
  local marker_supplied="${3+x}"
  local marker="${3:-$text}"
  local retries
  local backoff_ms
  local max_attempts
  local attempt=1
  local status=0
  local lock_dir

  retries=$(normalize_positive_int "${SESSION_CHAT_SEND_RETRIES:-2}" 2)
  backoff_ms=$(normalize_positive_int "${SESSION_CHAT_RETRY_BACKOFF_MS:-200}" 200)
  max_attempts=$((retries + 1))
  lock_dir=$(send_lock_path "$pane_id") || return 1

  # Hold the send-lock across the ENTIRE retry sequence, not per-attempt: the
  # lock exists so concurrent senders don't interleave keystrokes, and that
  # guarantee must span the clear/backoff/retry gaps too — otherwise another
  # sender could paste a competing message into this pane between our attempts.
  acquire_send_lock "$lock_dir" "$pane_id" || return 1

  while [ "$attempt" -le "$max_attempts" ]; do
    if [ -n "$marker_supplied" ]; then
      send_text_once "$pane_id" "$text" "$marker"
    else
      send_text_once "$pane_id" "$text"
    fi
    status=$?

    if [ "$status" -eq 0 ]; then
      release_send_lock "$lock_dir"
      return 0
    fi
    # status 1 = non-retryable submit (Enter) failure — bail now, let the
    # caller keep the durable copy queued. Status 4 = landed but never
    # submitted; retrying would paste a second copy. Only status 2 (paste fail
    # / verify timeout) is retryable.
    if [ "$status" -eq 4 ]; then
      release_send_lock "$lock_dir"
      echo "ERROR: send to $pane_id landed in the recipient's input line but was not submitted after one extra Enter. The text is left staged there and the durable copy stays queued. Do not resend. If still blocked, ask the user to check and submit only the staged message (\$session-chat:pane-health shows it as UNSUBMITTED)." >&2
      return 4
    fi
    if [ "$status" -ne 2 ]; then
      release_send_lock "$lock_dir"
      return "$status"
    fi
    if [ "$attempt" -ge "$max_attempts" ]; then
      release_send_lock "$lock_dir"
      local timeout_ms
      timeout_ms=$(normalize_positive_int "${SESSION_CHAT_VERIFY_TIMEOUT_MS:-4000}" 4000)
      echo "ERROR: send to $pane_id did not land within ${timeout_ms}ms after ${max_attempts} attempts — recipient may be busy." >&2
      return 1
    fi

    sleep_ms $((backoff_ms * attempt))
    attempt=$((attempt + 1))
  done

  release_send_lock "$lock_dir"
  return 1
}

# --- Delivery notices ---
# Evidence for other hooks in the recipient pane (Knowledge automatic recall)
# that a prompt is one genuine live delivery and not text that looks like one.
# <messages>/notices/<id>-<recipient> holds only the SHA-256 of the recipient
# name, a newline and the exact envelope. It is written before the paste, so it
# exists whichever UserPromptSubmit hook runs first. Its reader uses it once
# and rejects it after 10 minutes. Best effort: no delivery step depends on it.

# publish_notice <messages_dir> <recipient> <id> <envelope>
publish_notice() {
  local dir="$1/notices" sum hex
  _require_private_message_dir "$dir" || return 1
  # Remove only expired files that this function named: 16 hex digits, a hyphen
  # and a pane label. Anything else in the directory is not ours to delete.
  hex='[a-f0-9][a-f0-9][a-f0-9][a-f0-9]'
  find "$dir" -maxdepth 1 -type f -name "$hex$hex$hex$hex-?*" ! -name '*[!a-zA-Z0-9_-]*' \
    -mmin +10 -delete 2>/dev/null || true
  sum=$(printf '%s\n%s' "$2" "$4" | file_sha256 /dev/stdin) || return 1
  ( set -o noclobber; printf '%s\n' "$sum" > "$dir/$3-$2" ) 2>/dev/null
}

# drop_notice <messages_dir> <recipient> <id>: withdraw a notice this process
# published, after a failed paste. The directory is checked again first.
drop_notice() {
  local dir="$1/notices"
  [ -d "$dir" ] && _require_private_message_dir "$dir" || return 1
  rm -f "$dir/$3-$2"
}

# Refuse to paste into a pane sitting at a shell prompt: the bracketed
# message line would be EXECUTED by the shell, not read by an agent. Found
# live when a recipient's agent had exited between resolve and paste.
ensure_agent_target() {
  local target_name="$1" target_pane="$2"
  [ "${SESSION_CHAT_ALLOW_SHELL_TARGET:-0}" = "1" ] && return 0
  local cmd
  cmd=$(tmux display-message -p -t "$target_pane" '#{pane_current_command}' 2>/dev/null || true)
  case "$cmd" in
    zsh|bash|fish|sh|dash|tcsh|ksh|-zsh|-bash)
      echo "ERROR: pane '$target_name' is at a shell prompt ($cmd), not an agent TUI — pasting would execute the message in the shell. Start the agent there first, or set SESSION_CHAT_ALLOW_SHELL_TARGET=1 to override." >&2
      return 1
      ;;
  esac
  return 0
}

# private_record_state <file> <dir>...: can an existing record be trusted?
# 0 safe to read, 1 absent, 2 unsafe or unreadable. Every <dir>, outermost
# first, and the file must pass this library's ownership, type and link checks.
private_record_state() {
  local file="$1" dir
  shift
  for dir in "$@"; do
    [ -e "$dir" ] || [ -L "$dir" ] || return 1
    _require_private_message_dir "$dir" 2>/dev/null || return 2
  done
  [ -e "$file" ] || [ -L "$file" ] || return 1
  _require_private_message_file_or_absent "$file" 2>/dev/null && [ -r "$file" ] && return 0
  # A record can be removed between two checks. That is absent, not unsafe.
  [ -e "$file" ] || [ -L "$file" ] || return 1
  return 2
}

# send_message <target> <message> [id]: send-update.sh records its generated id
# before the send, so it passes that id. Every other caller omits it.
send_message() {
  local target_name="$1"
  local message="$2"
  local origin my_name pane_id
  origin=$(get_my_name --with-id) || return 1
  IFS=$'\t' read -r my_name pane_id <<< "$origin"
  case "$SEND_MAX_LEN" in
    ''|*[!0-9]*) SEND_MAX_LEN=1024 ;;
  esac
  if [[ "$message" == *$'\n'* ]]; then
    echo "ERROR: \$session-chat:send only supports single-line messages. Use \$session-chat:dispatch <target> <task> for multi-line content." >&2
    return 1
  fi
  if [ "${#message}" -gt "$SEND_MAX_LEN" ]; then
    echo "ERROR: \$session-chat:send payload exceeds ${SEND_MAX_LEN} characters. Use \$session-chat:dispatch <target> <task> for long content." >&2
    return 1
  fi
  local target_pane
  target_pane=$(resolve_pane "$target_name") || return 1
  ensure_agent_target "$target_name" "$target_pane" || return 1
  local target_messages_dir
  target_messages_dir=$(target_messages_dir_for_pane "$target_pane")
  local uid="${3:-}"
  if [ -z "$uid" ] && ! uid=$(generate_id); then
    echo "ERROR: could not generate a message id (no usable /dev/urandom via od); nothing was sent." >&2
    return 1
  fi
  # Durable copy first so a busy/failed paste is never a lost message.
  enqueue_message "$target_name" "$uid" "send" "$my_name" "$message" "$target_messages_dir" || return 1
  local formatted="[from:${my_name} pane:${pane_id} id:${uid}] ${message} [id:${uid}]"
  local send_rc=0 noticed=0
  publish_notice "$target_messages_dir" "$target_name" "$uid" "$formatted" 2>/dev/null && noticed=1
  send_text "$target_pane" "$formatted" "id:${uid}" || send_rc=$?
  if [ "$send_rc" -eq 0 ]; then
    dequeue_message_id "$target_name" "$uid" "$target_messages_dir"
    log_sent_message "$uid" "$my_name" "$target_name" "send" "live" "$message"
    return 0
  fi
  # A staged line (4) can still be submitted. A cleared one cannot.
  if [ "$noticed" -eq 1 ] && [ "$send_rc" -ne 4 ]; then
    drop_notice "$target_messages_dir" "$target_name" "$uid" 2>/dev/null || true
  fi
  mark_message_ready "$target_name" "$uid" "$target_messages_dir" || true
  if [ "$send_rc" -eq 4 ]; then
    log_sent_message "$uid" "$my_name" "$target_name" "send" "unsubmitted" "$message"
    return 4
  fi
  log_sent_message "$uid" "$my_name" "$target_name" "send" "queued" "$message"
  return 3
}

# Set only after delivered, durable queued, or unsubmitted (still queued)
# results; read by the dispatch wrapper.
# send_message / dispatch_message return 0 delivered, 3 queued (recipient
# busy), 4 unsubmitted (the line sits staged in the recipient's input and its
# durable copy stays queued; an idle recipient needs Enter), 1 hard failure.
# shellcheck disable=SC2034
DISPATCH_MESSAGE_ID=""
# shellcheck disable=SC2034
dispatch_message() {
  DISPATCH_MESSAGE_ID=""
  local target_name="$1"
  local message="$2"
  local origin my_name pane_id
  origin=$(get_my_name --with-id) || return 1
  IFS=$'\t' read -r my_name pane_id <<< "$origin"
  local target_pane
  target_pane=$(resolve_pane "$target_name") || return 1
  ensure_agent_target "$target_name" "$target_pane" || return 1
  # Refuse failed randomness before creating the recipient store or payload.
  local uid
  if ! uid=$(generate_id); then
    echo "ERROR: could not generate a message id (no usable /dev/urandom via od); nothing was written or sent." >&2
    return 1
  fi
  local target_messages_dir
  target_messages_dir=$(target_messages_dir_for_pane "$target_pane")

  # Write full message to file (handles multi-line + special chars)
  ensure_messages_dir "$target_messages_dir" || return 1
  local msg_id
  msg_id="$(date +%s)-$$-${uid}-${my_name}-to-${target_name}"
  local msg_file="$target_messages_dir/${msg_id}.md"
  _write_private_message_file "$msg_file" "$message" || return 1

  # Send single-line notification with file reference
  local line_count
  line_count=$(printf '%s\n' "$message" | wc -l | tr -d ' ')
  # Durable copy first (points at the task file), then the live nudge.
  enqueue_message "$target_name" "$uid" "dispatch" "$my_name" "$msg_file" "$target_messages_dir" || return 1
  local formatted="[from:${my_name} pane:${pane_id} msg:${msg_file} id:${uid}] dispatch (${line_count} lines) — read msg file for full task id:${uid}"
  local send_rc=0 noticed=0
  publish_notice "$target_messages_dir" "$target_name" "$uid" "$formatted" 2>/dev/null && noticed=1
  send_text "$target_pane" "$formatted" "id:${uid}" || send_rc=$?
  if [ "$send_rc" -eq 0 ]; then
    dequeue_message_id "$target_name" "$uid" "$target_messages_dir"
    log_sent_message "$uid" "$my_name" "$target_name" "dispatch" "live" "$message"
    DISPATCH_MESSAGE_ID="$uid"
    return 0
  fi
  # A staged line (4) can still be submitted. A cleared one cannot.
  if [ "$noticed" -eq 1 ] && [ "$send_rc" -ne 4 ]; then
    drop_notice "$target_messages_dir" "$target_name" "$uid" 2>/dev/null || true
  fi
  mark_message_ready "$target_name" "$uid" "$target_messages_dir" || true
  DISPATCH_MESSAGE_ID="$uid"
  if [ "$send_rc" -eq 4 ]; then
    log_sent_message "$uid" "$my_name" "$target_name" "dispatch" "unsubmitted" "$message"
    return 4
  fi
  log_sent_message "$uid" "$my_name" "$target_name" "dispatch" "queued" "$message"
  return 3
}

# Draft cleanup is a transport-owned coordination write, limited to the sender's
# unchanged own draft. Queue records point at a separate durable payload.
# Sequential checks do not isolate concurrent same-user filesystem changes.
_owner_private_dir() {
  local d="$1" mode
  [ -d "$d" ] && [ ! -L "$d" ] && [ -O "$d" ] || return 1
  mode=$(stat -c '%a' "$d" 2>/dev/null || stat -f '%Lp' "$d" 2>/dev/null)
  case "$mode" in *[!0-7]*|'') return 1 ;; esac
  [ $(( 8#$mode & 8#022 )) -eq 0 ]
}

file_sha256() {
  local out
  if command -v shasum >/dev/null 2>&1; then
    out=$(shasum -a 256 < "$1" 2>/dev/null) || return 1
  elif command -v sha256sum >/dev/null 2>&1; then
    out=$(sha256sum < "$1" 2>/dev/null) || return 1
  else
    return 1
  fi
  printf '%s\n' "${out%% *}"
}

# Return dev:inode only for an owned, regular, single-link .md/.txt directly in
# this pane's drafts directory. Source root/parents must be owner-controlled;
# neither a target-store grant nor a symlink grants source cleanup authority.
own_draft_identity() {
  local f="$1" my_name drafts_dir canon_drafts canon_parent base stem links ident mode
  my_name=$(get_my_name 2>/dev/null)
  [ -n "$my_name" ] || return 1
  validate_label "$my_name" 2>/dev/null || return 1
  drafts_dir="$MESSAGES_DIR/drafts/$my_name"
  _owner_private_dir "$MESSAGES_DIR" || return 1
  _owner_private_dir "$MESSAGES_DIR/drafts" || return 1
  _owner_private_dir "$drafts_dir" || return 1
  canon_drafts=$(cd "$drafts_dir" 2>/dev/null && pwd -P) || return 1
  canon_parent=$(cd "$(dirname "$f")" 2>/dev/null && pwd -P) || return 1
  [ -n "$canon_drafts" ] && [ "$canon_parent" = "$canon_drafts" ] || return 1
  base=$(basename "$f")
  case "$base" in
    [A-Za-z0-9]*.md|[A-Za-z0-9]*.txt) ;;
    *) return 1 ;;
  esac
  case "$base" in *[!A-Za-z0-9._-]*) return 1 ;; esac
  stem="${base%.*}"
  [ "${#stem}" -le 128 ] || return 1
  [ -L "$f" ] && return 1
  [ -f "$f" ] && [ -O "$f" ] || return 1
  links=$(stat -c '%h' "$f" 2>/dev/null || stat -f '%l' "$f" 2>/dev/null)
  [ "$links" = "1" ] || return 1
  mode=$(stat -c '%a' "$f" 2>/dev/null || stat -f '%Lp' "$f" 2>/dev/null)
  case "$mode" in *[!0-7]*|'') return 1 ;; esac
  [ $(( 8#$mode & 8#022 )) -eq 0 ] || return 1
  ident=$(stat -c '%d:%i' "$f" 2>/dev/null || stat -f '%d:%i' "$f" 2>/dev/null)
  [ -n "$ident" ] || return 1
  printf '%s\n' "$ident"
}

# Best-effort cleanup after success. Replacements and even newline-only edits
# observed by these checks keep the draft; failure never warrants a resend.
consume_own_draft() {
  local f="$1" want="$2" want_sum="$3" now sum
  [ -n "$want" ] && [ -n "$want_sum" ] || { echo "NOTE: kept draft (no identity recorded): $f"; return 0; }
  now=$(own_draft_identity "$f") || { echo "NOTE: kept draft (no longer an eligible own draft): $f"; return 0; }
  [ "$now" = "$want" ] || { echo "NOTE: kept draft (file was replaced during delivery): $f"; return 0; }
  sum=$(file_sha256 "$f") || sum=""
  [ -n "$sum" ] && [ "$sum" = "$want_sum" ] || { echo "NOTE: kept draft (changed during delivery): $f"; return 0; }
  if rm -f "$f" 2>/dev/null && [ ! -e "$f" ]; then
    echo "Removed delivered draft: $f"
  else
    echo "NOTE: could not remove draft: $f"
  fi
  return 0
}

read_pane() {
  local pane_id="$1"
  local lines="${2:-50}"
  tmux capture-pane -t "$pane_id" -p | tail -"$lines"
}
