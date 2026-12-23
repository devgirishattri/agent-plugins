#!/usr/bin/env bash
# instances.sh — engine side of peer orchestrators (schema v6 with `peers`,
# 0.17.0). Sourced by the verbs that change state (start, stop, restart,
# reconcile --apply, show, hide) and by status and doctor.
#
# The engine records the extra orchestrator sessions and the worker panes it
# started in the project state file instances.json (config.sh reads and
# expands it). This file holds the write side, and the rules every mutating
# verb applies the same way:
#
#   * One preamble under the project lock (sw_inst_begin): reload the config,
#     remove records whose pane or session is gone, reload again, then work out
#     who is calling. Nothing here runs for a config without `peers`.
#   * A record is removed only when tmux ANSWERED the scan. A scan that failed
#     (no server, a permission error, a timeout) proves nothing, so it never
#     removes a record and never rewrites the file. A session whose markers
#     cannot be read, or contradict each other, keeps its records too. A verb
#     that creates sessions or panes stops when the scan has such a gap.
#   * The file is written only while this process holds the project lock, by
#     temp file and rename, and only after the config still validates with the
#     candidate records (generated names must not collide with declared ones).
#   * A compact layout uses placement hints only. In a versioned project,
#     the caller is the harness pane named by SESSION_WORKSPACE_PANE_NAME,
#     checked against the pane marker of $TMUX_PANE. An orchestrator may not
#     start, stop, restart or reconcile an orchestrator session, use --force
#     or --owner, or act on a worker another orchestrator owns. A worker may
#     not run a mutating verb. Anyone else is the user.
#
# Caller contract: CONFIG_PATH, CONFIG_JSON and PROJECT_ID are set by the verb.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$HERE/lib.sh"
source "$HERE/config.sh"
source "$HERE/validate-config.sh"
source "$HERE/tmux-lib.sh"

# sw_inst_peers CONFIG_JSON — true for a schema-6 config with `peers`.
sw_inst_peers() {
  printf '%s' "$1" | jq -e '.schema_version == 6 and has("peers")' >/dev/null 2>&1
}

# sw_inst_report STATUS SESSION PANE DETAIL — same line shape as lifecycle.sh.
sw_inst_report() {
  printf '  [%s] %s / %s%s\n' "$1" "$2" "$3" "${4:+ — $4}"
}

# sw_inst_reload — read the config again (the state file may have changed
# while this process waited for the lock) and validate it.
sw_inst_reload() {
  CONFIG_JSON="$(load_workspace_config_raw "$CONFIG_PATH")" || return 1
  if ! validate_workspace_config "$CONFIG_JSON" "$CONFIG_PATH"; then
    echo "ERROR: config failed validation: $CONFIG_PATH" >&2
    print_validation_errors
    return 1
  fi
}

# --- tmux scan ----------------------------------------------------------------

SW_SCAN_PANES="[]"
SW_SCAN_SESSIONS="[]"

# sw_inst_scan — read every pane and session of the tmux server into
# SW_SCAN_PANES / SW_SCAN_SESSIONS. Returns 1 when tmux failed to answer for
# any reason; the caller must then change nothing. The exit status is taken
# from tmux itself, never from a pipeline or a process substitution. A session
# whose markers could not be read has known false. SW_SCAN_UNKNOWN is 1 when tmux
# left any question open; that no server runs is an answer (SW_SCAN_NO_SERVER).
SW_SCAN_UNKNOWN=0
SW_SCAN_NO_SERVER=0

