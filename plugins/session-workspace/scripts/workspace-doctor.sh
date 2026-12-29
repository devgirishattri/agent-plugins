#!/usr/bin/env bash
# workspace-doctor.sh — session-workspace 'doctor' verb (Phase F).
#
# STRICTLY READ-ONLY. This script diagnoses; it never repairs, creates,
# moves, or kills anything. It must not create the state directory, must not
# start/stop/attach a tmux session, must not touch the coordination stores,
# and must not write anywhere in the project tree or the plugin tree. Every
# probe below is a stat, a directory listing, or a `command -v` — this file
# never executes a config-supplied program (see check_runtimes: only
# `command -v` resolution is reported, never `"$program" --version`, because
# runtimes.<key>.program is fully config-controlled and ungated -- only the
# runtime *key* is a case-matched literal, not the program path itself).
#
# Every check after config.validation additionally requires that config
# validation actually PASSED ($CONFIG_VALID = 1): a config that failed
# validation cannot be trusted to drive filesystem-touching or command
# probes (a malformed stores.base, an unresolved project.root, etc.), so
# every post-config check is skipped rather than run against unvalidated
# data.
#
# Checks (each reports OK / INFO / WARN / ERROR):
#   tooling.tmux        tmux present, and >= 3.2 (the floor this engine has
#                       always required; `respawn-pane -e` per-pane secret
#                       delivery and `-l <pct>%` splits both need it)
#   tooling.jq          jq present
#   tooling.git         git present (needed for the secrets git-ignore gate)
#   config.discovery    a config was found via --config / $SESSION_WORKSPACE_CONFIG
#                       / the upward directory walk
#   config.validation   full validate-config.sh passes; every error surfaced
#   orchestration.<id>  configured release strategy and work alignment (no Git probes)
#   plugins.<name>      knowledge / session-chat / session-scheduler are
#                       installed at or above their required version, and the
#                       installed cache does not drift from the source tree.
#                       (session-context is deliberately NOT checked — that
#                       plugin no longer exists; it was absorbed into
#                       knowledge.)
#   panes.cwd           every configured pane's cwd resolves inside the project
#                       root; a missing `optional: true` dir is INFO, not ERROR
#   secrets.env_file    presence, mode 0600, owner, non-symlink, git-ignored,
#                       then reads literal KEY=value lines to verify that each
#                       secrets.allow[] name resolves with the adapter parser.
#                       Secret VALUES are never emitted (not even their length
#                       or a fragment); only unresolved key names are reported.
#   state.dir           the project state dir is writable with owner-only perms
#   runtime.<name>      each configured runtime's program is on PATH
#   stores.drift        ledger-shaped files under a coordination base OTHER
#                       than the configured one (probes the tmp/ and .tmp/
#                       siblings) — the generalized form of the one-off
#                       stale-default migration
#   integrations.session_chat_helper
#                       whether the session-chat helper resolves, its version,
#                       and whether behavior.session_chat_helper.on_missing
#                       would fail or warn
#
#   peers.state         (schema v6 with `peers` only) the instances.json path and
#                       record counts; WARN when the file is malformed or holds
#                       records the loader drops (an unknown checkout, owner or
#                       duplicate), and WARN when tmux is older than 2.9 (a
#                       hidden worker's window is sized with resize-window).
#                       Reads the file only: the doctor never writes it and never
#                       cleans up a stale record.
#   peers.knowledge     (project layouts) resolved automatic recall for new agents
#   peers.notifications (project layouts) discretionary Chat updates for new agents
#   peers.lead, models.codex, models.claude, effort.environment
#                       (project layouts with models, efforts or lead) INFO with the
#                       lead's session, settings and caps; WARN about a configured Codex
#                       model or effort that Codex's own model cache does not list;
#                       WARN when CLAUDE_CODE_EFFORT_LEVEL is set here or in the tmux
#                       server's global environment. Without a usable local list the
#                       check says that it was skipped.
#   peers.old_session   (project layouts) WARN while a session from before 0.30.0
#                       is still running; with --json it is a line on stderr.
#
# Usage: workspace-doctor.sh [--config PATH] [--json]
# Exit status: non-zero if any check is ERROR. WARN alone exits 0.
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
source "$HERE/lib.sh"

usage() {
  echo "Usage: workspace-doctor.sh [--config PATH] [--json]" >&2
}

CONFIG_OVERRIDE=""
JSON_MODE=0

while [ $# -gt 0 ]; do
  case "$1" in
    --config) sw_require_value "$@"; CONFIG_OVERRIDE="$2"; shift 2 ;;
    --json) JSON_MODE=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "ERROR: unknown argument: $1" >&2; usage; exit 1 ;;
  esac
done

# ============================================================================
# Check accumulator — Bash 3.2 has no associative arrays, so these are six
# parallel arrays indexed together. CHECK_DETAILS holds newline-separated
# lines for one check.
# ============================================================================
CHECK_IDS=()
CHECK_LABELS=()
CHECK_STATUSES=()
CHECK_MESSAGES=()
CHECK_REMEDIATIONS=()
CHECK_DETAILS=()

ERROR_COUNT=0
WARN_COUNT=0

# add_check ID LABEL STATUS MESSAGE [REMEDIATION] [DETAILS]
add_check() {
  CHECK_IDS+=("$1")
  CHECK_LABELS+=("$2")
  CHECK_STATUSES+=("$3")
  CHECK_MESSAGES+=("$4")
  CHECK_REMEDIATIONS+=("${5:-}")
  CHECK_DETAILS+=("${6:-}")
  case "$3" in
    ERROR) ERROR_COUNT=$((ERROR_COUNT + 1)) ;;
    WARN) WARN_COUNT=$((WARN_COUNT + 1)) ;;
  esac
}

_status_rank() {
  case "$1" in
    OK) echo 0 ;;
    INFO) echo 1 ;;
    WARN) echo 2 ;;
    ERROR) echo 3 ;;
    *) echo 0 ;;
  esac
}

# worse A B — prints the more severe of two statuses (OK < INFO < WARN < ERROR).
worse() {
  if [ "$(_status_rank "$1")" -ge "$(_status_rank "$2")" ]; then
    printf '%s' "$1"
  else
    printf '%s' "$2"
  fi
}

# ============================================================================
# 1. Required tooling
# ============================================================================

# tmux >= 3.2 is the floor this engine requires: `respawn-pane -e` (per-pane
# secret delivery straight into the new process's environment, never via
# send-keys and never via session-scope `set-environment`, which is reserved
# for the NON-secret env.groups.*.pin_to_session mirror) and `-l <pct>%`
# splits.
TMUX_MIN_VERSION="3.2"

