#!/usr/bin/env bash
# tasks-clean.sh — delete old ledger files and every artifact they own.
# Dry-run by default.
# Usage: tasks-clean.sh [--older-than DAYS] [--status STATUS] [--apply [--preview-sha256 HASH]]
#
# A dry-run prints "Preview SHA256<TAB>HASH" over the store, the filters, the
# listed task ids and orphans, and the content of every file an apply would
# remove. --apply --preview-sha256 HASH deletes only if this run computes the
# same value. A bare --apply does no such check. Because lock waits can outlast
# that check, a digest apply then holds every selected task's lock, selects again
# from disk in a child --digest-only run, and deletes only if that digest matches too.
#
# Per candidate task (updated_at older than the threshold): tasks/<id>.json,
# prompts/<id>.md, prompts/<id>-review.md, prompts/<id>-ack-{done,blocked,review}.md,
# prompts/<id>-verdict-<event>.md (+ -notice.md) for each recorded verdict event,
# handoffs/<id>/, locks/<id>.lock/ and the drafts that crashed assignments left
# (locks/<id>.prompt.??????). Exact names only — never <id>-* globs.
# A candidate still referenced by a surviving task's depends_on is KEPT, so
# cleanup never turns an assignable task into an unmet-dependency one.
# The same run also sweeps ORPHANS: handoff dirs and known-suffix prompt files
# whose task JSON is gone and whose mtime is older than the threshold.
set -uo pipefail

source "$(dirname "$0")/lib.sh"

require_jq || exit 1
ensure_dirs || exit 1

USAGE="Usage: tasks-clean.sh [--older-than DAYS] [--status done|blocked|...] [--apply [--preview-sha256 HASH]]"

DAYS=7
STATUS_FILTER=""
APPLY=0
PREVIEW_SHA=""
DIGEST_ONLY=0
while [ $# -gt 0 ]; do
  case "$1" in
    --older-than)
      [ "$#" -ge 2 ] && [ -n "$2" ] || { echo "ERROR: --older-than requires a value (days). $USAGE" >&2; exit 1; }
      DAYS="$2"; shift 2 ;;
    --status)
      [ "$#" -ge 2 ] && [ -n "$2" ] || { echo "ERROR: --status requires a value. $USAGE" >&2; exit 1; }
      STATUS_FILTER="$2"; shift 2 ;;
    --apply)      APPLY=1; shift ;;
    --digest-only) DIGEST_ONLY=1; shift ;;
    --preview-sha256)
      [ "$#" -ge 2 ] && [[ "$2" =~ ^[a-f0-9]{64}$ ]] || { echo "ERROR: --preview-sha256 requires 64 lowercase hex characters. $USAGE" >&2; exit 1; }
      PREVIEW_SHA="$2"; shift 2 ;;
    -h|--help)
      echo "$USAGE"
      exit 0
      ;;
    *) echo "ERROR: unknown arg: $1" >&2; exit 1 ;;
  esac
done

if ! [[ "$DAYS" =~ ^[0-9]+$ ]]; then
  echo "ERROR: --older-than must be an integer number of days." >&2
  exit 1
