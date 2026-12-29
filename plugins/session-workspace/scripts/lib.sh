#!/usr/bin/env bash
# lib.sh — Shared functions for the session-workspace plugin.
# Source this file: source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"
# Supported platforms: macOS, Linux

# State, lock, and config files this engine creates hold project-local
# coordination data (workspace plans, layout snapshots, adoption records)
# that must stay private to this user. Force owner-only perms on everything
# created here. This is process-local (each session-workspace script runs in
# its own subprocess), so it never tightens the user's interactive umask.
# Mirrors plugins/session-chat/scripts/lib.sh:15.
umask 077

# Check before shift 2. A failed shift leaves the option in the loop.
sw_require_value() {
  if [ "$#" -lt 2 ]; then
    echo "ERROR: $1 requires a value" >&2
    usage
    exit 1
  fi
}

# sw_select_panes PLAN_JSON SESSION_ID NAME... — resolve `--pane NAME` values
# for one session of a computed plan. A value names a pane exactly, or by the
# part after "<project.id>-" (the "${PROJECT_ID}-" prefix most configs give
# pane names), so `--pane browser` selects "example-browser" in project
# "example". Service panes (role "service": dev servers, the browser, other
# shell services) can be selected, and so can an executor or reviewer marked
# launch "on_demand" (the orchestrator starts and stops those workers); every
# other agent pane stays whole-session topology. Prints one resolved pane
# name per line, in argument order,
# de-duplicated; when any value does not resolve it prints every reason on
# stderr, prints nothing on stdout, and returns 1.
sw_select_panes() {
  local plan_json="$1" session_id="$2" want_json result
  shift 2
  want_json="$(printf '%s\n' "$@" | jq -R . | jq -sc .)" || return 1
  result="$(printf '%s' "$plan_json" | jq -c --arg sid "$session_id" --argjson want "$want_json" '
    .project.id as $pid
    | ([.sessions[] | select(.id == $sid)][0]) as $s
    | if $s == null then {errors: ["unknown session target \"" + $sid + "\""], panes: []}
      else
        [ $want[] as $w
          | ([$s.panes[] | select(.name == $w)]
             | if length == 1 then . else [$s.panes[] | select(.name == ($pid + "-" + $w))] end) as $m
          | if ($m | length) != 1 then
              {error: ("no pane \"" + $w + "\" in session " + $sid + " (service and on-demand panes: "
                       + ([$s.panes[] | select(.role == "service" or (.launch // "always") == "on_demand") | .name] | if length == 0 then "none" else join(", ") end) + ")")}
            elif $m[0].role != "service" and ($m[0].launch // "always") != "on_demand" then
              {error: ("pane " + $m[0].name + " has role " + $m[0].role + "; --pane selects service panes only, or an executor/reviewer marked launch on_demand")}
            else {name: $m[0].name} end
        ] as $r
        | {errors: [$r[] | .error // empty],
           panes: (reduce ($r[] | .name // empty) as $n ([]; if index($n) != null then . else . + [$n] end))}
      end')" || return 1
  if [ "$(printf '%s' "$result" | jq '.errors | length')" != "0" ]; then
    printf '%s' "$result" | jq -r '.errors[] | "ERROR: --pane: " + .' >&2
    return 1
  fi
  printf '%s' "$result" | jq -r '.panes[]'
}

# sw_pane_record_path PROJECT_ID PANE_NAME — the per-pane run record that the
# idle watcher (idle-watch.py) and `workspace stop --pane` write and
# `workspace status` reads. Pane names are charset-restricted by validation
# (A-Za-z0-9._-), so the name is a safe single path component.
sw_pane_record_path() {
  printf '%s/session-workspace/%s/panes/%s.json\n' "${XDG_STATE_HOME:-$HOME/.local/state}" "$1" "$2"
}

# sw_pane_record_stop PROJECT_ID PANE_NAME PANE_ID REASON — merge "stopped,
# when, why" into the pane's run record (atomic rename). With python3 this
# runs under the record's flock, the one the idle watcher takes for each
# write, so a watcher sample does not overwrite the stop (it exits instead).
# Without python3 no watcher can be running, and a plain merge is enough; the
# plain merge is also the fallback when record-stop fails (a python3 stub, or
# a lock held for 5 s), so a stop is always recorded.
sw_pane_record_stop() {
  local file dir tmp current watcher
  file="$(sw_pane_record_path "$1" "$2")"
  dir="$(dirname "$file")"
  mkdir -p "$dir" 2>/dev/null || return 1
  watcher="$(dirname "${BASH_SOURCE[0]}")/idle-watch.py"
  if command -v python3 >/dev/null 2>&1 && [ -f "$watcher" ] &&
     python3 "$watcher" record-stop --record="$file" --pane="$2" --pane-id="$3" --reason="$4" 2>/dev/null; then
    return 0
  fi
  current="$(cat "$file" 2>/dev/null)"
  printf '%s' "$current" | jq -e 'type == "object"' >/dev/null 2>&1 || current='{}'
  tmp="$file.$$.tmp"
  printf '%s' "$current" | jq -c --arg pane "$2" --arg pane_id "$3" --arg reason "$4" \
    --arg at "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" \
    '. + {pane: $pane, state: "stopped", stopped_at: $at, stop_reason: $reason}
     | if (.pane_id // "") != $pane_id then . + {pane_id: $pane_id} | del(.watcher_pid) else . end' >"$tmp" 2>/dev/null &&
    mv -f "$tmp" "$file" || { rm -f "$tmp"; return 1; }
}

# The bootstrap shim (templates/workspace.sh) resolves the newest compatible
# plugin install by asking `workspace.sh --contract` for this exact string.
# Bump the trailing integer only on a breaking CLI contract change.
# shellcheck disable=SC2034  # consumed by workspace.sh after sourcing this file
SESSION_WORKSPACE_CLI_CONTRACT="session-workspace-cli 1"

# library_not_executable FILE — the guard a SOURCE-ONLY file calls when it is
# executed directly instead of sourced (config.sh does this). It is not a
# "not implemented yet" marker: every verb of this engine is implemented, and
# the only thing wrong in this situation is the way the file was invoked.
library_not_executable() {
  local file="$1"
  echo "ERROR: '$file' is a library and must not be executed directly." >&2
  echo "Source it from an engine script instead: source \"\$HERE/$file\"" >&2
  echo "The user-facing entrypoint is workspace.sh (see: workspace.sh --help)." >&2
  exit 1
}

ensure_jq() {
  if ! command -v jq >/dev/null 2>&1; then
    echo "ERROR: jq is not installed." >&2
    echo "Install with: brew install jq (macOS) or apt install jq (Ubuntu)" >&2
    exit 1
  fi
}

ensure_tmux() {
  # `type -P`, not `command -v`: the tmux() function below would satisfy it.
  if [ -z "$(type -P tmux 2>/dev/null)" ]; then
    echo "ERROR: tmux is not installed." >&2
    echo "Install with: brew install tmux (macOS) or apt install tmux (Ubuntu)" >&2
    exit 1
  fi
}

# --- one tmux server per operation -----------------------------------------
# An engine verb chooses its tmux server once and every tmux call it or its
# children make (nested verbs, the idle watcher, the Python helpers) goes to
# that server's socket with `-S`. A server that disappears mid-operation is an
# error (`-N`: the client never starts a replacement), never a different server.
#
# The choice, made at the outermost verb and exported to its children:
#   SESSION_WORKSPACE_TMUX_SOCKET set  -> that socket (a nested verb, or a test
#                                         fixture); absolute, and equal to the
#                                         $TMUX socket when both are set
#   inside tmux ($TMUX)                -> the socket field of $TMUX
#   otherwise                          -> ${TMUX_TMPDIR:-/tmp}/tmux-UID/default
# tmux uses /tmp/tmux-UID/default when TMUX_TMPDIR names a missing directory,
# so that is refused, before the first tmux call.
#
# The guarantee is a fixed socket path and an error on loss of its server. A
# different server started later at the same path is not detected.

# Kept for callers that predate the binding: it now binds.
sw_require_usable_tmux_tmpdir() { sw_tmux_bind; }

sw_tmux_canon() {
  local p="$1" d
  d="$(cd -P "$(dirname "$p")" 2>/dev/null && pwd)" || { printf '%s\n' "$p"; return 0; }
  printf '%s/%s\n' "$d" "$(basename "$p")"
}

# sw_tmux_resolve — set and export SESSION_WORKSPACE_TMUX_SOCKET; return 1
# (with a message) when no server can be chosen safely.
sw_tmux_resolve() {
  local inside="" sock base
  if [ -n "${TMUX_TMPDIR:-}" ] && [ ! -d "$TMUX_TMPDIR" ]; then
    echo "ERROR: TMUX_TMPDIR is \"$TMUX_TMPDIR\", which is not an existing directory; tmux would fall back to its default server. Nothing was changed." >&2
    return 1
  fi
  [ -n "${TMUX:-}" ] && inside="${TMUX%%,*}"
  if [ -n "${SESSION_WORKSPACE_TMUX_SOCKET:-}" ]; then
    sock="$SESSION_WORKSPACE_TMUX_SOCKET"
    case "$sock" in
      /*) ;;
      *) echo "ERROR: SESSION_WORKSPACE_TMUX_SOCKET must be an absolute path, not \"$sock\". Nothing was changed." >&2; return 1 ;;
    esac
    if [ -n "$inside" ] && [ "$(sw_tmux_canon "$inside")" != "$(sw_tmux_canon "$sock")" ]; then
      echo "ERROR: SESSION_WORKSPACE_TMUX_SOCKET ($sock) names a different tmux server from the one this pane runs in ($inside). Nothing was changed." >&2
      return 1
    fi
  elif [ -n "$inside" ]; then
    sock="$inside"
  else
    base="${TMUX_TMPDIR:-/tmp}"
    base="${base%/}"
    sock="${base:-}/tmux-$(id -u)/default"
  fi
  export SESSION_WORKSPACE_TMUX_SOCKET="$sock"
}

# sw_tmux_bind [--may-start] — choose the server for this verb (see above).
# Only --may-start (workspace start) may create a server, only when none runs
# at bind time, only with `new-session`, and only once: SW_TMUX_BOOTSTRAP names
# a one-use file (it must survive command substitutions and grouped children,
# where a variable change would be lost). The first new-session that succeeds
# removes it; every later call, and every call when a server was already
# running, carries -N. So a server that goes away mid-start is an error too.
SW_TMUX_BOOTSTRAP=""
# sw_tmux_server_state — prints live, absent (tmux itself reports that nothing
# listens on the socket) or unknown (any other failure, which proves nothing).
# A server that is exiting answers "lost server" for a moment, so an unknown
# answer is asked again (up to 1s) before it counts.
sw_tmux_server_state() {
  local err i
  for i in 1 2 3 4 5 6 7 8 9 10; do
    if err="$(env -u SESSION_WORKSPACE_TMUX_SOCKET tmux -N -S "$SESSION_WORKSPACE_TMUX_SOCKET" list-sessions 2>&1 >/dev/null)"; then
      echo live
      return 0
    fi
    case "$err" in
      "no server running on "*|*"(No such file or directory)"*|*"(Connection refused)"*) echo absent; return 0 ;;
    esac
    sleep 0.1
  done
  echo unknown
}
sw_tmux_bootstrap_done() {
  [ -n "$SW_TMUX_BOOTSTRAP" ] && rm -f "$SW_TMUX_BOOTSTRAP"
  return 0
}
sw_tmux_bind() {
  sw_tmux_resolve || exit 1
  if [ "${1:-}" = "--may-start" ]; then
    # `-S` skips tmux's own creation and check of its private directory.
    local dir
    dir="$(dirname "$SESSION_WORKSPACE_TMUX_SOCKET")"
    if [ ! -d "$dir" ]; then
      (umask 077 && mkdir -p "$dir") || { echo "ERROR: cannot create the tmux socket directory $dir" >&2; exit 1; }
    fi
    if [ ! -O "$dir" ]; then
      echo "ERROR: the tmux socket directory $dir is not owned by you. Nothing was changed." >&2
      exit 1
    fi
    local state
    state="$(sw_tmux_server_state)"
    if [ "$state" = unknown ]; then
      echo "ERROR: cannot tell whether a tmux server runs on $SESSION_WORKSPACE_TMUX_SOCKET (tmux list-sessions failed for another reason). Nothing was changed." >&2
      exit 1
    fi
    if [ "$state" = absent ]; then
      SW_TMUX_BOOTSTRAP="$(mktemp "${TMPDIR:-/tmp}/sw-tmux-bootstrap.XXXXXX")" || exit 1
      # Removed on exit too (the project lock's trap, set later, also removes it).
      trap 'sw_tmux_bootstrap_done' EXIT
    fi
  fi
}

# tmux — every engine tmux call, pinned to the bound server. Binds on first
# use for a verb that did not bind explicitly. The client runs without
# SESSION_WORKSPACE_TMUX_SOCKET, so a server it starts never passes the
# binding on to the panes of the user's sessions.
tmux() {
  if [ -z "${SESSION_WORKSPACE_TMUX_SOCKET:-}" ]; then
    sw_tmux_resolve || return 1
  fi
  if [ -n "$SW_TMUX_BOOTSTRAP" ] && [ -e "$SW_TMUX_BOOTSTRAP" ]; then
    case "${1:-}" in
      new-session|new)
        env -u SESSION_WORKSPACE_TMUX_SOCKET tmux -S "$SESSION_WORKSPACE_TMUX_SOCKET" "$@" || return $?
        sw_tmux_bootstrap_done
        return 0
        ;;
    esac
  fi
  # In a C locale tmux can render tab delimiters as underscores. Preserve
  # the fields of structured queries without changing any pane's locale.
  case "${1:-}" in
    list-panes|list-sessions)
      if [[ "$*" == *$'\t'* ]]; then set -- -u "$@"; fi
      ;;
  esac
  env -u SESSION_WORKSPACE_TMUX_SOCKET tmux -N -S "$SESSION_WORKSPACE_TMUX_SOCKET" "$@"
}

# Persistent Chrome profiles are derived from the validated project id, never
# from a project-committed absolute home path. This keeps cookies isolated and
# makes one workspace config portable across machines.
sw_browser_profile_dir() {
  printf '%s/session-workspace/chrome/%s\n' "${XDG_CACHE_HOME:-$HOME/.cache}" "$1"
}

# A target containing agents needs discovery for every registered browser.
# A service-only start checks only the selected browser panes.
sw_check_mcp_ports() {
  local plan="$1" target="$2" bindings root cdp mcp package browser
  [[ "$plan" == *'"mcp_port"'* ]] || return 0
  root="$(printf '%s' "$plan" | jq -r '.project.root')" || return 1
  bindings="$(printf '%s' "$plan" | jq -r --arg target "$target" \
    --argjson agents "$NO_AGENTS" --argjson services "$NO_SERVICES" '
    [.sessions[] | select($target == "all" or .id == $target) | .panes[]] as $panes |
    (.browsers // [.browser])[] | select(.mcp_port != null) | . as $b |
    ($services == 0 and any($panes[]; .name == $b.pane_name)) as $browser |
    select($browser or ($agents == 0 and any($panes[]; .runtime.name != "shell"))) |
    [.port,.mcp_port,.mcp_package,$browser] | @tsv')" || return 1
  while IFS=$'\t' read -r cdp mcp package browser; do
    [ -n "$cdp" ] || continue
    if [ "$browser" = true ] && ! command -v npx >/dev/null; then
      echo "ERROR: shared DevTools requires npx" >&2
      return 1
    fi
    python3 -IB "$HERE/browser-mcp.py" check "$root" "$cdp" "$mcp" "$package" || return 1
  done <<<"$bindings"
}

sw_browser_probe() {
  local port="$1" payload
  command -v curl >/dev/null 2>&1 || return 2
  payload="$(curl -fsS --max-time 1 "http://127.0.0.1:${port}/json/version" 2>/dev/null)" || return 1
  printf '%s' "$payload" | jq -e '(.Browser | type == "string") and (.webSocketDebuggerUrl | type == "string")' >/dev/null 2>&1
}

sw_browser_wait_ready() {
  local port="$1" attempts="${2:-50}" i=0
  while [ "$i" -lt "$attempts" ]; do
    sw_browser_probe "$port" && return 0
    sleep 0.1
    i=$((i + 1))
  done
  return 1
}

# Cross-project allocation registry. The directory lock is machine-global for
# this user, so two projects cannot simultaneously claim the same DevTools
# port. A stale claim is reclaimed only when its endpoint is no longer a live
# DevTools browser.
sw_browser_registry_lock() {
  local lock="$1" waited=0
  while ! mkdir "$lock" 2>/dev/null; do
    [ "$waited" -ge 50 ] && { echo "ERROR: timed out acquiring browser-port allocation lock" >&2; return 1; }
    sleep 0.1
    waited=$((waited + 1))
  done
}

sw_browser_claim_port() {
  local project_id="$1" port="$2" root lock owner_file owner=""
  root="${XDG_STATE_HOME:-$HOME/.local/state}/session-workspace/browser-ports"
  mkdir -p "$root" || return 1
  lock="$root/.lock"
  sw_browser_registry_lock "$lock" || return 1
  owner_file="$root/$port"
  [ -f "$owner_file" ] && owner="$(sed -n '1p' "$owner_file")"
  if [ -n "$owner" ] && [ "$owner" != "$project_id" ] && sw_browser_probe "$port"; then
    rmdir "$lock" 2>/dev/null || true
    echo "ERROR: browser port $port is owned by project '$owner' and its DevTools endpoint is live" >&2
    return 1
  fi
  printf '%s\n' "$project_id" >"$owner_file"
  rmdir "$lock" 2>/dev/null || true
  return 0
}

sw_browser_release_port() {
  local project_id="$1" port="$2" root owner_file owner="" result=0
  root="${XDG_STATE_HOME:-$HOME/.local/state}/session-workspace/browser-ports"
  owner_file="$root/$port"
  [ -f "$owner_file" ] || return 0
  # Another workspace may have acquired the port during browser cleanup.
  sw_browser_registry_lock "$root/.lock" || return 1
  if [ -f "$owner_file" ]; then
    owner="$(sed -n '1p' "$owner_file")" || result=1
    if [ "$owner" = "$project_id" ]; then rm -f "$owner_file" || result=1; fi
  fi
  rmdir "$root/.lock" || result=1
  return "$result"
}

# ============================================================================
# Sibling-plugin resolution — shared by workspace-doctor.sh (which REPORTS
# whether a helper resolves) and workspace-start.sh (which GATES on it per
# behavior.session_chat_helper.on_missing). Defined once, here, so the two can
# never disagree about what "resolves" means.
# ============================================================================

# sw_version_ge A B — true when version A >= B. `sort -V` handles the
# ordering, including tmux's "3.6b"-style suffix.
sw_version_ge() {
  [ "$1" = "$2" ] && return 0
  local lowest
  lowest="$(printf '%s\n%s\n' "$1" "$2" | sort -V | head -1)"
  [ "$lowest" = "$2" ]
}

# sw_plugin_manifest_version ROOT — best-effort version of an installed or
# source-checkout plugin. A cached install dir is named by its version; a
# source checkout carries it in the (claude- or codex-flavored) manifest.
# grep, not jq, so this still works when jq is the missing dependency.
sw_plugin_manifest_version() {
  local root="$1" base ver mf
  base="$(basename "$root")"
  case "$base" in
    [0-9]*.[0-9]*.[0-9]*)
      printf '%s' "$base"
      return 0
      ;;
  esac
  for mf in "$root/.claude-plugin/plugin.json" "$root/.codex-plugin/plugin.json"; do
    [ -f "$mf" ] || continue
    ver="$(grep -oE '"version"[[:space:]]*:[[:space:]]*"[0-9]+\.[0-9]+\.[0-9]+"' "$mf" 2>/dev/null \
      | head -1 | grep -oE '[0-9]+\.[0-9]+\.[0-9]+')"
    [ -n "$ver" ] && { printf '%s' "$ver"; return 0; }
  done
  return 1
}

# sw_newest_cache_root NAME — newest installed cache root for a plugin, across
# both provider caches. Prints the path, or nothing.
sw_newest_cache_root() {
  local name="$1" base d ver best_ver="" best_path=""
  for base in "$HOME/.codex/plugins/cache" "$HOME/.claude/plugins/cache"; do
    [ -d "$base" ] || continue
    for d in "$base"/*/"$name"/*; do
      [ -d "$d" ] || continue
      ver="$(basename "$d")"
      case "$ver" in
        [0-9]*.[0-9]*.[0-9]*) ;;
        *) continue ;;
      esac
      if [ -z "$best_ver" ] || sw_version_ge "$ver" "$best_ver"; then
        best_ver="$ver"
        best_path="$d"
      fi
    done
  done
  [ -n "$best_path" ] && printf '%s' "$best_path"
  return 0
}

# sw_source_tree_root NAME — this engine's sibling plugin directory in the
# source tree it was launched from (plugins/<name> or codex/plugins/<name>).
# Resolved from ${BASH_SOURCE[0]} (this file lives in <plugin>/scripts/), never
# from the caller's $0 or $HERE, so it is correct for every sourcing script.
# $SESSION_WORKSPACE_SOURCE_TREE_DIR overrides the sibling directory; it
# exists so the test suite can point the drift comparison at a fixture tree
# instead of the developer's real checkout (whose versions move constantly).
sw_source_tree_root() {
  local name="$1" siblings
  if [ -n "${SESSION_WORKSPACE_SOURCE_TREE_DIR:-}" ]; then
    siblings="$SESSION_WORKSPACE_SOURCE_TREE_DIR"
  else
    siblings="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)" || return 1
  fi
  [ -d "$siblings/$name" ] || return 1
  printf '%s' "$siblings/$name"
}

# sw_session_chat_helper_root — prints the resolved session-chat plugin root
# and returns 0, or prints nothing and returns 1 when the helper cannot be
# resolved at all. "Resolvable" means: a newest-version cache install or the
# sibling source tree that actually carries scripts/lib.sh (the helper file
# every session-chat integration point sources).
# Each candidate is checked in turn (rather than only the first that EXISTS),
# so an installed-but-incomplete cache dir does not mask a perfectly usable
# source checkout.
sw_session_chat_helper_root() {
  local root
  root="$(sw_newest_cache_root "session-chat")"
  if [ -n "$root" ] && [ -f "$root/scripts/lib.sh" ]; then
    printf '%s' "$root"
    return 0
  fi
  root="$(sw_source_tree_root "session-chat")" || return 1
  [ -n "$root" ] && [ -f "$root/scripts/lib.sh" ] || return 1
  printf '%s' "$root"
}

# Canonicalize a path without relying on realpath (absent on older stock
# macOS) — see docs/... defect #9. Prints nothing and returns non-zero if the
# directory does not exist.
canonicalize_dir() {
  local dir="$1"
  (cd "$dir" 2>/dev/null && pwd -P)
}

# _parse_env_file_value PATH KEY
# Parses PATH as literal KEY=value lines (never sourced/eval'd — a malicious
# "$(rm -rf ~)" value must stay inert text). Only a strict
# ^[A-Za-z_][A-Za-z0-9_]*=... line shape is recognized; the last matching line
# wins (shell-like semantics). Prints the value (unquoted, raw) or nothing.
# Shared by adapters.sh and workspace-doctor.sh so delivery and diagnosis can
# never disagree about which line supplies a configured key.
_parse_env_file_value() {
  local path="$1" key="$2" line k v found="" matched=0
  [ -f "$path" ] || return 1
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in
      ''|'#'*) continue ;;
    esac
    case "$line" in
      [A-Za-z_]*=*)
        k="${line%%=*}"
        v="${line#*=}"
        if [ "$k" = "$key" ]; then
          found="$v"
          matched=1
        fi
        ;;
    esac
  done <"$path"
  [ "$matched" -eq 1 ] || return 1
  printf '%s' "$found"
  return 0
}