check_tooling_tmux() {
  if ! [ -n "$(type -P tmux 2>/dev/null)" ]; then
    add_check "tooling.tmux" "tmux" "ERROR" "tmux is not on PATH" \
      "Install tmux: brew install tmux (macOS) or apt install tmux (Ubuntu)"
    return 0
  fi
  local raw ver
  raw="$(command tmux -V 2>/dev/null)"
  # "tmux 3.6b" -> "3.6b"
  ver="${raw##* }"
  if [ -z "$ver" ] || [ "$ver" = "$raw" ]; then
    add_check "tooling.tmux" "tmux" "WARN" \
      "tmux is installed but its version could not be read (tmux -V said: ${raw:-nothing})" \
      "Run 'tmux -V' by hand; session-workspace needs >= $TMUX_MIN_VERSION for per-pane secret delivery and non-deprecated splits"
    return 0
  fi
  if sw_version_ge "$ver" "$TMUX_MIN_VERSION"; then
    add_check "tooling.tmux" "tmux" "OK" "tmux $ver (>= $TMUX_MIN_VERSION)"
  else
    add_check "tooling.tmux" "tmux" "ERROR" \
      "tmux $ver is below the required >= $TMUX_MIN_VERSION" \
      "Upgrade tmux to >= $TMUX_MIN_VERSION."
  fi
}

check_tooling_jq() {
  if command -v jq >/dev/null 2>&1; then
    local ver
    ver="$(jq --version 2>/dev/null)"
    add_check "tooling.jq" "jq" "OK" "${ver:-jq present}"
    return 0
  fi
  add_check "tooling.jq" "jq" "ERROR" "jq is not on PATH" \
    "Install jq: brew install jq (macOS) or apt install jq (Ubuntu). The engine parses workspace.json with jq; nothing else works without it."
}

check_tooling_git() {
  if command -v git >/dev/null 2>&1; then
    local ver
    ver="$(git --version 2>/dev/null)"
    add_check "tooling.git" "git" "OK" "${ver:-git present}"
    return 0
  fi
  add_check "tooling.git" "git" "WARN" "git is not on PATH" \
    "Install git. Without it the secrets.env_file git-ignore gate cannot be verified."
}

# ============================================================================
# 2. Plugin dependencies and versions
# ============================================================================

# Required floors. session-context is deliberately absent from this list: it
# no longer exists as a plugin (absorbed into knowledge).
REQUIRED_PLUGIN_NAMES=(knowledge session-chat session-scheduler)
REQUIRED_PLUGIN_VERSIONS=(0.3.2 0.17.0 0.5.0)

# Sibling-plugin resolution (sw_newest_cache_root / sw_source_tree_root /
# sw_plugin_manifest_version / sw_session_chat_helper_root) lives in lib.sh:
# workspace-start.sh GATES on the same resolution this file REPORTS on, and a
# second copy here could drift from it.

check_plugin_deps() {
  local i n name required cache_root cache_ver src_root src_ver
  local status message remediation details effective
  n="${#REQUIRED_PLUGIN_NAMES[@]}"
  i=0
  while [ "$i" -lt "$n" ]; do
    name="${REQUIRED_PLUGIN_NAMES[$i]}"
    required="${REQUIRED_PLUGIN_VERSIONS[$i]}"
    i=$((i + 1))

    cache_root="$(sw_newest_cache_root "$name")"
    cache_ver=""
    [ -n "$cache_root" ] && cache_ver="$(sw_plugin_manifest_version "$cache_root")"
    src_root="$(sw_source_tree_root "$name")" || src_root=""
    src_ver=""
    [ -n "$src_root" ] && src_ver="$(sw_plugin_manifest_version "$src_root")"

    details=""
    [ -n "$cache_root" ] && details="installed: ${cache_ver:-unknown} ($cache_root)"
    if [ -n "$src_root" ]; then
      [ -n "$details" ] && details="$details
"
      details="${details}source tree: ${src_ver:-unknown} ($src_root)"
    fi

    if [ -z "$cache_ver" ] && [ -z "$src_ver" ]; then
      add_check "plugins.$name" "$name" "ERROR" \
        "$name is not installed (required >= $required)" \
        "Install it: claude plugin install $name@girishattri-plugins  (or: codex plugin add $name@girishattri-plugins)" \
        "$details"
      continue
    fi

    effective="$cache_ver"
    [ -z "$effective" ] && effective="$src_ver"

    status="OK"
    message="$name $effective (required >= $required)"
    remediation=""
    if ! sw_version_ge "$effective" "$required"; then
      status="ERROR"
      message="$name $effective is BELOW the required >= $required"
      remediation="Update $name to >= $required."
    fi

    # Drift: an installed cache that disagrees with the source checkout this
    # engine was launched from means panes will run a different version than
    # the tree being edited.
    if [ -n "$cache_ver" ] && [ -n "$src_ver" ] && [ "$cache_ver" != "$src_ver" ]; then
      status="$(worse "$status" "WARN")"
      message="$message; installed cache ($cache_ver) drifts from source tree ($src_ver)"
      if [ -z "$remediation" ]; then
        remediation="Reinstall $name so the cached install matches the source tree, or ignore if the drift is intentional."
      fi
    fi

    add_check "plugins.$name" "$name" "$status" "$message" "$remediation" "$details"
  done
}

# ============================================================================
# 3. Config discovery + validation (needs jq)
# ============================================================================
CONFIG_PATH=""
CONFIG_JSON=""
ROOT_ABS=""
# 1 only once config discovery AND full validate_workspace_config both
# succeed. Every check after config.validation gates on this, not merely on
# "$CONFIG_JSON is non-empty" -- a config that failed validation may still
# parse as JSON (CONFIG_JSON non-empty) but must not drive any further
# filesystem/command probe.
CONFIG_VALID=0