# sw_panes_json LISTING — a listing of sw_list_panes as a JSON array.
sw_panes_json() {
  printf '%s\n' "$1" | jq -Rsc '
    split("\n") | map(select(length > 0) | split("\t")
      | {session: .[0], pane_id: .[1], project: .[2], pane: .[3], dead: (.[4] == "1"), window: (.[5] | tonumber? // 0),
         role: (.[6] // ""), started_by: (.[7] // ""), launched: (.[8] // "")})'
}

sw_inst_scan() {
  local panes_raw sessions_raw="" name known rc=0
  SW_SCAN_PANES="[]"
  SW_SCAN_SESSIONS="[]"
  SW_SCAN_UNKNOWN=0
  SW_SCAN_NO_SERVER=0
  sw_list_panes -a || rc=$?
  panes_raw="$SW_LISTING"
  [ "$rc" -ne 0 ] || sw_list_sessions || rc=$?
  if [ "$rc" -ne 0 ]; then
    if [ "$rc" -eq 1 ]; then SW_SCAN_NO_SERVER=1; else SW_SCAN_UNKNOWN=1; fi
    return 1
  fi
  while IFS=$'\t' read -r name _; do
    [ -n "$name" ] || continue
    known=true
    sw_session_marks "$name" || { known=false; SW_SCAN_UNKNOWN=1; }
    sessions_raw="$sessions_raw$name"$'\t'"$SW_MARK_PROJECT"$'\t'"$SW_MARK_LAYOUT"$'\t'"$known"$'\n'
  done <<<"$SW_LISTING"
  SW_SCAN_PANES="$(sw_panes_json "$panes_raw")" || { SW_SCAN_UNKNOWN=1; return 1; }
  SW_SCAN_SESSIONS="$(printf '%s\n' "$sessions_raw" | jq -Rsc '
    split("\n") | map(select(length > 0) | split("\t") | {session: .[0], project: .[1], origin: .[2], known: (.[3] == "true")})')" || { SW_SCAN_UNKNOWN=1; return 1; }
}

# --- state file ---------------------------------------------------------------

# sw_inst_write INSTANCES_JSON — write instances.json: temp file in the same
# directory, then rename. Refused unless this process holds the project lock,
# and never through a symlink.
sw_inst_write() {
  local json="$1" path dir tmp
  if [ "$SW_LOCK_ACQUIRED" -ne 1 ]; then
    echo "ERROR: internal: the instances file is written only under the project lock" >&2
    return 1
  fi
  path="$(sw_instances_path "$PROJECT_ID")"
  dir="$(dirname "$path")"
  if [ -L "$path" ]; then
    echo "ERROR: $path is a symlink; refusing to write it" >&2
    return 1
  fi
  mkdir -p "$dir" || { echo "ERROR: cannot create $dir" >&2; return 1; }
  tmp="$(mktemp "$dir/instances.json.XXXXXX")" || { echo "ERROR: cannot write $dir" >&2; return 1; }
  if ! printf '%s\n' "$json" > "$tmp" || ! mv -f "$tmp" "$path"; then
    rm -f "$tmp"
    echo "ERROR: could not write $path" >&2
    return 1
  fi
}

# sw_inst_commit NEW_INSTANCES_JSON [CHECK] — write the new records. With CHECK
# (the default) the config is loaded with the candidate first and must still
# validate, because the loader drops a bad record silently. On success
# CONFIG_JSON is the expanded config that includes the candidate.
sw_inst_commit() {
  local new="$1" check="${2:-1}" candidate
  if [ "$check" = "1" ]; then
    candidate="$(load_workspace_config_raw "$CONFIG_PATH" "" "$new")" || return 1
    if ! validate_workspace_config "$candidate" "$CONFIG_PATH"; then
      echo "ERROR: the new record gives names or sessions the config does not accept:" >&2
      print_validation_errors
      return 1
    fi
  fi
  sw_inst_write "$new" || return 1
  sw_inst_reload
}

# sw_inst_stale_filter INSTANCES_JSON — print the records that are still live,
# judged against CONFIG_JSON and the last scan. A worker is live when a
# non-dead pane carrying this project's marker and its name exists in its
# owner's tmux session (any window). An orchestrator copy is live when its tmux
# session exists and carries this project's marker, and counts as live when the
# markers cannot be read or only the config path is ours; the workers it owns
# follow it. The same decides whether the first orchestrator's choice is live.
# While a session from before 0.30.0 runs, the workers that the old
# orchestrator name owns are live too: they are in that session.
sw_inst_stale_filter() {
  local legacy="" legacy_rc=0 origin
  origin="$(sw_layout_origin)" || return 1
  sw_legacy_session >/dev/null || legacy_rc=$?
  # 2 is "tmux did not answer", which proves nothing: keep the records.
  if [ "$legacy_rc" -ne 1 ] && sw_advisory; then legacy="$PROJECT_ID-orchestrator"; fi
  jq -nc --arg legacy "$legacy" --arg origin "$origin" --argjson inst "$1" --argjson cfg "$CONFIG_JSON" \
    --argjson panes "$SW_SCAN_PANES" --argjson sess "$SW_SCAN_SESSIONS" --arg pid "$PROJECT_ID" '
    ($cfg.sessions // []) as $S
    | ($cfg.harness.roles.orchestrator // "") as $orole
    | [$S[] | select(.instance != null)
        | select(.name as $n | any($sess[]; .session == $n
            and ((.known | not) or .project == $pid or ($origin != "" and .origin == $origin))))
        | .instance.index] as $live_copies
    | [$S[] | select((.instance.index // 1) == 1 or ((.instance.index // 0) as $i | $live_copies | index($i) != null))
        | .name as $sname | (.panes // [])[] | select(.role == $orole) | {key: .name, value: $sname}] | from_entries as $owners
    | ([$S[] | .name as $sname | (.panes // [])[] | select(.worker != null) | {pane: .name, session: $sname, worker: .worker}]) as $wpanes
    | {version: 1,
       orchestrators: [($inst.orchestrators // [])[] | select(.index as $i | $live_copies | index($i) != null)],
       workers: [($inst.workers // [])[] | . as $w
         | ($wpanes | map(select(.worker.checkout == $w.checkout and .worker.role == $w.role and .worker["label"] == $w["label"] and .worker.owner == $w.owner))[0]) as $p
         | select(($legacy != "" and $w.owner == $legacy)
             or ($p != null and ($owners[$w.owner] // null) == $p.session
                 and any($panes[]; .session == $p.session and .project == $pid and .pane == $p.pane and (.dead | not))))]}'
}

# sw_inst_cleanup [creates] — remove stale records (see the header). Skipped,
# with the file untouched, when the config has no `peers` or the tmux scan
# failed. A rewrite reloads CONFIG_JSON. With `creates` a scan that leaves a
# question open is an error, because the check below could not be made.
sw_inst_cleanup() {
  local stored fresh scanned=0
  sw_inst_peers "$CONFIG_JSON" || return 0
  sw_inst_scan || scanned=$?
  if [ "${1:-}" = creates ] && [ "$SW_SCAN_UNKNOWN" -eq 1 ]; then
    echo "ERROR: tmux did not answer, so it is unknown which sessions belong to project $PROJECT_ID. Nothing was changed. Run the command again when tmux answers." >&2
    return 1
  fi
  if [ "$scanned" -ne 0 ]; then
    # Without a server the first orchestrator does not run, and a new start of it
    # uses the defaults. The other records stay as they are.
    if [ "${1:-}" = creates ] && [ "$SW_SCAN_NO_SERVER" -eq 1 ]; then
      stored="$(sw_read_instances "$PROJECT_ID")"
      if printf '%s' "$stored" | jq -e 'any(.orchestrators[]; .index == 1)' >/dev/null; then
        sw_inst_commit "$(printf '%s' "$stored" | jq -c '.orchestrators |= map(select(.index != 1))')" 0 || return 1
      fi
    fi
    return 0
  fi
  # Do this before pruning. The per-project registry is also shared by
  # same-ID configs, even when their checkout maps or role names differ.
  local origin
  origin="$(sw_layout_origin)" || return 1
  if printf '%s' "$SW_SCAN_SESSIONS" | jq -e --arg id "$PROJECT_ID" --arg origin "$origin" '
      any(.[]; .known and .project == $id and .origin != $origin)' >/dev/null; then
    echo "ERROR: project ID $PROJECT_ID is live under another workspace configuration. Use that file or a distinct project ID." >&2
    return 1
  fi
  stored="$(sw_read_instances "$PROJECT_ID")"
  fresh="$(sw_inst_stale_filter "$stored")" || return 0
  [ -n "$fresh" ] || return 0
  if [ "$(printf '%s' "$fresh" | jq -c '.')" != "$(printf '%s' "$stored" | jq -c '.')" ]; then
    sw_inst_commit "$(printf '%s' "$fresh" | jq -c '.')" 0 || return 1
  fi
}

# --- record edits (all under the lock; callers pass the result to commit) -------

# sw_caller_pane — the pane name of the caller: SESSION_WORKSPACE_PANE_NAME, or
# the marker of $TMUX_PANE. Empty for a plain terminal. Fails when tmux did not
# answer: a guess would give a copy or a worker to the wrong orchestrator.
# A restart asks once, before its stop, and hands the answer to its start
# (SW_RESTART_CALLER), because the calling pane can end with the stop.
sw_caller_pane() {
  local name="${SESSION_WORKSPACE_PANE_NAME:-}"
  if [ -n "${SW_RESTART_CALLER+set}" ]; then printf '%s' "$SW_RESTART_CALLER"; return 0; fi
  if [ -z "$name" ] && [ -n "${TMUX_PANE:-}" ]; then
    if ! name="$(sw_get_pane_option "$TMUX_PANE" "$MARKER_PANE")"; then
      echo "ERROR: tmux did not answer, so it is unknown which pane runs this command. Nothing was stopped or started. Run the command again when tmux answers." >&2
      return 1
    fi
  fi
  printf '%s' "$name"
}

# sw_has_lead — true for a project layout with a lead block.
sw_has_lead() {
  printf '%s' "$CONFIG_JSON" | jq -e '.peers | .advisory == true and .lead != null' >/dev/null
}

# sw_lead_worker_check [ROWS_JSON] — refuse a worker launch by the lead: each
# orchestrator manages its own workers. With ROWS_JSON (sw_agent_rows) only when a
# worker is among them. It guards against accidents and is not a security boundary.
sw_lead_worker_check() {
  local caller
  sw_has_lead || return 0
  if [ $# -gt 0 ]; then
    printf '%s' "$CONFIG_JSON" | jq -e --argjson rows "$1" '
      any(.sessions[].panes[] | select(.worker != null) | .name; . as $n | any($rows[]; .name == $n))' >/dev/null || return 0
  fi
  caller="$(sw_caller_pane)" || return 1
  [ "$caller" = "$PROJECT_ID-lead" ] || return 0
  echo "ERROR: the lead does not start workers. Nothing was started. Give the work to an orchestrator, which starts its own workers: workspace start development --no-attach" >&2
  return 1
}

# sw_set_starter — who runs this start. CALLER is the pane name as it is, and
# STARTER is the name for the record: `user` for a plain terminal, or when the name
# does not fit there. lead.max_orchestrators counts by the pane marker, so a lead
# that only its own pane marker names is written there too.
sw_set_starter() {
  local LC_ALL=C
  CALLER="$(sw_caller_pane)" || return 1
  STARTER="$CALLER"
  [[ "$STARTER" =~ ^[A-Za-z0-9._-]{1,128}$ ]] || STARTER="user"
  if [ -z "$SW_STARTED_BY" ] && [ "$CALLER" = "$PROJECT_ID-lead" ]; then SW_STARTED_BY="$CALLER"; fi
}

# sw_copy_starter INDEX — the started_by of a new record. When the record was lost and
# the agent still runs, that is who launched it, from the last scan: its pane marker,
# or the user without one. Otherwise it is STARTER, and always in a file without a lead.
sw_copy_starter() {
  if ! sw_has_lead; then printf '%s' "$STARTER"; return 0; fi
  printf '%s' "$SW_SCAN_PANES" | jq -r --arg pid "$PROJECT_ID" --arg n "$1" --arg by "$STARTER" '
    [.[] | select(.project == $pid and .session == $pid + "-development-" + $n
                  and .pane == $pid + "-orchestrator-" + $n and (.dead | not) and .launched != "")][0]
    | if . == null then $by elif .started_by == "" then "user" else .started_by end'
}

# sw_session_alone_check TARGET — may `stop TARGET` end the tmux session of the lead or
# of an orchestrator? Not when a live pane with a workspace name is in it that is not the
# session's own: that agent would end as well. Its own panes carry this project's marker
# and are the lead, or the orchestrator and its workers: those that the records give to it,
# and one without a record that it started. Panes without a workspace name end with the
# session. Known limit: a worker that this orchestrator started with --owner for another
# one, that was moved here and lost its record, counts as its own.
# For the first orchestrator it covers the session from before 0.30.0 too, which the same
# stop ends. When that lookup fails, nothing is stopped. It reads the panes and the records
# itself, because the cleanup of the records must not run before it: that drops the record
# of a worker that was moved.
sw_session_alone_check() {
  local index session legacy_rc=0 panes_rc=0 ends="the lead" owned panes rows others close
  if [ "$1" = lead ]; then
    sw_has_lead || return 0
    session="$PROJECT_ID-lead"
    owned="$(jq -nc --arg s "$session" '[{session: $s, agent: $s}]')" || return 1
  else
    index="$(sw_orchestrator_index "$1")" || return 1
    [ -n "$index" ] || return 0
    session="$PROJECT_ID-development-$index"
    ends="it"
    owned="$(jq -nc --arg s "$session" --arg a "$PROJECT_ID-orchestrator-$index" '[{session: $s, agent: $a}]')" || return 1
    if [ "$index" -eq 1 ]; then
      sw_legacy_session >/dev/null || legacy_rc=$?
      if [ "$legacy_rc" -eq 0 ]; then
        owned="$(printf '%s' "$owned" | jq -c --arg p "$PROJECT_ID" \
          '. + [{session: ($p + "-development"), agent: ($p + "-orchestrator")}]')" || return 1
      elif [ "$legacy_rc" -ne 1 ]; then
        echo "  [unknown] $PROJECT_ID-development — tmux did not answer; the old session was not checked. Nothing was stopped."
        return 1
      fi
    fi
  fi
  sw_list_panes -a || panes_rc=$?
  if [ "$panes_rc" -eq 2 ]; then
    echo "ERROR: tmux did not answer, so it is unknown which panes are in tmux session $session. Nothing was stopped or started. Run the command again when tmux answers." >&2
    return 1
  fi
  panes="$(sw_panes_json "$SW_LISTING")" || return 1
  rows="$(sw_read_instances "$PROJECT_ID" | jq -c --argjson panes "$panes" --argjson owned "$owned" --arg p "$PROJECT_ID" '
    ([.workers[] | {key: ($p + "-" + .checkout + "-" + .role + (if .["label"] == "" then "" else "-" + .["label"] end)), value: .owner}]
      | from_entries) as $owner
    | [$owned[] as $o | $panes[]
       | select(.session == $o.session and .pane != "" and (.dead | not))
       | (.project == $p and (.role == "executor" or .role == "reviewer") and $owner[.pane] == null) as $lost
       | select((.project == $p and (.pane == $o.agent or $owner[.pane] == $o.agent or ($lost and .started_by == $o.agent))) | not)
       | {session, close: (if $lost then "tmux kill-pane -t " + .pane_id else "" end),
          text: (.pane + " (" + .pane_id + ")"
            + (if $lost then " without a worker record" elif .project != $p then " of project " + (if .project == "" then "unknown" else .project end) else "" end))}]')" || return 1
  others="$(printf '%s' "$rows" | jq -r 'map(.text) | join(", ")')" || return 1
  [ -n "$others" ] || return 0
  session="$(printf '%s' "$rows" | jq -r 'map(.session) | unique | join(" and ")')" || return 1
  close="$(printf '%s' "$rows" | jq -r 'map(.close | select(. != "")) | join("; ")
    | if . == "" then "" else " stop --worker does not find a pane without a worker record. If you do not need it, close it: " + . + "." end')" || return 1
  echo "ERROR: tmux session $session also holds $others, which would end with $ends. Nothing was stopped or started. Move each of these panes back to the session of its orchestrator, or stop them: workspace stop all --confirmed ends every session of this project.$close Then run the command again." >&2
  return 1
}

# sw_running_provider SESSION PANE — the launch marker of an agent pane that runs in
# this tmux session, from the last scan. Nothing when it does not run there; a pane
# that was claimed with --no-agents is a shell.
sw_running_provider() {
  printf '%s' "$SW_SCAN_PANES" | jq -r --arg pid "$PROJECT_ID" --arg s "$1" --arg n "$2" '
    [.[] | select(.project == $pid and .session == $s and .pane == $n and (.dead | not)) | .launched][0] // ""'
}

# sw_inst_with_orchestrator INDEX STARTER [SELECTION] — a project layout records who
# started the copy (started_by); STARTER is empty for a versioned one. SELECTION is
# the choice of a start with --runtime, --model or --effort. It replaces a stored one.
sw_inst_with_orchestrator() {
  sw_read_instances "$PROJECT_ID" | jq -c --argjson n "$1" --arg by "$2" --argjson choice "${3:-null}" '
    (if any(.orchestrators[]; .index == $n) then .
     else .orchestrators += [{index: $n} + (if $by == "" or $n == 1 then {} else {started_by: $by} end)] end)
    | if $choice == null then . else .orchestrators |= map(if .index == $n then .selection = $choice else . end) end'
}

# sw_inst_refresh_starters STARTER — name STARTER in the record of every copy
# whose session this run created (SW_CREATED_SESSIONS, lifecycle.sh). With a lead block
# also of one whose agent it launched (SW_LAUNCHED_AGENTS), because the cap counts by
# launch. A copy that was kept keeps the stored one.
sw_inst_refresh_starters() {
  local stored fresh launched=""
  if sw_has_lead; then launched="$SW_LAUNCHED_AGENTS"; fi
  [ -n "$SW_CREATED_SESSIONS$launched" ] && sw_advisory || return 0
  stored="$(sw_read_instances "$PROJECT_ID")"
  fresh="$(jq -nc --argjson inst "$stored" --argjson cfg "$CONFIG_JSON" --arg created "$SW_CREATED_SESSIONS" \
    --arg launched "$launched" --arg by "$1" '
    ([$launched | split("\n")[] | select(. != "") | split(" ")[1]]) as $agents
    | [$cfg.sessions[] | select(.instance != null)
       | select((.name as $n | $created | split("\n") | index($n) != null) or (.panes[0].name as $n | $agents | index($n) != null))
       | .instance.index | select(. != 1)] as $new
    | $inst | .orchestrators |= map(if .index as $i | $new | index($i) != null then .started_by = $by else . end)')" || return 1
  [ "$fresh" = "$(printf '%s' "$stored" | jq -c .)" ] || sw_inst_commit "$fresh" 0
}

# Resolve under the project lock. A labeled retry checks explicit options
# against the existing launch, even after someone edits the role defaults.
# OWNER is the orchestrator pane whose provider a reviewer avoids (runtime.jq): the
# provider that it runs, not the one that the project file names now.
sw_worker_selection() {
  # ROLE NAME OWNER RUNTIME MODEL EFFORT
  local result owner_runtime
  owner_runtime="$(sw_running_provider "$(printf '%s' "$CONFIG_JSON" | jq -r --arg n "$3" \
    '[.sessions[] | select(any(.panes[]; .name == $n)) | .name][0] // ""')" "$3")" || return 1
  result="$(printf '%s' "$CONFIG_JSON" | jq -L "$SW_CONFIG_LIB_DIR" -c --arg running "$owner_runtime" \
    --arg role "$1" --arg name "$2" --arg owner "$3" --arg rt "$4" --arg model "$5" --arg effort "$6" '
    include "runtime";
    . as $cfg
    | [.sessions[].panes[] | select(.name == $name and .worker != null)][0] as $existing
    | (if $running != "" then $running
       else [.sessions[].panes[] | select(.name == $owner) | pane_runtime($cfg; .)][0] end) as $owner_runtime
    | (if $existing then compact_choice($cfg.roles[$role]; $existing) else role_choice($cfg; $role; $owner_runtime) end) as $base
    | start_choice($cfg; $role; $base; {runtime: $rt, model: $model, effort: $effort}; $existing != null; "worker " + $name)')" || return 1
  sw_print_choice "$result"
}

# sw_print_choice RESULT — print the choice of a start_choice result (runtime.jq),
# or its error on stderr and return 1.
sw_print_choice() {
  if printf '%s' "$1" | jq -e 'has("error")' >/dev/null; then
    echo "ERROR: $(printf '%s' "$1" | jq -r '.error')" >&2
    return 1
  fi
  printf '%s' "$1" | jq -ce '.choice'
}

# sw_orchestrator_index TARGET — the number of the orchestrator that TARGET starts
# (`all` starts the first one); nothing for another session.
sw_orchestrator_index() {
  local ps
  ps="$(printf '%s' "$CONFIG_JSON" | jq -r '.peers.session // ""')"
  case "$1" in
    all|"$ps") echo 1 ;;
    *) if [[ "$1" =~ ^${ps}-([0-9]+)$ ]]; then echo "${BASH_REMATCH[1]}"; fi ;;
  esac
}

# sw_orchestrator_selection INDEX RUNTIME MODEL EFFORT — check the launch choice of
# an orchestrator under the project lock, after the scan of sw_inst_begin. Prints
# the choice that this start must record; nothing when it uses what is stored, or
# the defaults. A pane that runs keeps its settings. One without a launched agent
# is a new launch.
sw_orchestrator_selection() {
  local running live=false result
  running="$(sw_running_provider "$PROJECT_ID-development-$1" "$PROJECT_ID-orchestrator-$1")" || return 1
  [ -z "$running" ] || live=true
  if [ -z "$2$3$4" ] && [ "$live" = true ]; then return 0; fi
  result="$(printf '%s' "$CONFIG_JSON" | jq -L "$SW_CONFIG_LIB_DIR" -c --argjson n "$1" --argjson live "$live" \
    --arg running "$running" --arg rt "$2" --arg model "$3" --arg effort "$4" '
    include "runtime";
    . as $cfg
    | ([.sessions[] | select(.instance.index == $n) | .panes[0]][0] // {}) as $pane
    | start_choice($cfg; "orchestrator"; running_choice($cfg; "orchestrator"; compact_choice($cfg.roles.orchestrator; $pane); $running);
        {runtime: $rt, model: $model, effort: $effort}; $live; "orchestrator " + .project.id + "-orchestrator-\($n)")')" || return 1
  result="$(sw_print_choice "$result")" || return 1
  if [ -n "$2$3$4" ] && [ "$live" = false ]; then printf '%s' "$result"; fi
}

sw_inst_with_worker() {
  # CHECKOUT ROLE LABEL OWNER VISIBLE [SELECTION]
  sw_read_instances "$PROJECT_ID" | jq -c --arg c "$1" --arg r "$2" --arg l "$3" --arg o "$4" --argjson v "$5" \
    --argjson choice "${6:-null}" '
    .workers += [{checkout: $c, role: $r, "label": $l, owner: $o, visible: $v}
                 + (if $choice == null then {} else {selection: $choice} end)]'
}

# sw_inst_drop_worker CHECKOUT ROLE LABEL — the records without that worker.
sw_inst_drop_worker() {
  sw_read_instances "$PROJECT_ID" | jq -c --arg c "$1" --arg r "$2" --arg l "$3" '
    .workers |= map(select((.checkout == $c and .role == $r and .["label"] == $l) | not))'
}

# sw_inst_drop_session SESSION_ID — the records without that orchestrator's
# session and without the workers its pane owned. A service session has no
# record. Used after a session is gone for sure, so it does not wait for a scan.
sw_inst_drop_session() {
  local owners index
  owners="$(printf '%s' "$CONFIG_JSON" | jq -c --arg id "$1" --arg orole "$(printf '%s' "$CONFIG_JSON" | jq -r '.harness.roles.orchestrator // ""')" '
    [(.sessions // [])[] | select(.id == $id) | (.panes // [])[] | select(.role == $orole) | .name]')"
  index="$(printf '%s' "$CONFIG_JSON" | jq -r --arg id "$1" '[(.sessions // [])[] | select(.id == $id) | .instance.index][0] // 0')"
  sw_read_instances "$PROJECT_ID" | jq -c --argjson owners "$owners" --argjson idx "$index" '
    .orchestrators |= map(select(.index != $idx))
    | .workers |= map(select(.owner as $o | $owners | index($o) | not))'
}

# sw_inst_set_visible CHECKOUT ROLE LABEL BOOL
sw_inst_set_visible() {
  sw_read_instances "$PROJECT_ID" | jq -c --arg c "$1" --arg r "$2" --arg l "$3" --argjson v "$4" '
    .workers |= map(if .checkout == $c and .role == $r and .["label"] == $l then .visible = $v else . end)'
}

# sw_inst_changed NEW_JSON — true when the records differ from the stored ones.
sw_inst_changed() {
  [ "$(printf '%s' "$1" | jq -c '.')" != "$(sw_read_instances "$PROJECT_ID" | jq -c '.')" ]
}

# --- caps of the lead block -----------------------------------------------------

# sw_agent_sessions TARGET — the tmux names of the orchestrator and lead sessions that
# a start of TARGET brings up, as JSON. `all` is the first orchestrator and the lead.
sw_agent_sessions() {
  local index
  index="$(sw_orchestrator_index "$1")"
  printf '%s' "$CONFIG_JSON" | jq -c --arg t "$1" --arg n "$index" '
    .project.id as $pid
    | (if $n == "" then [] else [$pid + "-development-" + $n] end)
      + (if .peers.lead != null and ($t == "all" or $t == "lead") then [$pid + "-lead"] else [] end)'
}

# sw_agent_rows SESSION_NAMES_JSON [PANE...] — the agent panes that a start of these
# sessions (sw_agent_sessions) keeps or launches, as [{session, name}]. Without PANE
# these are the orchestrator or the lead, and a worker pane that lives there without a launched agent.
sw_agent_rows() {
  local sessions="$1"
  shift
  printf '%s' "$CONFIG_JSON" | jq -c --argjson sessions "$sessions" --argjson panes "$SW_SCAN_PANES" '
    .project.id as $pid | .sessions as $all
    | [$sessions[] as $s | ([$all[] | select(.name == $s) | .panes[] | select(.worker != null) | .name]) as $workers
       | (if ($ARGS.positional | length) > 0 then
            $ARGS.positional[] as $p | $workers[] | select(. == $p or . == $pid + "-" + $p)
          else
            (if $s == $pid + "-lead" then $s else $pid + "-orchestrator-" + ($s | ltrimstr($pid + "-development-")) end),
            ($panes[] | select(.project == $pid and .session == $s and (.dead | not) and .launched == "") | .pane
              | select(. as $n | $workers | index($n) != null))
          end) | {session: $s, name: .}] | unique' --args "$@"
}

# sw_worker_launch_check ROWS_JSON — refuse a recorded worker that this start would
# launch again with a choice that has left the lists. One that runs is kept.
sw_worker_launch_check() {
  local error
  error="$(printf '%s' "$CONFIG_JSON" | jq -L "$SW_CONFIG_LIB_DIR" -r --argjson rows "$1" --argjson panes "$SW_SCAN_PANES" '
    include "runtime";
    . as $cfg | .project.id as $pid
    | [.sessions[] | .name as $s | .panes[] | select(.worker != null) | .name as $n
       | select($rows | index({session: $s, name: $n}) != null)
       | select(any($panes[]; .project == $pid and .session == $s and .pane == $n and (.dead | not) and .launched != "") | not)
       | .role as $role | compact_choice($cfg.roles[$role]; .) | choice_error($cfg; $role; ["runtime", "model", "effort"])
       | select(. != null) | $n + " cannot start with its settings: " + .][0] // ""')" || return 1
  [ -n "$error" ] || return 0
  echo "ERROR: $error. Nothing was started. Use a new label for an allowed choice." >&2
  return 1
}

# sw_elsewhere_check ROWS_JSON NOTHING — refuse to start an agent of these rows
# (sw_agent_rows) that already runs in another tmux session, because its session was
# renamed or its pane was moved. Reads the last sw_inst_scan, which the caller has
# checked for gaps. NOTHING is the end of the message: what this command did not do.
sw_elsewhere_check() {
  local found name here there
  found="$(jq -nr --argjson rows "$1" --argjson panes "$SW_SCAN_PANES" --arg pid "$PROJECT_ID" '
    [$rows[] as $w
     | [$panes[] | select(.project == $pid and .pane == $w.name and (.dead | not) and .launched != "") | .session] as $in
     | select(($in | length) > 0 and ($in | index($w.session)) == null) | [$w.name, $w.session, $in[0]]][0] // empty | @tsv')" || return 1
  [ -n "$found" ] || return 0
  IFS=$'\t' read -r name here there <<<"$found"
  echo "ERROR: $name already runs in tmux session $there, not in $here. $2 Rename that session or move the pane back to $here, or close the pane. Then run the command again." >&2
  return 1
}

# sw_cap_check ROWS_JSON [SESSIONS_JSON] — may this command have these agent panes
# (sw_agent_rows) running? Every number comes from the last sw_inst_scan, which the
# caller has checked for gaps. A pane counts when its agent was launched. One of ROWS
# that runs in its own session is kept and adds nothing. Panes of SESSIONS_JSON do not
# count, because the caller stops them first. Prints the refusal and returns 1.
# An orchestrator counts for the caller that launched its agent. The pane marker says
# who that was; the record is used only for a pane without that marker.
# An agent is a caller with a workspace pane name, from any project; anyone else is
# the user, who gets a warning. The caps guard against accidents. They are not a
# security boundary.
sw_cap_check() {
  local caller counts cap running adds lead_cap lead_running lead_adds nothing="Nothing was started."
  printf '%s' "$CONFIG_JSON" | jq -e '.peers.lead | .max_agents != null or .max_orchestrators != null' >/dev/null || return 0
  [ $# -lt 2 ] || nothing="Nothing was stopped or started."
  caller="$(sw_caller_pane)" || return 1
  counts="$(printf '%s' "$CONFIG_JSON" | jq -r --argjson rows "$1" --argjson gone "${2:-[]}" --argjson panes "$SW_SCAN_PANES" '
    .project.id as $pid | .peers.lead as $caps
    | [.sessions[] | select(.instance.started_by == $pid + "-lead") | .name] as $led
    | [$panes[] | select(.project == $pid and .pane != "" and (.dead | not) and .launched != ""
        and (.role as $r | ["lead", "orchestrator", "executor", "reviewer"] | index($r) != null)
        and (.session as $s | $gone | index($s) == null))] as $live
    | [$rows[] | select(. as $w | any($live[]; .session == $w.session and .pane == $w.name) | not)] as $new
    | [$live[] | select(.role == "orchestrator") | .session as $s
        | select(if .started_by != "" then .started_by == $pid + "-lead" else ($led | index($s)) != null end)] as $by_lead
    | [$caps.max_agents // "-", ($live | length), ($new | length),
       $caps.max_orchestrators // "-", ($by_lead | length),
       ([$new[] | select(.name | ltrimstr($pid + "-orchestrator-") | test("\\A[0-9]+\\z"))] | length)] | @tsv')" || return 1
  IFS=$'\t' read -r cap running adds lead_cap lead_running lead_adds <<<"$counts"
  if [ "$caller" = "$PROJECT_ID-lead" ] && [ "$lead_cap" != - ] && [ "$lead_adds" -gt 0 ] &&
     [ $((lead_running + lead_adds)) -gt "$lead_cap" ]; then
    echo "ERROR: lead.max_orchestrators is $lead_cap, and $lead_running orchestrator(s) that $caller started are running. $nothing The user can run this command in a terminal of their own." >&2
    return 1
  fi
  if [ "$cap" != - ] && [ "$adds" -gt 0 ] && [ $((running + adds)) -gt "$cap" ]; then
    if [ -n "$caller" ]; then
      echo "ERROR: lead.max_agents is $cap, and $running agent pane(s) of project $PROJECT_ID are running. This command would add $adds. $nothing The user can run it in a terminal of their own." >&2
      return 1
    fi
    echo "WARNING: lead.max_agents is $cap. With this command $((running + adds)) agent panes of project $PROJECT_ID run." >&2
  fi
}

# --- caller identity ----------------------------------------------------------

SW_CALLER_NAME=""
SW_CALLER_KIND="user"

# sw_inst_normalize_state_home — make this process use the state home every
# pane of a peers workspace is launched with (sw_state_home: an absolute
# $XDG_STATE_HOME, else $HOME/.local/state). The project lock lives under
# sw_state_root, which reads $XDG_STATE_HOME raw, while instances.json is
# written under sw_state_home; a relative value would give processes in
# different directories different locks for one file. Call it as soon as the
# verb knows the config has `peers`, before the lock.
sw_inst_normalize_state_home() {
  XDG_STATE_HOME="$(sw_state_home)"
  export XDG_STATE_HOME
}

# sw_inst_canon_file PATH — the file's directory made canonical, plus its name.
sw_inst_canon_file() {
  local dir
  dir="$(cd "$(dirname "$1")" 2>/dev/null && pwd -P)" || return 1
  printf '%s/%s\n' "$dir" "$(basename "$1")"
}

# sw_inst_identity_bound MARKED_PROJECT — true when the launch environment of this process
# points at THIS project: SESSION_WORKSPACE_CONFIG is this config, or
# SESSION_WORKSPACE_PROJECT_ROOT is this project's root, or MARKED_PROJECT, the
# project marker of $TMUX_PANE, is this project. A caller of another project's workspace, or a
# plain terminal, is not bound and stays the user.
sw_inst_identity_bound() {
  local mine theirs root proot
  if [ -n "${SESSION_WORKSPACE_CONFIG:-}" ]; then
    theirs="$(sw_inst_canon_file "$SESSION_WORKSPACE_CONFIG")" || theirs=""
    mine="$(sw_inst_canon_file "$CONFIG_PATH")" || mine=""
    [ -n "$theirs" ] && [ "$theirs" = "$mine" ] && return 0
  fi
  if [ -n "${SESSION_WORKSPACE_PROJECT_ROOT:-}" ]; then
    root="$(canonicalize_dir "$SESSION_WORKSPACE_PROJECT_ROOT")" || root=""
    proot="$(printf '%s' "$CONFIG_JSON" | jq -r '.project.root // "."')"
    case "$proot" in
      /*) ;;
      *) proot="$(config_base_dir "$CONFIG_PATH")/$proot" ;;
    esac
    proot="$(canonicalize_dir "$proot")" || proot=""
    [ -n "$root" ] && [ "$root" = "$proot" ] && return 0
  fi
  [ "$1" = "$PROJECT_ID" ]
}

# Only an expanded compact layout carries this internal marker. Owner is
# the window in which a worker lives, never an authorization check here.
sw_advisory() {
  printf '%s' "$CONFIG_JSON" | jq -e '.peers.advisory == true' >/dev/null
}

# sw_legacy_session — before 0.30.0 the first orchestrator session of a
# project layout was named <project>-development. Print that name and return 0
# while such a session of this project and config is live. Return 1 when tmux
# answered and there is none (or no server runs, or its markers name another
# project or config), and 2 when tmux did not answer.
sw_legacy_session() {
  local name="$PROJECT_ID-development" id
  sw_advisory || return 1
  sw_list_sessions || return $?
  [ -n "$(sw_listed_session "$name")" ] || return 1
  sw_session_is_managed "$name" "$PROJECT_ID" || return $?
  id="$(sw_get_session_option "$name" "$MARKER_SESSION")" || return 2
  [ "$id" = development ] || return 1
  printf '%s\n' "$name"
}

# --- upgrade guard --------------------------------------------------------------
# While sw_legacy_session finds the old session, or cannot tell, nothing may
# create or use the first orchestrator: two would then act as the first one. Each
# check runs before anything changes, so also before the stale-record cleanup.

# sw_legacy_notice — one sentence for the read-only verbs while the old session
# runs, or while that is unknown. Prints nothing and returns 1 otherwise.
sw_legacy_notice() {
  local old rc=0
  old="$(sw_legacy_session)" || rc=$?
  if [ "$rc" -eq 2 ]; then
    printf 'tmux did not answer, so it is unknown whether session %s from before 0.30.0 is still running\n' "$PROJECT_ID-development"
    return 0
  fi
  [ "$rc" -eq 0 ] || return 1
  printf 'Session %s from before 0.30.0 is still running, and plan and status do not list its workers; hand off its work, then run: workspace stop development --confirmed\n' "$old"
}

# sw_legacy_refuse OLD_SESSION — print how to move over and exit 1. An empty
# OLD_SESSION means that tmux did not answer.
sw_legacy_refuse() {
  if [ -z "$1" ]; then
    echo "ERROR: tmux did not answer, so it is unknown whether session $PROJECT_ID-development from before 0.30.0 is still running. Nothing was changed. Run the command again when tmux answers." >&2
    exit 1
  fi
  cat >&2 <<EOF
ERROR: session $1 from before 0.30.0 is still running. Nothing was changed.
       The first orchestrator is now $PROJECT_ID-orchestrator-1, in session $PROJECT_ID-development-1. To move to it:
         1. Finish or hand off the work in $1, including its workers.
         2. workspace stop development --confirmed   (ends the old session and the workers inside it)
         3. workspace start development
       Chat messages queued for $PROJECT_ID-orchestrator stay under that name and are not moved.
EOF
  exit 1
}

# sw_legacy_guard TARGET — for a verb that creates or repairs whole sessions.
sw_legacy_guard() {
  local old rc=0
  old="$(sw_legacy_session)" || rc=$?
  [ "$rc" -ne 1 ] || return 0
  [ "$1" = "all" ] || [ "$1" = "$(printf '%s' "$CONFIG_JSON" | jq -r '.peers.session // ""')" ] || return 0
  sw_legacy_refuse "$old"
}

# sw_legacy_guard_worker CHECKOUT ROLE LABEL OWNER — the same for one worker.
# Its owner is the one the start would use: the owner of the record that has
# this label and survives cleanup, else --owner, else the caller's default.
sw_legacy_guard_worker() {
  local old stored records owner="" first rc=0
  old="$(sw_legacy_session)" || rc=$?
  [ "$rc" -ne 1 ] || return 0
  sw_inst_reload || exit 1
  stored="$(sw_read_instances "$PROJECT_ID")"
  records="$stored"
  if sw_inst_scan; then records="$(sw_inst_stale_filter "$stored")" || records="$stored"; fi
  if [ -n "$3" ]; then
    owner="$(printf '%s' "$records" | jq -r --arg c "$1" --arg r "$2" --arg l "$3" '
      [.workers[] | select(.checkout == $c and .role == $r and .["label"] == $l) | .owner][0] // ""')"
  fi
  [ -n "$owner" ] || owner="${4:-$(sw_default_owner)}" || exit 1
  first="$(printf '%s' "$CONFIG_JSON" | jq -r '.peers.session as $ps | [.sessions[] | select(.id == $ps) | .panes[0].name][0] // ""')"
  [ "$owner" = "$first" ] || [ "$owner" = "$PROJECT_ID-orchestrator" ] || return 0
  sw_legacy_refuse "$old"
}

sw_default_owner() {
  local caller
  caller="$(sw_caller_pane)" || return 1
  printf '%s' "$CONFIG_JSON" | jq -r --arg caller "$caller" '
    [.sessions[].panes[]] as $panes |
    ([$panes[] | select(.name == $caller) | (.worker.owner // .name)][0] // $panes[0].name)'
}

# Allocate under the project lock. Both pending records and live named
# panes count, including a pane whose registry record was lost.
sw_random_worker_label() {
  { printf '%s' "$CONFIG_JSON" | jq -r '.sessions[].panes[].name'
    printf '%s' "$SW_SCAN_PANES" | jq -r '.[].pane'
  } | python3 -c '
import secrets, string, sys
used = set(sys.stdin.read().splitlines())
while True:
    suffix = "".join(secrets.choice(string.ascii_lowercase) for _ in range(6))
    if sys.argv[1] + suffix not in used:
        print(suffix)
        break
' "$PROJECT_ID-$1-$2-"
}

# sw_caller_marker OPTION — a marker of $TMUX_PANE. One that is not set is an
# answer, and so is that no server runs. Otherwise a failed lookup says so and
# returns 1: the user may do more than an orchestrator or a worker.
sw_caller_marker() {
  sw_get_pane_option "$TMUX_PANE" "$1" && return 0
  [ "$(sw_tmux_server_state)" = absent ] && return 0
  echo "ERROR: tmux did not answer, so it is unknown which pane runs this command. Nothing was stopped or started. Run the command again when tmux answers." >&2
  return 1
}

# sw_caller_resolve — decide who runs this verb. A name that is not a pane-name
# string is dropped. When $TMUX_PANE carries this project's pane marker the
# marker must agree with the name (it fills in a missing name). A mismatch is
# refused with exit 1: someone is claiming another pane's identity.
# A caller that claims an identity (SESSION_WORKSPACE_PANE_NAME is set, or the
# pane marker supplies one) of THIS project must name a pane of the config.
# A name that is empty, malformed or no pane (for example a worker whose
# record was removed) is refused with exit 1: it is no basis for user
# authority. A caller with no identity, or one bound to another project, is
# the user. A marker lookup that fails is refused with exit 1.
sw_caller_resolve() {
  if sw_advisory; then
    SW_CALLER_KIND="user"
    SW_CALLER_NAME=""
    return 0
  fi
  local raw="${SESSION_WORKSPACE_PANE_NAME-}" name marker="" proj="" pm claimed=0 bound=0
  name="$raw"
  [ "${SESSION_WORKSPACE_PANE_NAME+set}" = "set" ] && claimed=1
  case "$name" in
    *[!A-Za-z0-9._-]*) name="" ;;
  esac
  if [ -n "${TMUX_PANE:-}" ]; then
    proj="$(sw_caller_marker "$MARKER_PROJECT")" || exit 1
    pm="$(sw_caller_marker "$MARKER_PANE")" || exit 1
    [ "$proj" = "$PROJECT_ID" ] && marker="$pm"
  fi
  if [ -n "$marker" ]; then
    if [ -z "$name" ]; then
      name="$marker"
      raw="$marker"
    elif [ "$name" != "$marker" ]; then
      echo "ERROR: caller identity does not match this pane" >&2
      exit 1
    fi
    claimed=1
  fi
  SW_CALLER_NAME="$name"
  SW_CALLER_KIND="user"
  [ "$claimed" -eq 1 ] || return 0
  sw_inst_identity_bound "$proj" && bound=1
  [ "$bound" -eq 1 ] || { SW_CALLER_NAME=""; return 0; }
  SW_CALLER_KIND="$([ -n "$name" ] && printf '%s' "$CONFIG_JSON" | jq -r --arg n "$name" '
    (.harness.roles // {}) as $r
    | ([(.sessions // [])[] | (.panes // [])[] | select(.name == $n)][0].role // "") as $role
    | if $role == "" then "unknown"
      elif $role == $r.orchestrator then "orchestrator"
      elif $role == $r.executor or $role == $r.reviewer then "worker"
      else "user" end' || echo unknown)"
  if [ -z "$SW_CALLER_KIND" ] || [ "$SW_CALLER_KIND" = "unknown" ]; then
    echo "ERROR: harness identity $raw is not a pane of this workspace; nothing was stopped or started" >&2
    exit 1
  fi
}

# sw_caller_deny MESSAGE — refuse with exit 1; nothing has changed yet.
sw_caller_deny() {
  echo "ERROR: $1" >&2
  exit 1
}

# sw_caller_is_orchestrator_target TARGET — true when TARGET names an
# orchestrator session: the declared one, a copy, or a copy that is not
# recorded yet (matched by name, so `start development-3` is caught too).
sw_caller_is_orchestrator_target() {
  local ps
  ps="$(printf '%s' "$CONFIG_JSON" | jq -r '.peers.session // ""')"
  [ -n "$ps" ] || return 1
  [ "$1" = "$ps" ] && return 0
  [[ "$1" =~ ^${ps}-[0-9]+$ ]] && return 0
  printf '%s' "$CONFIG_JSON" | jq -e --arg t "$1" 'any((.sessions // [])[]; .id == $t and .instance != null)' >/dev/null 2>&1
}

# sw_caller_check_session_verb VERB TARGET_GIVEN TARGET WIDEN_ALL FORCE OWNER —
# the rules for a verb that acts on whole sessions. VERB is the word used in
# the message. Prints the refusal and exits 1; returns normally when allowed.
sw_caller_check_session_verb() {
  local verb="$1" given="$2" target="$3" widen="$4" force="$5" owner="$6"
  case "$SW_CALLER_KIND" in
    user) return 0 ;;
    worker) sw_caller_deny "orchestrator.peer_lifecycle: worker pane $SW_CALLER_NAME may not $verb" ;;
  esac
  [ "$force" -eq 0 ] || sw_caller_deny "orchestrator.peer_lifecycle: --force is for the user; orchestrator $SW_CALLER_NAME may not use it"
  [ -z "$owner" ] || sw_caller_deny "orchestrator.peer_lifecycle: --owner is for the user; orchestrator $SW_CALLER_NAME is the owner of the workers it starts"
  [ "$widen" -eq 0 ] || sw_caller_deny "orchestrator.peer_lifecycle: orchestrator $SW_CALLER_NAME may not $verb with --all"
  if [ "$given" -eq 0 ] || [ "$target" = "all" ]; then
    sw_caller_deny "orchestrator.peer_lifecycle: orchestrator $SW_CALLER_NAME may not $verb every session; name one session"
  fi
  if sw_caller_is_orchestrator_target "$target"; then
    sw_caller_deny "orchestrator.peer_lifecycle: orchestrator $SW_CALLER_NAME may not $verb the orchestrator session $target"
  fi
  return 0
}

# sw_caller_check_worker_verb VERB FORCE OWNER_GIVEN — the rules for a verb on
# one worker (stop --worker, show, hide, start --checkout). The ownership test
# is separate (sw_caller_require_owner), because it needs the worker.
sw_caller_check_worker_verb() {
  local verb="$1" force="$2" owner="$3"
  case "$SW_CALLER_KIND" in
    user) return 0 ;;
    worker) sw_caller_deny "orchestrator.peer_lifecycle: worker pane $SW_CALLER_NAME may not $verb" ;;
  esac
  [ "$force" -eq 0 ] || sw_caller_deny "orchestrator.peer_lifecycle: --force is for the user; orchestrator $SW_CALLER_NAME may not use it"
  [ -z "$owner" ] || sw_caller_deny "orchestrator.peer_lifecycle: --owner is for the user; orchestrator $SW_CALLER_NAME is the owner of the workers it starts"
  return 0
}

# sw_caller_require_owner SESSION PANE OWNER — an orchestrator caller acts only
# on its own workers. Another orchestrator's worker gives the [held] line and
# exit 3 (nothing has changed yet).
sw_caller_require_owner() {
  [ "$SW_CALLER_KIND" = "orchestrator" ] || return 0
  [ "$3" = "$SW_CALLER_NAME" ] && return 0
  sw_inst_report "held" "$1" "$2" "owner $3"
  exit 3
}

# sw_inst_begin — the preamble: reload the config under the lock, remove stale
# records, reload again if any were removed, then resolve the caller. Every
# mutating verb calls it right after taking the project lock, for a peers
# config only. A verb that creates sessions or panes passes `creates`
# (sw_inst_cleanup).
sw_inst_begin() {
  sw_inst_reload || exit 1
  # An identity that is no pane is refused before the cleanup writes anything;
  # the second resolve judges it again against the cleaned config (a worker
  # whose record the cleanup removed is no pane any more).
  sw_caller_resolve
  sw_inst_cleanup "$@" || exit 1
  sw_caller_resolve
}

# --- worker helpers -----------------------------------------------------------

# sw_worker_name CONFIG_JSON CHECKOUT ROLE LABEL — the generated pane name.
sw_worker_name() {
  printf '%s' "$1" | jq -r --arg c "$2" --arg r "$3" --arg l "$4" '
    .project.id + "-" + $c + "-" + $r + (if $l == "" then "" else "-" + $l end)'
}

# sw_worker_resolve CONFIG_JSON NAME — print the worker pane row as JSON
# {name, session_id, session_name, window_index, worker} for a worker's full
# pane name or the part after "<project.id>-"; nothing when there is none.
sw_worker_resolve() {
  printf '%s' "$1" | jq -c --arg n "$2" '
    .project.id as $pid
    | [(.sessions // [])[] | . as $s | (.panes // [])[] | select(.worker != null)
       | {name, session_id: $s.id, session_name: $s.name, window_index: ($s.window_index // 0), layout: ($s.layout.name // "tiled"), worker}]
    | (map(select(.name == $n))[0] // map(select(.name == ($pid + "-" + $n)))[0] // empty)'
}

# sw_pane_find_session_wide SESSION_NAME PANE_NAME — print the pane id of the
# live, managed pane with that name anywhere in the session (a hidden worker
# has a window of its own), and its window index, tab-separated. Prints nothing
# and returns 1 when there is none, 2 when tmux did not answer.
sw_pane_find_session_wide() {
  local rows pid widx dead rc result=1
  rows="$(sw_pane_rows "$1" "" "$2")" || return 2
  while IFS=$'\t' read -r pid widx dead _; do
    [ -n "$pid" ] && [ "$dead" != 1 ] || continue
    rc=0
    sw_pane_is_managed "$pid" "$PROJECT_ID" "$2" || rc=$?
    case "$rc" in
      0) printf '%s\t%s\n' "$pid" "$widx"; return 0 ;;
      2) result=2 ;;
    esac
  done <<<"$rows"
  return "$result"
}

# sw_worker_store_args PLAN_JSON PANE_NAME — fill SW_STORE_ARGS with the
# --tasks-dir / --queue arguments agent-pane.py reads: the plan's scheduler
# task store and every inbox queue a session-chat send to that pane can land
# in (the plan's messages stores and both providers' default directories).
# Stop's busy check and start's leftover check read the same files.
SW_STORE_ARGS=()
sw_worker_store_args() {
  local plan="$1" pane="$2" tasks_dir="" dir
  SW_STORE_ARGS=()
  tasks_dir="$(printf '%s' "$plan" | jq -r --arg n "$pane" '
    ([.sessions[].panes[] | select(.name == $n) | .grants[]? | select(.store == "scheduler") | .path]
     + [.sessions[].panes[].grants[]? | select(.store == "scheduler") | .path])[0] // empty')"
  [ -n "$tasks_dir" ] && SW_STORE_ARGS+=(--tasks-dir "$tasks_dir/tasks")
  while IFS= read -r dir; do
    [ -n "$dir" ] && SW_STORE_ARGS+=(--queue "$dir/queue/$pane.tsv")
  done < <({ printf '%s' "$plan" | jq -r '[.sessions[].panes[].grants[]? | select(.store == "messages") | .path] | unique[]'
             printf '%s\n' "$HOME/.claude/messages" "${CODEX_HOME:-$HOME/.codex}/messages"; } | awk '!seen[$0]++')
}