fi
DAYS=$((10#$DAYS))   # decimal everywhere: "010" is ten days, not octal eight

if [ -n "$PREVIEW_SHA" ] && [ "$APPLY" -ne 1 ]; then
  echo "ERROR: --preview-sha256 is only valid with --apply. $USAGE" >&2
  exit 1
fi
if [ "$DIGEST_ONLY" -eq 1 ] && [ "$APPLY" -eq 1 ]; then
  echo "ERROR: --digest-only is not valid with --apply. $USAGE" >&2
  exit 1
fi

# The artifact lists below are line-based, so a line break in the store path
# cannot be represented. The resolved path is captured byte for byte.
resolved=$(cd "$SCHEDULER_DIR" && pwd -P && printf x) || { echo "ERROR: could not resolve the store path. Nothing was deleted." >&2; exit 1; }
resolved=${resolved%x}; resolved=${resolved%$'\n'}
case "$SCHEDULER_DIR$resolved" in
  *$'\n'*)
    echo "ERROR: store path contains a line break: refusing. Nothing was deleted." >&2
    exit 1 ;;
esac

now=$(date +%s)
threshold=$((now - DAYS * 86400))

# file_mtime <path> -> epoch seconds (BSD stat first, then GNU); 0 on failure.
file_mtime() {
  local m
  m=$(stat -f %m "$1" 2>/dev/null) || m=$(stat -c %Y "$1" 2>/dev/null) || m=0
  printf '%s\n' "${m:-0}"
}

# Protect owners, FIFO tickets and all their prerequisites. Legacy stores
# still need no Python. An unreadable reservation cannot authorize deletion.
resource_tasks() {
  if [ -e "$SCHEDULER_DIR/resources" ] || [ -L "$SCHEDULER_DIR/resources" ]; then
    python3 -I -B "$(dirname "$0")/resource_state.py"
  fi
}
reserved=$(resource_tasks) || exit 1
is_reserved() {
  [[ $'\n'"$reserved"$'\n' == *$'\n'"$1"$'\n'* ]]
}

# --- Phase 1: task candidates ---
shopt -s nullglob
files=("$TASKS_DIR"/*.json)
shopt -u nullglob

protected=()       # contracted tasks and open resource reservations
candidates=()      # task JSON paths
candidate_ids=()   # their ids (from file content, validated)
for f in ${files[@]+"${files[@]}"}; do
  updated=$(jq -r '.updated_at' "$f" 2>/dev/null) || continue
  status=$(jq -r '.status' "$f" 2>/dev/null) || continue
  id=$(jq -r '.id' "$f" 2>/dev/null) || continue
  epoch=$(iso_to_epoch "$updated")
  if [ "$epoch" -le 0 ]; then
    echo "WARN: skipping $(basename "$f"): invalid updated_at '$updated'." >&2
    continue
  fi
  [ "$epoch" -ge "$threshold" ] && continue
  if [ -n "$STATUS_FILTER" ] && [ "$status" != "$STATUS_FILTER" ]; then continue; fi
  # The id comes from file content; validate so a crafted .id like "../../x"
  # can never steer a delete outside the ledger (validate_task_id forbids "/").
  if ! validate_task_id "$id" >/dev/null 2>&1 || [ "$(task_path "$id")" != "$f" ]; then
    echo "WARN: skipping $(basename "$f"): .id '$id' does not match its filename." >&2
    continue
  fi
  # Verification contracts keep their task and evidence in v1: cleanup never
  # deletes a contracted task, whatever its status or age.
  if jq -e 'has("contract")' "$f" >/dev/null 2>&1; then
    protected+=("kept $id (verification contract retained)")
    continue
  fi
  if is_reserved "$id"; then
    protected+=("kept $id (resource reservation or prerequisite)")
    continue
  fi
  candidates+=("$f")
  candidate_ids+=("$id")
done

# Reverse-dependency guard: keep any candidate that a SURVIVING task (one not
# also being deleted) still lists in depends_on.
is_candidate() {
  local x
  for x in "${candidate_ids[@]+"${candidate_ids[@]}"}"; do [ "$x" = "$1" ] && return 0; done
  return 1
}
kept_lines=("${protected[@]+"${protected[@]}"}")
final_ids=()
for cid in "${candidate_ids[@]+"${candidate_ids[@]}"}"; do
  referrers=""
  for f in ${files[@]+"${files[@]}"}; do
    rid=$(jq -r '.id' "$f" 2>/dev/null) || continue
    [ "$rid" = "$cid" ] && continue
    is_candidate "$rid" && continue
    if jq -e --arg d "$cid" '(.depends_on // []) | index($d) != null' "$f" >/dev/null 2>&1; then
      referrers="${referrers:+$referrers, }$rid"
    fi
  done
  if [ -n "$referrers" ]; then
    kept_lines+=("kept $cid (referenced by $referrers)")
  else
    final_ids+=("$cid")
  fi
done

# --- Phase 2: orphan sweep ---
# A prompt file <X>.md is OWNED if task X exists, or if X ends with a known
# packet suffix and the task with that suffix stripped exists (so task
# "a-review"'s base prompt is never mistaken for task "a"'s review packet).
prompt_owned() {
  local stem="$1" suffix
  task_exists "$stem" && return 0
  for suffix in -review -ack-done -ack-blocked -ack-review; do
    case "$stem" in
      *"$suffix")
        task_exists "${stem%"$suffix"}" && return 0 ;;
    esac
  done
  # Verdict artifacts: <id>-verdict-<16 hex> and its -notice.
  if [[ "$stem" =~ ^(.+)-verdict-[a-f0-9]{16}(-notice)?$ ]]; then
    task_exists "${BASH_REMATCH[1]}" && return 0
  fi
  return 1
}
orphans=()
shopt -s nullglob
for p in "$PROMPTS_DIR"/*.md; do
  stem=$(basename "$p" .md)
  prompt_owned "$stem" && continue
  [ "$(file_mtime "$p")" -lt "$threshold" ] || continue
  orphans+=("$p")
done
for d in "$HANDOFFS_DIR"/*/; do
  d="${d%/}"
  hid=$(basename "$d")
  task_exists "$hid" && continue
  [ "$(file_mtime "$d")" -lt "$threshold" ] || continue
  orphans+=("$d")
done
shopt -u nullglob

# --- Report / apply ---
n_tasks=${#final_ids[@]}
n_orphans=${#orphans[@]}

# SHA-256 tool, in lib.sh file_sha256 order; non-zero when neither exists.
pick_hasher() {
  if command -v shasum >/dev/null 2>&1; then HASHER=(shasum -a 256)
  elif command -v sha256sum >/dev/null 2>&1; then HASHER=(sha256sum)
  else return 1; fi
}

# manifest_fields <root> <path>...: for each path, NUL-terminated name relative
# to <root> and what a removal would take: sha256=<hex>, symlink=<target>, dir or
# other. A missing or unreadable file is an error, never a skip. Files are hashed
# in one xargs batch and matched by position, not by the name the tool prints.
manifest_fields() {
  local root="$1" p out line target i=0 files=() hashes=()
  shift
  for p in "$@"; do
    if [ -f "$p" ] && [ ! -L "$p" ]; then files+=("$p"); fi
  done
  if [ "${#files[@]}" -gt 0 ]; then
    out=$(printf '%s\0' "${files[@]}" | xargs -0 "${HASHER[@]}" 2>/dev/null) || return 1
    while IFS= read -r line; do
      line=${line#\\}   # both tools prefix "\" when they escape a name
      line=${line%% *}
      [[ "$line" =~ ^[a-f0-9]{64}$ ]] || return 1
      hashes+=("$line")
    done <<<"$out"
    [ "${#hashes[@]}" -eq "${#files[@]}" ] || return 1
  fi
  for p in "$@"; do
    printf 'path=%s\0' "${p#"$root"/}" || return 1
    if [ -L "$p" ]; then
      # -n plus printf x gives the exact target, trailing newlines included.
      target=$(readlink -n "$p" && printf x) || return 1
      target=${target%x}
      printf 'symlink=%s\0' "$target"
    elif [ -f "$p" ]; then
      printf 'sha256=%s\0' "${hashes[i]}"
      i=$((i + 1))
    elif [ -d "$p" ]; then printf 'dir\0'
    elif [ -e "$p" ]; then printf 'other\0'
    else return 1
    fi
  done
}

is_final() {
  local x
  for x in "${final_ids[@]+"${final_ids[@]}"}"; do [ "$x" = "$1" ] && return 0; done
  return 1
}

# Every path under <path> that "rm -rf <path>" takes; nothing when it is absent.
removal_tree() {
  [ -e "$1" ] || [ -L "$1" ] || return 0
  find "$1" -print0
}

# The verdict and prompt files the selected tasks own, listed ONCE in this shell:
# the digest and the delete loop both use this list, so apply cannot remove a
# file the preview did not cover. An artifact that is a surviving task's base
# prompt is neither bound nor removed. A failed lookup stops the run.
own_ids=()
own_paths=()
for id in "${final_ids[@]+"${final_ids[@]}"}"; do
  if ! verdicts=$(task_verdict_artifacts "$id") || ! prompts=$(task_prompt_artifacts "$id"); then
    echo "ERROR: could not list the files that task $id owns. Nothing was deleted." >&2
    exit 1
  fi
  while IFS= read -r artifact; do
    [ -n "$artifact" ] || continue
    [ -e "$artifact" ] || [ -L "$artifact" ] || continue
    stem=$(basename "$artifact" .md)
    if [ "$stem" != "$id" ] && task_exists "$stem" && ! is_final "$stem"; then continue; fi
    own_ids+=("$id")
    own_paths+=("$artifact")
  done <<<"$verdicts"$'\n'"$prompts"
done

# Every path the delete loop below removes, NUL-terminated. Keep the two in step.
removal_paths() {
  local id o
  for id in "${final_ids[@]+"${final_ids[@]}"}"; do
    printf '%s\0' "$(task_path "$id")"
    removal_tree "$(handoff_dir "$id")" || return 1
  done
  if [ "${#own_paths[@]}" -gt 0 ]; then
    printf '%s\0' "${own_paths[@]}"
  fi
  for o in "${orphans[@]+"${orphans[@]}"}"; do
    removal_tree "$o" || return 1
  done
  return 0
}

# What a confirmation covers, one NUL-terminated field each, so a newline in a
# file name cannot make two selections hash alike. The current time is never an
# input.
selection_fields() {
  local store p complete=0 paths=()
  store=$(cd "$SCHEDULER_DIR" && pwd -P && printf x) || return 1
  store=${store%x}; store=${store%$'\n'}
  printf '%s\0' "tasks-clean/preview/v1" "store=$store" "older-than=$DAYS" \
    "status=$STATUS_FILTER" "tasks=$n_tasks" "orphans=$n_orphans" || return 1
  if [ "$n_tasks" -gt 0 ]; then
    printf 'task=%s\0' "${final_ids[@]}" | LC_ALL=C sort -z || return 1
  fi
  if [ "$n_orphans" -gt 0 ]; then
    printf 'orphan=%s\0' "${orphans[@]#"$SCHEDULER_DIR"/}" | LC_ALL=C sort -z || return 1
  fi
  # The trailing empty record arrives only when the whole enumeration succeeded.
  while IFS= read -r -d '' p; do
    if [ -z "$p" ]; then complete=1; else paths+=("$p"); fi
  done < <(removal_paths | LC_ALL=C sort -z -u && printf '\0')
  [ "$complete" -eq 1 ] || return 1
  if [ "${#paths[@]}" -gt 0 ]; then
    manifest_fields "$SCHEDULER_DIR" "${paths[@]}" || return 1
  fi
}
selection_digest() {
  local out
  pick_hasher || return 1
  out=$(selection_fields | "${HASHER[@]}" 2>/dev/null) || return 1
  out=${out%% *}
  [[ "$out" =~ ^[a-f0-9]{64}$ ]] || return 1
  printf '%s\n' "$out"
}

# Internal: --digest-only prints the digest alone on stdout, or nothing when
# the selection is empty. The under-lock check below reads this, so no task or
# orphan name in a report line can pass for the digest.
if [ "$DIGEST_ONLY" -eq 1 ]; then
  if [ "$n_tasks" -eq 0 ] && [ "$n_orphans" -eq 0 ]; then exit 0; fi
  selection_digest || exit 1
  exit 0
fi

# Compare before the first rm, and before the "nothing to clean" exits: an
# emptied selection is a changed selection too.
if [ -n "$PREVIEW_SHA" ]; then
  if ! digest=$(selection_digest); then
    echo "ERROR: cannot check --preview-sha256: a file could not be hashed, or there is no working shasum or sha256sum. Nothing was deleted." >&2
    exit 1
  fi
  if [ "$digest" != "$PREVIEW_SHA" ]; then
    echo "ERROR: cleanup selection changed. Nothing was deleted. Preview again and obtain fresh confirmation." >&2
    exit 1
  fi
fi

if [ "$n_tasks" -eq 0 ] && [ "$n_orphans" -eq 0 ]; then
  echo "Nothing to clean (older than ${DAYS}d${STATUS_FILTER:+, status=$STATUS_FILTER})."
  for k in "${kept_lines[@]+"${kept_lines[@]}"}"; do echo "  $k"; done
  exit 0
fi

if [ "$APPLY" -ne 1 ]; then
  digest=""
  if ! digest=$(selection_digest) && pick_hasher; then
    echo "ERROR: no preview digest: a file to delete could not be hashed. Inspect the store and preview again." >&2
    exit 1
  fi
  echo "DRY-RUN: would delete ${n_tasks} task(s) older than ${DAYS}d${STATUS_FILTER:+, status=$STATUS_FILTER} (plus their prompt, packet, and handoff files):"
  for id in "${final_ids[@]+"${final_ids[@]}"}"; do
    status=$(task_get "$id" '.status')
    printf '  %s\t%s\t%s\n' "$id" "$status" "$(basename "$(task_path "$id")")"
  done
  for k in "${kept_lines[@]+"${kept_lines[@]}"}"; do echo "  $k"; done
  if [ "$n_orphans" -gt 0 ]; then
    echo "Orphans (no task JSON, older than ${DAYS}d): ${n_orphans}"
    for o in "${orphans[@]}"; do echo "  ${o#"$SCHEDULER_DIR"/}"; done
  fi
  if [ -n "$digest" ]; then
    printf 'Preview SHA256\t%s\n' "$digest"
    echo
    echo "Re-run with the same filters plus --apply --preview-sha256 $digest to actually delete."
  else
    echo "WARN: no preview digest (needs shasum or sha256sum)." >&2
    echo
    echo "Install shasum or sha256sum, then preview again. That preview prints the command to delete exactly what it lists."
  fi
  exit 0
fi

# Digest mode: take every task lock, then select again from disk before the
# first rm. The arrays above are cached, so only a fresh process can tell.
held=()
release_held() {
  local id ids=("${held[@]+"${held[@]}"}")
  held=()
  for id in "${ids[@]+"${ids[@]}"}"; do task_unlock "$id"; done
}
if [ -n "$PREVIEW_SHA" ]; then
  trap release_held EXIT
  trap 'exit 129' HUP
  trap 'exit 130' INT
  trap 'exit 143' TERM
  for id in "${final_ids[@]+"${final_ids[@]}"}"; do
    if ! task_lock "$id"; then
      echo "ERROR: could not take the lock of task $id. Nothing was deleted. Try again later." >&2
      exit 1
    fi
    held+=("$id")
  done
  if [ "$n_tasks" -gt 0 ]; then
    again_args=(--older-than "$DAYS")
    [ -z "$STATUS_FILTER" ] || again_args+=(--status "$STATUS_FILTER")
    if ! again=$("$BASH" "$0" "${again_args[@]}" --digest-only 2>/dev/null); then
      echo "ERROR: could not select again under the task locks. Nothing was deleted." >&2
      exit 1
    fi
    # The whole of the child's stdout must be the confirmed digest.
    if [ "$again" != "$PREVIEW_SHA" ]; then
      echo "ERROR: cleanup selection changed. Nothing was deleted. Preview again and obtain fresh confirmation." >&2
      exit 1
    fi
  fi
fi

# A bare --apply locks one task at a time; digest mode already holds them all.
unlock_unheld() { [ -n "$PREVIEW_SHA" ] || task_unlock "$1"; }

deleted=0
for id in "${final_ids[@]+"${final_ids[@]}"}"; do
  # Delete under the task lock and re-check, so a contract attached (or a
  # writer that started) after the scan above cannot lose its task.
  if [ -z "$PREVIEW_SHA" ] && ! task_lock "$id"; then
    echo "WARN: kept $id: its task lock could not be taken." >&2
    continue
  fi
  if task_has_contract "$id"; then
    unlock_unheld "$id"
    echo "WARN: kept $id: a verification contract was attached during cleanup." >&2
    continue
  fi
  # The digest child has already checked every task under lock. A bare
  # apply must recheck this one after waiting for its lock.
  if [ -z "$PREVIEW_SHA" ]; then
    reserved=$(resource_tasks) || { task_unlock "$id"; exit 1; }
    if is_reserved "$id"; then
      task_unlock "$id"
      echo "kept $id (resource reservation or prerequisite)"
      continue
    fi
  fi
  rm -f "$(task_path "$id")"
  i=0
  while [ "$i" -lt "${#own_paths[@]}" ]; do
    if [ "${own_ids[i]}" = "$id" ]; then
      artifact=${own_paths[i]}
      # Dual-ownership rule (same as the orphan sweep): prompts/<id>-review.md
      # is ALSO the base prompt of a task literally named "<id>-review". If such
      # a task still exists, its prompt stays.
      stem=$(basename "$artifact" .md)
      if [ "$stem" = "$id" ] || ! task_exists "$stem"; then rm -f "$artifact"; fi
    fi
    i=$((i + 1))
  done
  rm -rf "$(handoff_dir "$id")"
  unlock_unheld "$id"
  deleted=$((deleted + 1))
done
orphans_deleted=0
for o in "${orphans[@]+"${orphans[@]}"}"; do
  rm -rf "$o"
  orphans_deleted=$((orphans_deleted + 1))
done
release_held
echo "Deleted ${deleted} task(s) with their prompt, packet, and handoff files; removed ${orphans_deleted} orphan(s)."
for k in "${kept_lines[@]+"${kept_lines[@]}"}"; do echo "  $k"; done