check_config() {
  if ! command -v jq >/dev/null 2>&1; then
    add_check "config.discovery" "config discovery" "ERROR" \
      "skipped — jq is not installed, so the config cannot be parsed" \
      "Install jq, then re-run workspace-doctor."
    return 0
  fi

  # config.sh / validate-config.sh are sourced lazily so a missing jq still
  # produces a useful tooling report instead of a hard failure.
  source "$HERE/config.sh"
  source "$HERE/validate-config.sh"

  local resolved discovery_err
  if ! resolved="$(resolve_project_config_path "$CONFIG_OVERRIDE" 2>/dev/null)"; then
    discovery_err="$(resolve_project_config_path "$CONFIG_OVERRIDE" 2>&1 >/dev/null)"
    add_check "config.discovery" "config discovery" "ERROR" \
      "no session-workspace config found" \
      "Pass --config PATH, set \$SESSION_WORKSPACE_CONFIG, or create .agent-workspace/workspace.json at the project root." \
      "$discovery_err"
    return 0
  fi
  CONFIG_PATH="$resolved"
  add_check "config.discovery" "config discovery" "OK" "$CONFIG_PATH"

  local load_err
  if ! CONFIG_JSON="$(load_workspace_config_raw "$CONFIG_PATH" 2>/dev/null)"; then
    load_err="$(load_workspace_config_raw "$CONFIG_PATH" 2>&1 >/dev/null)"
    CONFIG_JSON=""
    add_check "config.validation" "config validation" "ERROR" \
      "config could not be loaded" \
      "Fix the JSON syntax in $CONFIG_PATH." \
      "$load_err"
    return 0
  fi

  if validate_workspace_config "$CONFIG_JSON" "$CONFIG_PATH"; then
    local schema_version
    if schema_version="$(printf '%s' "$CONFIG_JSON" | jq -er '.schema_version | select(. == 1 or . == 2 or . == 3 or . == 4 or . == 5 or . == 6) | tostring' 2>/dev/null)"; then
      CONFIG_VALID=1
      add_check "config.validation" "config validation" "OK" \
        "$CONFIG_PATH is valid (schema_version $schema_version)"
    else
      add_check "config.validation" "config validation" "ERROR" \
        "validated config has an unreadable schema_version" \
        "Re-run validate-config.sh and report this internal consistency error."
    fi
  else
    local joined="" e
    for e in "${VALIDATION_ERRORS[@]}"; do
      [ -n "$joined" ] && joined="$joined
"
      joined="$joined$e"
    done
    add_check "config.validation" "config validation" "ERROR" \
      "${#VALIDATION_ERRORS[@]} validation error(s)" \
      "Fix every error listed above in $CONFIG_PATH; validate-config.sh prints the same list." \
      "$joined"
  fi

  local root_rel cfg_dir
  cfg_dir="$(config_base_dir "$CONFIG_PATH")"
  root_rel="$(printf '%s' "$CONFIG_JSON" | jq -r '.project.root // "."')"
  ROOT_ABS="$(canonicalize_dir "$cfg_dir/$root_rel")"
}

check_release_strategies() {
  [ "$CONFIG_VALID" -eq 1 ] || return 0
  local id deploy
  while IFS=$'\t' read -r id deploy; do
    add_check "orchestration.$id" "release $id" "INFO" "$deploy"
  done < <(printf '%s' "$CONFIG_JSON" | jq -r '
    .orchestration.targets[]? |
    [.id, "deploy=\(.deploy.strategy) align_work_after_release=\(.deploy.align_work_after_release // false)"] | @tsv')
}

# ============================================================================
# 4. Pane cwds
# ============================================================================
check_pane_cwds() {
  [ -n "$CONFIG_JSON" ] || return 0
  [ "$CONFIG_VALID" -eq 1 ] || return 0
  if [ -z "$ROOT_ABS" ]; then
    add_check "panes.cwd" "pane cwds" "ERROR" \
      "project.root does not resolve to an existing directory" \
      "Fix project.root in $CONFIG_PATH."
    return 0
  fi

  local rows status="OK" details="" pane_name cwd_rel optional advisory
  advisory="$(printf '%s' "$CONFIG_JSON" | jq -r '.peers.advisory // false')"
  local n_ok=0 n_skip=0 n_bad=0 remediation=""
  rows="$(printf '%s' "$CONFIG_JSON" | jq -r '
    (.sessions // [])[] | (.panes // [])[]
    | select(has("cwd"))
    | [(.name // "?"), .cwd, ((.optional // false) | tostring)]
    | @tsv
  ')"

  if [ -z "$rows" ]; then
    add_check "panes.cwd" "pane cwds" "OK" "no pane declares a cwd"
    return 0
  fi

  while IFS=$'\t' read -r pane_name cwd_rel optional; do
    [ -z "$pane_name" ] && continue
    # Compact directories have already been resolved by the layout loader.
    # A checkout can be next to its control repository.
    if { [ "$advisory" = true ] && [ -d "$ROOT_ABS/$cwd_rel" ]; } ||
      _resolve_cwd_within_root "$ROOT_ABS" "$cwd_rel" >/dev/null; then
      n_ok=$((n_ok + 1))
      continue
    fi
    [ -n "$details" ] && details="$details
"
    if [ "$optional" = "true" ]; then
      n_skip=$((n_skip + 1))
      details="${details}INFO  $pane_name: optional cwd \"$cwd_rel\" is absent — that pane will be skipped"
      status="$(worse "$status" "INFO")"
    else
      n_bad=$((n_bad + 1))
      details="${details}ERROR $pane_name: cwd \"$cwd_rel\" does not resolve inside the project root ($ROOT_ABS)"
      status="$(worse "$status" "ERROR")"
    fi
  done <<<"$rows"

  [ "$n_bad" -gt 0 ] && remediation="Create the missing directory, correct the cwd, or mark the pane \"optional\": true if it is a child repo that may be absent."
  add_check "panes.cwd" "pane cwds" "$status" \
    "$n_ok resolved, $n_skip optional-absent, $n_bad broken" "$remediation" "$details"
}

# ============================================================================
# 5. Secrets file gates — checks metadata first, then opens the gated file only
#    to resolve secrets.allow[] names with lib.sh's adapter parser. Values are
#    held only in local variables for shape checks and are NEVER emitted.
# ============================================================================
_doctor_secret_value_is_deliverable() {
  local value="$1"
  case "$value" in
    *'${'*':-'*'}'*) return 1 ;;
    \"*\"|\'*\') return 2 ;;
  esac
  return 0
}

check_secrets() {
  [ -n "$CONFIG_JSON" ] || return 0
  [ "$CONFIG_VALID" -eq 1 ] || return 0

  local policy_details
  policy_details="$(printf '%s' "$CONFIG_JSON" | jq -r -L "$HERE" '
    include "secret-policy";
    select((.secrets.allow // [] | length) > 0) |
    secret_keys_by_role as $roles |
    ($roles | to_entries[] | "role " + .key + ": " + (.value | tojson)),
    (secret_entries[].key as $key |
     select([$roles[] | index($key) | select(. != null)] | length == 0) |
     "INFO no effective recipient: " + $key)
  ')" || {
    add_check "secrets.visibility" "secret visibility" "ERROR" "cannot compute secret visibility" \
      "Check the installed secret-policy.jq module and jq runtime."
    return 0
  }
  if [ -n "$policy_details" ]; then
    add_check "secrets.visibility" "secret visibility" "INFO" \
      "effective key names by configured role (no values)" "" "$policy_details"
  fi

  local env_file
  env_file="$(printf '%s' "$CONFIG_JSON" | jq -r '.secrets.env_file // empty')"
  if [ -z "$env_file" ]; then
    add_check "secrets.env_file" "secrets file" "OK" "no secrets.env_file configured — nothing to gate"
    return 0
  fi
  if [ -z "$ROOT_ABS" ]; then
    add_check "secrets.env_file" "secrets file" "ERROR" \
      "cannot gate secrets.env_file — project.root does not resolve" \
      "Fix project.root in $CONFIG_PATH."
    return 0
  fi

  local full
  case "$env_file" in
    /*) full="$env_file" ;;
    *) full="$ROOT_ABS/$env_file" ;;
  esac

  if [ -L "$full" ]; then
    add_check "secrets.env_file" "secrets file" "ERROR" \
      "$env_file is a symlink" \
      "Replace the symlink with a regular, owner-only file inside the project root." \
      "path: $full"
    return 0
  fi
  if [ ! -f "$full" ]; then
    local on_missing
    on_missing="$(printf '%s' "$CONFIG_JSON" | jq -r '.secrets.on_missing // "warn"')"
    if [ "$on_missing" = "fail" ]; then
      add_check "secrets.env_file" "secrets file" "ERROR" \
        "$env_file does not exist (secrets.on_missing: fail)" \
        "Create $full with mode 0600, or set secrets.on_missing to \"warn\"." \
        "path: $full"
    else
      add_check "secrets.env_file" "secrets file" "WARN" \
        "$env_file does not exist (secrets.on_missing: warn)" \
        "Create $full with mode 0600 if any pane needs those keys." \
        "path: $full"
    fi
    return 0
  fi

  local status="OK" details="path: $full" remediation="" mode owner_uid

  # GNU-first stat probes: GNU stat's -f is a FILESYSTEM report, so a
  # BSD-first probe can emit report text before the fallback runs and corrupt
  # the substitution. BSD stat rejects -c cleanly on macOS.
  mode="$(stat -c '%a' "$full" 2>/dev/null || stat -f '%Lp' "$full" 2>/dev/null)"
  if [ "$mode" = "600" ]; then
    details="$details
mode: 0600"
  else
    status="$(worse "$status" "ERROR")"
    details="$details
ERROR mode is ${mode:-unknown}, must be 0600"
    remediation="chmod 600 \"$full\""
  fi

  owner_uid="$(stat -c '%u' "$full" 2>/dev/null || stat -f '%u' "$full" 2>/dev/null)"
  if [ -n "$owner_uid" ] && [ "$owner_uid" != "$(id -u)" ]; then
    status="$(worse "$status" "ERROR")"
    details="$details
ERROR owner uid is $owner_uid, must be $(id -u)"
    [ -n "$remediation" ] && remediation="$remediation; "
    remediation="${remediation}chown $(id -u) \"$full\""
  else
    details="$details
owner: uid ${owner_uid:-unknown} (current user)"
  fi

  if command -v git >/dev/null 2>&1 && git -C "$ROOT_ABS" rev-parse --git-dir >/dev/null 2>&1; then
    local rel_to_root="${full#"$ROOT_ABS"/}"
    if git -C "$ROOT_ABS" check-ignore -q -- "$rel_to_root" 2>/dev/null; then
      details="$details
git-ignored: yes"
    else
      status="$(worse "$status" "ERROR")"
      details="$details
ERROR not git-ignored"
      [ -n "$remediation" ] && remediation="$remediation; "
      remediation="${remediation}add \"$rel_to_root\" to .gitignore"
    fi
  else
    status="$(worse "$status" "WARN")"
    details="$details
WARN git-ignore status unverifiable (project root is not a git repository, or git is missing)"
    [ -n "$remediation" ] && remediation="$remediation; "
    remediation="${remediation}verify by hand that $env_file can never be committed"
  fi

  local message="all gates pass" allow_rows="" key="" value="" value_status
  local resolved_count=0 missing_count=0 quote_count=0 on_missing key_status
  if [ "$status" != "ERROR" ]; then
    on_missing="$(printf '%s' "$CONFIG_JSON" | jq -r '.secrets.on_missing // "warn"')"
    key_status="WARN"
    [ "$on_missing" = "fail" ] && key_status="ERROR"
    allow_rows="$(printf '%s' "$CONFIG_JSON" | jq -r -L "$HERE" 'include "secret-policy"; secret_doctor_keys[]')" || {
      add_check "secrets.env_file" "secrets file" "ERROR" "cannot compute keys for secret file checks" \
        "Check the installed secret-policy.jq module and jq runtime."
      return 0
    }
    while IFS= read -r key; do
      [ -n "$key" ] || continue
      value=""
      value_status=1
      if value="$(_parse_env_file_value "$full" "$key")"; then
        _doctor_secret_value_is_deliverable "$value"
        value_status=$?
      fi
      case "$value_status" in
        0)
          resolved_count=$((resolved_count + 1))
          ;;
        2)
          quote_count=$((quote_count + 1))
          status="$(worse "$status" "WARN")"
          details="$details
WARN quote-wrapped allowed key: $key"
          ;;
        *)
          missing_count=$((missing_count + 1))
          status="$(worse "$status" "$key_status")"
          details="$details
$key_status unresolvable allowed key: $key"
          ;;
      esac
      if [ "$value_status" -ne 0 ] && printf '%s' "$CONFIG_JSON" | jq -e -L "$HERE" 'include "secret-policy"; secret_has_role_rules' >/dev/null; then
        local affected_roles
        affected_roles="$(printf '%s' "$CONFIG_JSON" | jq -c -L "$HERE" --arg k "$key" 'include "secret-policy"; secret_keys_by_role | to_entries | map(select(.value | index($k)) | .key)')"
        details="$details
affected roles for $key: $affected_roles"
      fi
    done <<<"$allow_rows"

    if [ "$missing_count" -gt 0 ]; then
      message="$missing_count allowed key(s) do not resolve (secrets.on_missing: $on_missing)"
      [ "$quote_count" -gt 0 ] && message="$message; $quote_count quote-wrapped key(s) need review"
      [ -n "$remediation" ] && remediation="$remediation; "
      remediation="${remediation}Use one bare KEY=value line per listed key — no export prefix, no \${VAR:-default} expansion, and no surrounding quotes."
    elif [ "$quote_count" -gt 0 ]; then
      message="$quote_count allowed key(s) are quote-wrapped and will be delivered with quote characters"
      [ -n "$remediation" ] && remediation="$remediation; "
      remediation="${remediation}Use one bare KEY=value line per listed key — remove the matching surrounding quotes unless they are intentional."
    elif [ "$status" = "WARN" ]; then
      message="gates pass with a caveat; all $resolved_count allowed key(s) resolve"
    else
      message="all gates pass; all $resolved_count allowed key(s) resolve"
    fi
  fi
  [ "$status" = "ERROR" ] && [ "$missing_count" -eq 0 ] && [ "$quote_count" -eq 0 ] && message="one or more gates FAIL"
  add_check "secrets.env_file" "secrets file" "$status" "$env_file: $message" "$remediation" "$details"
}

# ============================================================================
# 6. State dir — probed WITHOUT creating it (doctor is read-only; creating
#    the dir is workspace-start's job).
# ============================================================================
check_state_dir() {
  [ -n "$CONFIG_JSON" ] || return 0
  [ "$CONFIG_VALID" -eq 1 ] || return 0
  local project_id state_dir
  project_id="$(printf '%s' "$CONFIG_JSON" | jq -r '.project.id // empty')"
  if [ -z "$project_id" ]; then
    add_check "state.dir" "state dir" "ERROR" \
      "project.id is missing, so the state dir cannot be located" \
      "Set project.id in $CONFIG_PATH."
    return 0
  fi
  state_dir="${XDG_STATE_HOME:-$HOME/.local/state}/session-workspace/$project_id"

  if [ ! -d "$state_dir" ]; then
    local probe="$state_dir"
    while [ ! -d "$probe" ] && [ "$probe" != "/" ]; do
      probe="$(dirname "$probe")"
    done
    if [ -w "$probe" ]; then
      add_check "state.dir" "state dir" "INFO" \
        "$state_dir does not exist yet; it will be created (0700) on first start" "" \
        "nearest existing ancestor: $probe (writable)"
    else
      add_check "state.dir" "state dir" "ERROR" \
        "$state_dir does not exist and cannot be created — $probe is not writable" \
        "Fix permissions on $probe, or point \$XDG_STATE_HOME at a writable location."
    fi
    return 0
  fi

  local status="OK" details="" remediation="" mode
  if [ ! -w "$state_dir" ]; then
    status="ERROR"
    details="ERROR not writable"
    remediation="chmod u+rwx \"$state_dir\""
  fi
  mode="$(stat -c '%a' "$state_dir" 2>/dev/null || stat -f '%Lp' "$state_dir" 2>/dev/null)"
  if [ -n "$mode" ] && [ "$mode" != "700" ]; then
    status="$(worse "$status" "WARN")"
    [ -n "$details" ] && details="$details
"
    details="${details}WARN mode is $mode; the umask 077 pattern expects 0700"
    [ -n "$remediation" ] && remediation="$remediation; "
    remediation="${remediation}chmod 700 \"$state_dir\""
  fi
  add_check "state.dir" "state dir" "$status" "$state_dir (mode ${mode:-unknown})" "$remediation" "$details"
}

# ============================================================================
# 6b. Peer orchestrators (schema v6 with `peers`): the engine state file. Read
#     only. A record the loader drops is reported, never removed: cleanup is the
#     mutating verbs' job, and only when tmux answers.
# ============================================================================
check_peers_state() {
  [ -n "$CONFIG_JSON" ] || return 0
  [ "$CONFIG_VALID" -eq 1 ] || return 0
  printf '%s' "$CONFIG_JSON" | jq -e '.schema_version == 6 and (.peers // null) != null' >/dev/null 2>&1 || return 0
  local project_id path status="OK" details="" raw_orch=0 raw_work=0 cfg_orch cfg_first cfg_work raw ver
  project_id="$(printf '%s' "$CONFIG_JSON" | jq -r '.project.id')"
  path="$(sw_instances_path "$project_id")"
  if [ ! -e "$path" ] && [ ! -L "$path" ]; then
    add_check "peers.state" "peers state" "OK" "$path does not exist (no extra orchestrators and no workers recorded)"
  elif [ -L "$path" ]; then
    add_check "peers.state" "peers state" "WARN" "$path is a symlink; the loader ignores it" \
      "Remove the symlink; the engine rewrites the file on the next start."
  else
    if ! jq -e 'type == "object"' "$path" >/dev/null 2>&1; then
      add_check "peers.state" "peers state" "WARN" "$path is malformed (not a JSON object); the loader ignores it" \
        "Stop the peer sessions and remove the file; start recreates it."
    else
      raw_orch="$(jq '(.orchestrators // []) | if type == "array" then length else 0 end' "$path" 2>/dev/null || echo 0)"
      raw_work="$(jq '(.workers // []) | if type == "array" then length else 0 end' "$path" 2>/dev/null || echo 0)"
      cfg_orch="$(printf '%s' "$CONFIG_JSON" | jq '[(.sessions // [])[] | select((.instance.index // 1) > 1)] | length')"
      # The first orchestrator has a record only for its launch choice.
      cfg_first="$(printf '%s' "$CONFIG_JSON" | jq '[(.sessions // [])[] | select(.instance.index == 1 and .instance.selection != null)] | length')"
      cfg_work="$(printf '%s' "$CONFIG_JSON" | jq '[(.sessions // [])[] | (.panes // [])[] | select(.worker != null)] | length')"
      details="$raw_orch orchestrator record(s), $raw_work worker record(s) in the file; $cfg_orch copy session(s) and $cfg_work worker pane(s) in the loaded config"
      if [ "$raw_orch" != "$((cfg_orch + cfg_first))" ] || [ "$raw_work" != "$cfg_work" ]; then
        status="WARN"
        details="$details
WARN the loader drops $((raw_orch - cfg_orch - cfg_first)) orchestrator and $((raw_work - cfg_work)) worker record(s) (wrong shape, unknown checkout or owner, or a duplicate)"
      fi
      add_check "peers.state" "peers state" "$status" "$path: $cfg_orch extra orchestrator(s), $cfg_work worker(s)" \
        "$([ "$status" = "WARN" ] && echo "The next start/stop removes records whose pane is gone; a record that never loads stays until the file is removed.")" "$details"
    fi
  fi
  if [ -n "$(type -P tmux 2>/dev/null)" ]; then
    raw="$(command tmux -V 2>/dev/null)"
    ver="${raw##* }"
    if [ -n "$ver" ] && ! sw_version_ge "$ver" "2.9"; then
      add_check "peers.tmux" "peers tmux" "WARN" "tmux $ver is older than 2.9: hidden worker windows cannot be sized (resize-window)" \
        "Upgrade tmux to >= 3.2."
    fi
  fi
}

# The launch settings of a project layout. Local files and the
# environment only: no network, and no provider CLI is run.
check_launch_lists() {
  [ "$CONFIG_VALID" -eq 1 ] || return 0
  printf '%s' "$CONFIG_JSON" | jq -e '.peers.advisory == true' >/dev/null 2>&1 || return 0
  add_check "peers.knowledge" "knowledge" "INFO" "$(printf '%s' "$CONFIG_JSON" | jq -r -L "$HERE" '
    include "runtime"; compact_knowledge("both") | knowledge_summary')"
  add_check "peers.notifications" "notifications" "INFO" "$(printf '%s' "$CONFIG_JSON" | jq -r -L "$HERE" '
    include "runtime"; compact_notifications | notification_summary')"
  printf '%s' "$CONFIG_JSON" | jq -e '.peers | (.models // .efforts // .lead) != null' >/dev/null 2>&1 || return 0
  local cache="${CODEX_HOME:-$HOME/.codex}/models_cache.json" findings where="" globals="" skipped="" rc=0
  if printf '%s' "$CONFIG_JSON" | jq -e '.peers.lead != null' >/dev/null; then
    add_check "peers.lead" "lead" "INFO" "$(printf '%s' "$CONFIG_JSON" | jq -r '
      .peers.lead as $lead | .roles.lead as $role
      | "session \(.project.id)-lead: runtime=\($role.runtime) model=\($role.agent.model // "inherit") effort=\($role.agent.effort // "inherit")"
        + ([$lead | to_entries[] | select(.key | startswith("max_")) | " \(.key)=\(.value)"] | add // "")')"
  fi
  if printf '%s' "$CONFIG_JSON" | jq -e '.peers | .models.codex != null' >/dev/null ||
     printf '%s' "$CONFIG_JSON" | jq -e '.roles.lead | .runtime == "codex" and (.agent.model // "inherit") != "inherit"' >/dev/null; then
    # A cache that is missing, unreadable or of another shape gives no findings and a failure.
    # `input` fails on an empty file, which plain jq accepts without running the filter.
    if findings="$(jq -nr --argjson cfg "$CONFIG_JSON" '
        input | ([.models[] | {key: (.slug | strings), value: ([.supported_reasoning_levels[].effort | strings])}]
         | if length == 0 or any(.[]; .value | length == 0) then error("shape") else from_entries end) as $known
        | $cfg.peers as $p
        | (if $p.lead != null and $cfg.roles.lead.runtime == "codex"
           then $cfg.roles.lead.agent // {} | with_entries(select(.value != "inherit")) else {} end) as $lead
        | ([($p.models.codex // [])[] | {model: ., efforts: ([($p.efforts // {})[][]] | unique)}]
           + (if $lead.model then [{model: $lead.model, efforts: [$lead.effort // empty]}] else [] end))
        | group_by(.model)[] | {model: .[0].model, efforts: (map(.efforts[]) | unique)}
        | if $known[.model] == null then "WARN model \(.model) is not listed"
          else .model as $m | .efforts[] | select(. as $e | $known[$m] | index($e) == null) | "WARN model \($m) does not list effort \(.)" end' "$cache" 2>/dev/null)"; then
      if [ -n "$findings" ]; then
        add_check "models.codex" "Codex models" "WARN" "Codex's local model list does not have every configured choice: $cache" \
          "Check the names in models, efforts and lead. Start Codex once to refresh its list." "$findings"
      else
        add_check "models.codex" "Codex models" "OK" "Codex's local model list has every configured choice"
      fi
    else
      add_check "models.codex" "Codex models" "INFO" "skipped: no usable local model list at $cache"
    fi
  fi
  printf '%s' "$CONFIG_JSON" | jq -e '.peers | .models == null or .models.claude != null or .lead.runtime == "claude"' >/dev/null || return 0
  if printf '%s' "$CONFIG_JSON" | jq -e '.peers | .models.claude != null or (.lead | .runtime == "claude" and .model != null)' >/dev/null; then
    add_check "models.claude" "Claude models" "INFO" "skipped: Claude Code has no local model list to compare with"
  fi
  [ -z "${CLAUDE_CODE_EFFORT_LEVEL:-}" ] || where="this environment"
  if [ -n "$(type -P tmux 2>/dev/null)" ]; then
    source "$HERE/tmux-lib.sh"
    if sw_tmux_resolve 2>/dev/null; then
      sw_tmux_listing show-environment -g || rc=$?
      globals="$SW_LISTING"
      [ "$rc" -ne 2 ] || skipped=1
    else
      skipped=1
    fi
  fi
  if grep -q '^CLAUDE_CODE_EFFORT_LEVEL=.' <<<"$globals"; then where="${where:+$where and }the tmux server's global environment"; fi
  if [ -n "$where" ]; then
    add_check "effort.environment" "effort variable" "WARN" "CLAUDE_CODE_EFFORT_LEVEL is set in $where; it overrides --effort for Claude Code" \
      "Unset it before you start the workspace. For tmux: tmux set-environment -g -u CLAUDE_CODE_EFFORT_LEVEL"
  fi
  if [ -n "$skipped" ]; then
    add_check "effort.tmux" "effort in tmux" "INFO" "skipped: tmux did not answer, so its global environment was not checked for CLAUDE_CODE_EFFORT_LEVEL"
  fi
}

# A session from before 0.30.0 that is still running (instances.sh). The JSON
# report keeps its checks as they are, so there the notice goes to stderr.
check_old_session() {
  [ "$CONFIG_VALID" -eq 1 ] || return 0
  [ -n "$(type -P tmux 2>/dev/null)" ] || return 0
  source "$HERE/instances.sh"
  sw_tmux_resolve 2>/dev/null || return 0
  local PROJECT_ID notice
  # shellcheck disable=SC2034  # read by sw_legacy_session
  PROJECT_ID="$(printf '%s' "$CONFIG_JSON" | jq -r '.project.id')"
  notice="$(sw_legacy_notice)" || return 0
  if [ "$JSON_MODE" -eq 1 ]; then
    echo "WARNING: $notice" >&2
  else
    add_check "peers.old_session" "old session" "WARN" "$notice"
  fi
}

# ============================================================================
# 7. Runtime capability — PATH resolution only, via `command -v`. NEVER
#    executes the resolved program (no `--version`, no probe of any kind):
#    runtimes.<key>.program is fully config-controlled and ungated (only the
#    runtime *key*, e.g. "claude"/"codex", is a case-matched literal — the
#    program PATH itself is arbitrary, attacker-controlled input in the
#    general case), so running it at all — even with `--version` — would
#    violate this file's strictly-read-only contract.
# ============================================================================
check_runtimes() {
  [ -n "$CONFIG_JSON" ] || return 0
  [ "$CONFIG_VALID" -eq 1 ] || return 0
  local rows rt_name program resolved message
  rows="$(printf '%s' "$CONFIG_JSON" | jq -r '
    (.runtimes // {}) | to_entries[] | [.key, (.value.program // "")] | @tsv
  ')"
  if [ -z "$rows" ]; then
    add_check "runtime" "runtimes" "WARN" "no runtimes are declared" \
      "Declare at least one runtime in $CONFIG_PATH."
    return 0
  fi
  while IFS=$'\t' read -r rt_name program; do
    [ -z "$rt_name" ] && continue
    if [ -z "$program" ]; then
      add_check "runtime.$rt_name" "runtime $rt_name" "ERROR" "no program configured" \
        "Set runtimes.$rt_name.program in $CONFIG_PATH."
      continue
    fi
    if ! resolved="$(command -v -- "$program" 2>/dev/null)" || [ -z "$resolved" ]; then
      add_check "runtime.$rt_name" "runtime $rt_name" "ERROR" \
        "program \"$program\" is not on PATH" \
        "Install \"$program\", or point runtimes.$rt_name.program at its absolute path."
      continue
    fi
    message="$program -> $resolved"
    add_check "runtime.$rt_name" "runtime $rt_name" "OK" "$message"
  done <<<"$rows"
}

# ============================================================================
# 8. Coordination-base drift — the generalized form of the one-off migration.
#    WARN when ledger-shaped files live under a coordination base OTHER than
#    the configured one. Probes the tmp/ and .tmp/ siblings.
# ============================================================================
COORD_BASE_CANDIDATES=(tmp .tmp)
COORD_STORE_NAMES=(scheduler messages contexts)

# _sw_normalize_relpath PATH — strips a leading "./" (repeatedly, so "././x"
# also collapses), purely textually. Used to compare a configured
# stores.base like "./.tmp" against the fixed candidate literal ".tmp"
# without treating them as different bases.
_sw_normalize_relpath() {
  local p="$1"
  while :; do
    case "$p" in
      ./*) p="${p#./}" ;;
      *) break ;;
    esac
  done
  printf '%s' "$p"
}

check_stores_drift() {
  [ -n "$CONFIG_JSON" ] || return 0
  [ "$CONFIG_VALID" -eq 1 ] || return 0
  [ -n "$ROOT_ABS" ] || return 0

  local configured configured_norm cand store dir count total=0 details=""
  configured="$(printf '%s' "$CONFIG_JSON" | jq -r '.stores.base // ".tmp"')"
  configured_norm="$(_sw_normalize_relpath "$configured")"

  for cand in "${COORD_BASE_CANDIDATES[@]}"; do
    [ "$cand" = "$configured_norm" ] && continue
    for store in "${COORD_STORE_NAMES[@]}"; do
      # A store whose stores.overrides entry already resolves to THIS
      # candidate/store path is not drift -- it is exactly where the project
      # deliberately pointed it.
      local override override_abs
      override="$(printf '%s' "$CONFIG_JSON" | jq -r --arg s "$store" '.stores.overrides[$s] // empty')"
      if [ -n "$override" ]; then
        case "$override" in
          /*) override_abs="$override" ;;
          *) override_abs="$ROOT_ABS/$(_sw_normalize_relpath "$override")" ;;
        esac
        [ "$override_abs" = "$ROOT_ABS/$cand/$store" ] && continue
      fi

      dir="$ROOT_ABS/$cand/$store"
      [ -d "$dir" ] || continue
      # Ledger-shaped only: exclude dotfiles (a committed .gitkeep, a stray
      # .DS_Store) so an empty-but-scaffolded directory does not read as
      # drift. Real ledger files (session-chat's *.md/*.tsv, session-scheduler's
      # */*.json/*.md, knowledge's context files) never start with ".".
      count="$(find "$dir" -type f ! -name '.*' 2>/dev/null | wc -l | tr -d ' ')"
      [ "${count:-0}" -eq 0 ] && continue
      total=$((total + count))
      [ -n "$details" ] && details="$details
"
      details="${details}$count file(s) under $cand/$store"
    done
  done

  if [ "$total" -gt 0 ]; then
    add_check "stores.drift" "coordination base drift" "WARN" \
      "$total ledger file(s) live outside the configured coordination base (stores.base=\"$configured\")" \
      "Either move that data under $configured/, or change stores.base to point where the live data already is. Until then those messages/tasks/contexts are invisible to this project." \
      "$details"
  else
    add_check "stores.drift" "coordination base drift" "OK" \
      "no ledger files outside stores.base=\"$configured\""
  fi
}

# ============================================================================
# 9. session-chat helper resolution
# ============================================================================
check_session_chat_helper() {
  [ -n "$CONFIG_JSON" ] || return 0
  [ "$CONFIG_VALID" -eq 1 ] || return 0
  local resolve on_missing root ver details status message
  resolve="$(printf '%s' "$CONFIG_JSON" | jq -r '.behavior.session_chat_helper.resolve // "always"')"
  on_missing="$(printf '%s' "$CONFIG_JSON" | jq -r '.behavior.session_chat_helper.on_missing // "warn"')"

  if [ "$resolve" = "never" ]; then
    add_check "integrations.session_chat_helper" "session-chat helper" "OK" \
      "resolve=never — the helper is not consulted by this project"
    return 0
  fi

  # Exactly the resolution workspace-start.sh gates on, so this report can
  # never claim "start WILL fail" for a helper start would actually accept
  # (or vice versa).
  root="$(sw_session_chat_helper_root)" || root=""

  if [ -z "$root" ]; then
    if [ "$on_missing" = "fail" ]; then
      add_check "integrations.session_chat_helper" "session-chat helper" "ERROR" \
        "helper does not resolve; on_missing=fail, so start WILL fail" \
        "Install session-chat, or set behavior.session_chat_helper.on_missing to \"warn\"."
    else
      add_check "integrations.session_chat_helper" "session-chat helper" "WARN" \
        "helper does not resolve; on_missing=warn, so start will continue with a warning" \
        "Install session-chat to restore inter-pane messaging."
    fi
    return 0
  fi

  ver="$(sw_plugin_manifest_version "$root")" || ver=""
  details="root: $root"
  status="OK"
  message="resolved (version ${ver:-undetectable}), resolve=$resolve, on_missing=$on_missing"
  if [ -z "$ver" ]; then
    status="WARN"
    message="resolved but its version is undetectable, resolve=$resolve, on_missing=$on_missing"
  fi
  add_check "integrations.session_chat_helper" "session-chat helper" "$status" "$message" "" "$details"
}

check_browser_binding() {
  [ "$CONFIG_VALID" -eq 1 ] || return 0
  printf '%s' "$CONFIG_JSON" | jq -e 'has("browser")' >/dev/null || return 0
  local program port project_id profile owner_file owner=""
  program="$(printf '%s' "$CONFIG_JSON" | jq -r '.browser.chrome_program')"
  port="$(printf '%s' "$CONFIG_JSON" | jq -r '.browser.port')"
  project_id="$(printf '%s' "$CONFIG_JSON" | jq -r '.project.id')"
  profile="$(sw_browser_profile_dir "${1:-$project_id}")"
  local check_prefix="${2:-browser}"

  if ! command -v curl >/dev/null 2>&1; then
    add_check "$check_prefix.curl" "browser readiness probe" "ERROR" "curl is not on PATH" "Install curl; browser start uses it to verify the DevTools endpoint."
  else
    add_check "$check_prefix.curl" "browser readiness probe" "OK" "curl resolves"
  fi
  if { case "$program" in /*) [ -x "$program" ] ;; *) command -v "$program" >/dev/null 2>&1 ;; esac; }; then
    add_check "$check_prefix.program" "Chrome executable" "OK" "$program resolves"
  else
    add_check "$check_prefix.program" "Chrome executable" "ERROR" "$program does not resolve" "Set browser.chrome_program to an executable path or command on PATH."
  fi

  owner_file="${XDG_STATE_HOME:-$HOME/.local/state}/session-workspace/browser-ports/$port"
  [ -f "$owner_file" ] && owner="$(sed -n '1p' "$owner_file")"
  if [ -n "$owner" ] && [ "$owner" != "$project_id" ] && sw_browser_probe "$port"; then
    add_check "$check_prefix.port" "browser port allocation" "ERROR" "port $port is owned by project '$owner' and is live" "Choose a different browser.port."
  elif sw_browser_probe "$port"; then
    add_check "$check_prefix.port" "browser port allocation" "OK" "DevTools is ready on 127.0.0.1:$port"
  else
    add_check "$check_prefix.port" "browser port allocation" "INFO" "port $port is allocated; DevTools is not currently running"
  fi
  add_check "$check_prefix.profile" "browser profile" "OK" "$profile (derived, project-isolated)"
}

# A per-session profile also creates the parent directory. A parent
# containing only sessions/ has no legacy profile to migrate.
has_legacy_browser_profile() {
  local path
  [ -d "$1" ] || return 1
  [ -d "$1/sessions" ] || return 0
  for path in "$1"/*; do
    [ "$path" = "$1/sessions" ] || return 0
  done
  return 1
}

check_browser() {
  [ "$CONFIG_VALID" -eq 1 ] || return 0
  local original_config="$CONFIG_JSON" browser_json sid project_id legacy_profile session_profile migration_command
  if printf '%s' "$CONFIG_JSON" | jq -e 'has("browsers")' >/dev/null; then
    project_id="$(printf '%s' "$CONFIG_JSON" | jq -r '.project.id')"
    while IFS= read -r browser_json; do
      sid="$(printf '%s' "$browser_json" | jq -r '.session_id')"
      CONFIG_JSON="$(printf '%s' "$original_config" | jq -c --argjson b "$browser_json" '.browser = $b')"
      check_browser_binding "$project_id/sessions/session-$sid" "browser.$sid"
      legacy_profile="$(sw_browser_profile_dir "$project_id")"
      session_profile="$(sw_browser_profile_dir "$project_id/sessions/session-$sid")"
      if [ ! -e "$session_profile" ] && has_legacy_browser_profile "$legacy_profile"; then
        # Destination is below source: exclude sessions to avoid recursive copies.
        printf -v migration_command 'mkdir -p %q && rsync -a --exclude=/sessions/ -- %q/ %q/' "$session_profile" "$legacy_profile" "$session_profile"
        add_check "browser.$sid.profile_migration" "browser profile migration" "INFO" \
          "Legacy profile exists; the per-session profile is absent." \
          "Stop Chrome first, then copy manually: $migration_command"
      fi
    done < <(printf '%s' "$original_config" | jq -c '.browsers[]')
    CONFIG_JSON="$original_config"
  else
    check_browser_binding
  fi
}


# ============================================================================
# Run every check, in order.
# ============================================================================
check_tooling_tmux
check_tooling_jq
check_tooling_git
check_config
check_release_strategies
check_plugin_deps
check_pane_cwds
check_secrets
check_state_dir
check_peers_state
check_launch_lists
check_old_session
check_runtimes
check_stores_drift
check_session_chat_helper
check_browser

OVERALL="ok"
[ "$WARN_COUNT" -gt 0 ] && OVERALL="warn"
[ "$ERROR_COUNT" -gt 0 ] && OVERALL="error"
EXIT_CODE=0
[ "$ERROR_COUNT" -gt 0 ] && EXIT_CODE=1

# ============================================================================
# Render
# ============================================================================
if [ "$JSON_MODE" -eq 1 ]; then
  if ! command -v jq >/dev/null 2>&1; then
    # jq is exactly what is missing, so hand-emit a minimal valid object
    # rather than pretend the full report could be produced.
    printf '%s\n' '{"config":"","status":"error","errors":1,"warnings":0,"exit_code":1,"checks":[{"id":"tooling.jq","label":"jq","status":"ERROR","message":"jq is not on PATH","remediation":"Install jq: brew install jq (macOS) or apt install jq (Ubuntu).","details":[]}]}'
    exit 1
  fi
  CHECKS_JSON="[]"
  IDX=0
  TOTAL="${#CHECK_IDS[@]}"
  while [ "$IDX" -lt "$TOTAL" ]; do
    DETAILS_JSON="$(printf '%s' "${CHECK_DETAILS[$IDX]}" | jq -R -s 'split("\n") | map(select(length > 0))')"
    CHECKS_JSON="$(printf '%s' "$CHECKS_JSON" | jq -c \
      --arg id "${CHECK_IDS[$IDX]}" \
      --arg check_label "${CHECK_LABELS[$IDX]}" \
      --arg status "${CHECK_STATUSES[$IDX]}" \
      --arg message "${CHECK_MESSAGES[$IDX]}" \
      --arg remediation "${CHECK_REMEDIATIONS[$IDX]}" \
      --argjson details "$DETAILS_JSON" \
      '. + [{id: $id, "label": $check_label, status: $status, message: $message, remediation: $remediation, details: $details}]')"
    IDX=$((IDX + 1))
  done
  jq -n \
    --arg config "$CONFIG_PATH" \
    --arg status "$OVERALL" \
    --argjson errors "$ERROR_COUNT" \
    --argjson warnings "$WARN_COUNT" \
    --argjson exit_code "$EXIT_CODE" \
    --argjson checks "$CHECKS_JSON" \
    '{config: $config, status: $status, errors: $errors, warnings: $warnings, exit_code: $exit_code, checks: $checks}'
  exit "$EXIT_CODE"
fi

echo "session-workspace doctor"
[ -n "$CONFIG_PATH" ] && echo "config: $CONFIG_PATH"
echo

IDX=0
TOTAL="${#CHECK_IDS[@]}"
while [ "$IDX" -lt "$TOTAL" ]; do
  printf '[%-5s] %-34s %s\n' "${CHECK_STATUSES[$IDX]}" "${CHECK_IDS[$IDX]}" "${CHECK_MESSAGES[$IDX]}"
  if [ -n "${CHECK_DETAILS[$IDX]}" ]; then
    while IFS= read -r detail_line; do
      [ -n "$detail_line" ] && printf '          %s\n' "$detail_line"
    done <<<"${CHECK_DETAILS[$IDX]}"
  fi
  if [ -n "${CHECK_REMEDIATIONS[$IDX]}" ]; then
    printf '          -> %s\n' "${CHECK_REMEDIATIONS[$IDX]}"
  fi
  IDX=$((IDX + 1))
done

echo
echo "-----------------------------------------------"
echo "doctor: $ERROR_COUNT error(s), $WARN_COUNT warning(s) — status: $OVERALL"
exit "$EXIT_CODE"
