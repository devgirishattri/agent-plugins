#!/usr/bin/env bash
# memory-auto-capture.sh — knowledge autonomous-capture ENFORCEMENT wrapper
# (shared, byte-identical across providers). The capture flow — the Claude opt-in
# `type:"prompt"` Stop hook (assets/capture-stop-hook.md), implicit `remember`
# selection (both providers), or a manual staging
# pass — asks the AGENT for one bounded capture; the agent stages 0-N structured
# candidates and routes them THROUGH THIS WRAPPER. The wrapper is the single
# enforcement point:
# it caps count/bytes, rejects secrets, does a cheap duplicate check, and then
# delegates each ACCEPTED candidate to `memory-remember.sh --staged` — the ONLY
# writer path it ever invokes.
#
# It NEVER inspects a transcript, NEVER decides what is memory-worthy (the model
# does that), NEVER calls any other writer subcommand (apply/index/retire/purge/
# bootstrap), and NEVER edits MEMORY.md, authoritative memory files, docs,
# context snapshots, trackers, or AGENTS.md. Every write lands ONLY in
# `.agents/memory/.inbox/<sha256>.md` via the delegated writer; `/consolidate`
# remains the human/agent persist gate.
#
# Usage:
#   memory-auto-capture.sh [--store <path>] --batch-dir <dir>
#   memory-auto-capture.sh [--store <path>] --staged <file> [--staged <file> ...]
#
# `--batch-dir` accepts a directory of staged candidate files (*.md, processed
# in C-locale name order). `--staged` names individual staged files (repeatable).
# `--store` is optional and resolves exactly like the other surfaces when omitted.
#
# Env tunables:
#   KNOWLEDGE_AUTO_CAPTURE_LIMIT        max candidates ACCEPTED per pass (default 3)
#   KNOWLEDGE_AUTO_CAPTURE_MAX_PENDING  skip the whole pass when the inbox already
#                                       holds >= this many pending candidates (default 20)
#   KNOWLEDGE_AUTO_CAPTURE_MAX_BYTES    hard per-candidate raw-byte cap (default 4096)
#   KNOWLEDGE_AUTO_CAPTURE_SESSION_LIMIT  max PENDING auto_capture candidates per
#                                       origin session (default 5). This is a
#                                       PENDING limit, NOT a lifetime budget:
#                                       consolidating/dismissing frees capacity.
#
# The wrapper REQUIRES `source: auto_capture` on every candidate (any other
# source is rejected with no write; manual captures use memory-remember.sh).
# Numeric tunables are bounded decimals 0..999999 (leading zeros stripped,
# base 10); empty, signed, non-numeric or longer values fall back to the default.
# Every `source: auto_capture` candidate MUST carry a staged `evidence:` field
# (file:line, commit, or a quoted user statement; single line, <= 300 bytes).
# The writer (memory-write.sh capture, exit 7) is AUTHORITATIVE for evidence,
# MAX_PENDING and the per-session cap, enforced under the store lock; this
# wrapper's checks are only a fast path. The writer validates only that evidence
# is present and well-formed — it never trusts or verifies what it claims.
# There is NO purge API here: `--purge` / `--confirm` are rejected (exit 2).
#
# NOTE: this wrapper has no opt-in gate of its own. Whether a capture pass is
# REQUESTED is decided upstream — on Claude by the opt-in `type:"prompt"`
# Stop-hook snippet (assets/capture-stop-hook.md), and on both providers by
# implicit `remember` selection; the retired 0.3.0/0.3.1 KNOWLEDGE_AUTO_CAPTURE
# env gate no longer governs anything.
# Invoking this wrapper is an explicit act of capture (like memory-remember.sh),
# so it always runs when called.
#
# Output: accepted candidates print `captured: <capture_id>` to stdout, one per
# line; writer no-ops (identical pending candidate, or one already dismissed)
# print `skipped: <capture_id> (no-op ...)` and are NOT counted as captured; all warnings/rejections/summaries go to stderr. Exit codes: 0 ok (incl.
# zero candidates, skipped-because-full and per-candidate rejections incl. the
# writer's exit-7 policy refusals); 2 usage; 6 reviewer-role refusal
# (propagated from the writer, hard stop). Store-resolution/unsafe-store failures
# FAIL SAFE: a note to stderr, no write, exit 0. Caps FAIL CLOSED (skip/reject,
# never delete). Zero network egress.
# Supported platforms: macOS, Linux.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
source "$HERE/lib.sh"
WRITER="$HERE/memory-write.sh"
# shellcheck source=memory-write.sh
source "$WRITER"                       # for km_parse_capture (dispatch is guarded when sourced)
REMEMBER="$HERE/memory-remember.sh"

_kac_usage() {
  echo "ERROR: Usage: memory-auto-capture.sh [--store <path>] --batch-dir <dir>" >&2
  echo "       memory-auto-capture.sh [--store <path>] --staged <file> [--staged <file> ...]" >&2
}

# ---- arg parse -------------------------------------------------------------
store_arg="" batch_dir="" have_batch=0
staged_files=()
while [ $# -gt 0 ]; do
  case "$1" in
    --store)
      [ $# -ge 2 ] || { echo "ERROR: --store requires a value" >&2; exit 2; }
      store_arg="$2"; shift 2 ;;
    --batch-dir)
      [ $# -ge 2 ] || { echo "ERROR: --batch-dir requires a value" >&2; exit 2; }
      batch_dir="$2"; have_batch=1; shift 2 ;;
    --staged)
      [ $# -ge 2 ] || { echo "ERROR: --staged requires a value" >&2; exit 2; }
      staged_files+=("$2"); shift 2 ;;
    --purge | --purge=* | --confirm | --confirm=*)
      echo "ERROR: $1 is not supported: this wrapper has no purge API (purge is user-confirmed via memory-write.sh only)" >&2; exit 2 ;;
    *) echo "ERROR: unknown argument: $1" >&2; _kac_usage; exit 2 ;;
  esac
done

if [ "$have_batch" -eq 1 ] && [ "${#staged_files[@]}" -gt 0 ]; then
  echo "ERROR: --batch-dir and --staged are mutually exclusive" >&2; exit 2
fi
if [ "$have_batch" -eq 0 ] && [ "${#staged_files[@]}" -eq 0 ]; then
  _kac_usage; exit 2
fi

# Collect the candidate list (C-locale name order for determinism).
candidates=()
if [ "$have_batch" -eq 1 ]; then
  if [ ! -d "$batch_dir" ] || [ -L "$batch_dir" ]; then
    echo "ERROR: --batch-dir is not a directory: $batch_dir" >&2; exit 2
  fi
  while IFS= read -r f; do
    [ -n "$f" ] && candidates+=("$f")
  done < <(find "$batch_dir" -mindepth 1 -maxdepth 1 -type f -name '*.md' 2>/dev/null | LC_ALL=C sort)
else
  candidates=("${staged_files[@]}")
fi

# Zero candidates is a valid, silent success (A4).
if [ "${#candidates[@]}" -eq 0 ]; then
  exit 0
fi

# ---- tunables --------------------------------------------------------------
LIMIT="${KNOWLEDGE_AUTO_CAPTURE_LIMIT:-3}"
MAX_PENDING="${KNOWLEDGE_AUTO_CAPTURE_MAX_PENDING:-20}"
MAX_BYTES="${KNOWLEDGE_AUTO_CAPTURE_MAX_BYTES:-4096}"
SESSION_LIMIT="${KNOWLEDGE_AUTO_CAPTURE_SESSION_LIMIT:-5}"
# Bounded decimals (0..999999, base 10, leading zeros stripped; else default).
LIMIT="$(km_bounded_int "$LIMIT" 3)"
MAX_PENDING="$(km_bounded_int "$MAX_PENDING" 20)"
MAX_BYTES="$(km_bounded_int "$MAX_BYTES" 4096)"
SESSION_LIMIT="$(km_bounded_int "$SESSION_LIMIT" 5)"

# ---- resolve store (fail SAFE: no store -> no write, exit 0) ---------------
store="$(km_resolve_store "$store_arg" 2>/dev/null)" || {
  echo "auto-capture: no resolvable knowledge store; nothing captured" >&2; exit 0
}
if [ -z "$store" ] || [ ! -d "$store" ] || [ -L "$store" ]; then
  echo "auto-capture: store is missing or unsafe; nothing captured" >&2; exit 0
fi

# ---- MAX_PENDING gate (A7): fail CLOSED = skip whole pass, never delete ----
pending="$(bash "$REMEMBER" --store "$store" --list 2>/dev/null | grep -c . || true)"
case "$pending" in ''|*[!0-9]*) pending=0 ;; esac
if [ "$pending" -ge "$MAX_PENDING" ]; then
  echo "auto-capture: inbox already holds ${pending} pending candidate(s) (>= MAX_PENDING=${MAX_PENDING}); skipping capture — run /knowledge:consolidate to clear it. Nothing captured or deleted." >&2
  exit 0
fi

# Origin attribution for the per-session fast path (inherited env only).
km_capture_origin
session_pending="$(km_count_pending_session "$store" "$KM_ORIGIN_SESSION")"
case "$session_pending" in ''|*[!0-9]*) session_pending=0 ;; esac

# ---- helpers ---------------------------------------------------------------
# Normalize a string for cheap comparison: lowercase, strip surrounding quotes,
# trim, collapse internal whitespace. bash 3.2 safe (tr + parameter expansion).
_kac_norm() {
  local s
  s="$(printf '%s' "$1" | tr '[:upper:]' '[:lower:]' | tr -s '[:space:]' ' ')"
  s="${s#\"}"; s="${s%\"}"
  s="${s# }"; s="${s% }"
  printf '%s' "$s"
}

# Pull proposed.<key> out of the arrays km_parse_capture populates.
_kac_proposed() {
  local key="proposed.$1" i
  for ((i = 0; i < ${#KM_CAP_PROPOSED_NAMES[@]}; i++)); do
    if [ "${KM_CAP_PROPOSED_NAMES[$i]}" = "$key" ]; then
      printf '%s' "${KM_CAP_PROPOSED_VALUES[$i]}"; return 0
    fi
  done
  return 1
}

# Deterministic secret scanner (A11): named fixtures only, no broad-PII claim.
# PEM private-key blocks, GitHub PATs (ghp_), OpenAI-style keys (sk-), AWS
# access-key IDs (AKIA...). Returns 0 if a secret is present.
_kac_has_secret() {
  LC_ALL=C grep -Eq -e '-----BEGIN[A-Z ]*PRIVATE KEY-----' \
                    -e 'ghp_[A-Za-z0-9]{20,}' \
                    -e 'sk-[A-Za-z0-9]{16,}' \
                    -e 'AKIA[0-9A-Z]{16}' "$1" 2>/dev/null
}

# Map a failed delegated write to a FIXED, allowlisted category label. The
# writer's stderr is used ONLY to classify (matched against known diagnostic
# prefixes) and is never echoed: the output is one of the labels below, so no
# candidate text (name, description, body, evidence, secret-like tokens) can
# reach the wrapper's output through a writer message.
# Usage: _kac_classify <rc> <writer-last-stderr-line>
_kac_classify() {
  local rc="$1" line
  line="$(printf '%s' "${2:-}" | LC_ALL=C tr -d '[:cntrl:]')"
  case "$line" in
    "ERROR: capture hash computation failed"* | "ERROR: cannot compute a valid capture idempotency key"*)
      echo "hash computation failed"; return 0 ;;
    "ERROR: Git did not run or failed (exit "[0-9]*)
      # Only the digits of the exit code are taken from the message.
      line="${line#*"(exit "}"
      echo "Git did not run or failed (exit ${line%%[!0-9]*})"; return 0 ;;
  esac
  case "$rc" in
    5) echo "store locked"; return 0 ;;
    3) echo "store resolution failed"; return 0 ;;
    4)
      case "$line" in
        "store locked:"* | "ERROR: cannot acquire store lock"*) echo "store locked" ;;
        *) echo "store integrity error" ;;
      esac
      return 0 ;;
    2)
      case "$line" in
        "ERROR: blank lines are not permitted"* | "ERROR: duplicate "* | "ERROR: evidence "* \
        | "ERROR: invalid "* | "ERROR: malformed "* | "ERROR: nested mappings"* \
        | "ERROR: proposed: must"* | "ERROR: sensitivity must"* | "ERROR: source must"* \
        | "ERROR: staged file"* | "ERROR: stored candidate"* | "ERROR: tab characters"* \
        | "ERROR: unexpected "* | "ERROR: unknown "* | "ERROR: unsupported "* \
        | "ERROR: unterminated "*)
          echo "capture grammar rejected"; return 0 ;;
      esac ;;
  esac
  echo "unknown writer error (rc=$rc)"
}

# Build the set of already-known normalized names + descriptions, from the
# authoritative store files (top-level name:/description:) and the pending inbox
# candidates (proposed.name/description). One newline-delimited blob each.
known_names=""
known_descs=""
_kac_collect_known() {
  local f nm ds
  # authoritative store files (top-level frontmatter keys)
  for f in "$store"/*.md; do
    [ -f "$f" ] || continue
    nm="$(LC_ALL=C grep -m1 '^name:' "$f" 2>/dev/null | sed 's/^name:[[:space:]]*//')"
    ds="$(LC_ALL=C grep -m1 '^description:' "$f" 2>/dev/null | sed 's/^description:[[:space:]]*//')"
    [ -n "$nm" ] && known_names="${known_names}$(_kac_norm "$nm")"$'\n'
    [ -n "$ds" ] && known_descs="${known_descs}$(_kac_norm "$ds")"$'\n'
  done
  # pending inbox candidates (staged envelope -> proposed.*)
  local inbox="$store/.inbox"
  [ -d "$inbox" ] && [ ! -L "$inbox" ] || return 0
  for f in "$inbox"/*.md; do
    [ -f "$f" ] || continue
    if km_parse_capture "$f" stored >/dev/null 2>&1; then
      nm="$(_kac_proposed name || true)"
      ds="$(_kac_proposed description || true)"
      [ -n "$nm" ] && known_names="${known_names}$(_kac_norm "$nm")"$'\n'
      [ -n "$ds" ] && known_descs="${known_descs}$(_kac_norm "$ds")"$'\n'
    fi
  done
}
_kac_collect_known

# ---- process candidates ----------------------------------------------------
total="${#candidates[@]}"
accepted=0
skipped=0
rejected=0
i=0
for cand in "${candidates[@]}"; do
  i=$((i + 1))

  # LIMIT (A6): accept at most LIMIT; the rest are rejected with a visible count
  # (never silently truncated).
  if [ "$accepted" -ge "$LIMIT" ]; then
    rejected=$((rejected + 1))
    continue
  fi

  if [ ! -f "$cand" ] || [ -L "$cand" ]; then
    echo "auto-capture: skipping non-file candidate: $cand" >&2
    rejected=$((rejected + 1)); continue
  fi

  # MAX_BYTES (A8): fail closed.
  bytes="$(wc -c < "$cand" 2>/dev/null | tr -d ' ')"
  case "$bytes" in ''|*[!0-9]*) bytes=0 ;; esac
  if [ "$bytes" -gt "$MAX_BYTES" ]; then
    echo "auto-capture: rejecting oversized candidate ($bytes > MAX_BYTES=$MAX_BYTES bytes): $cand" >&2
    rejected=$((rejected + 1)); continue
  fi

  # Secret scan (A11).
  if _kac_has_secret "$cand"; then
    echo "auto-capture: rejecting candidate containing a secret pattern: $cand" >&2
    rejected=$((rejected + 1)); continue
  fi

  # Shape validation + cheap duplicate check (A10, A19). A malformed candidate
  # fails to parse here and is rejected with NO write (the wrapper's own
  # no-write proof); grammar is re-validated authoritatively by the writer.
  if ! km_parse_capture "$cand" staged >/dev/null 2>&1; then
    echo "auto-capture: rejecting malformed candidate (bad capture grammar): $cand" >&2
    rejected=$((rejected + 1)); continue
  fi
  # Only genuine auto-capture may use this wrapper: any other source (e.g. a
  # forged manual source that would dodge the writer's caps) is rejected with no
  # write. Manual captures go through memory-remember.sh.
  if [ "$KM_CAP_SOURCE" != "auto_capture" ]; then
    echo "auto-capture: rejecting candidate whose source is not auto_capture (manual capture uses memory-remember.sh): $cand" >&2
    rejected=$((rejected + 1)); continue
  fi
  # Evidence is required for auto-captured candidates (writer re-enforces).
  if [ -z "$KM_CAP_EVIDENCE" ]; then
    echo "auto-capture: rejecting candidate without an evidence: field: $cand" >&2
    rejected=$((rejected + 1)); continue
  fi
  # An identical candidate already pending or dismissed is a writer no-op: skip
  # the cap and heuristic-duplicate fast paths so it is reported as skipped.
  identical=0
  pre_id="$(km_capture_canonical_hash 2>/dev/null || true)"
  if [[ "$pre_id" =~ ^[0-9a-f]{64}$ ]] && { [ -e "$store/.inbox/$pre_id.md" ] || [ -e "$store/.inbox/.dismissed/$pre_id.md" ]; }; then
    identical=1
  fi
  # Per-session PENDING cap fast path (the writer is authoritative).
  if [ "$identical" -eq 0 ] && [ "$session_pending" -ge "$SESSION_LIMIT" ]; then
    echo "auto-capture: session already has ${session_pending} pending auto_capture candidate(s) (>= SESSION_LIMIT=${SESSION_LIMIT}); rejecting: $cand" >&2
    rejected=$((rejected + 1)); continue
  fi
  cand_name="$(_kac_proposed name || true)"
  cand_desc="$(_kac_proposed description || true)"
  n_name="$(_kac_norm "$cand_name")"
  n_desc="$(_kac_norm "$cand_desc")"
  if [ "$identical" -eq 0 ] && {
       { [ -n "$n_name" ] && printf '%s' "$known_names" | LC_ALL=C grep -qxF "$n_name"; } \
       || { [ -n "$n_desc" ] && printf '%s' "$known_descs" | LC_ALL=C grep -qxF "$n_desc"; }; }; then
    echo "auto-capture: skipping duplicate (name/description already pending or indexed): ${cand_name:-$cand}" >&2
    rejected=$((rejected + 1)); continue
  fi

  # Delegate the actual write to the sole writer path.
  # Writer stdout is captured as `out`; its stderr is captured (not discarded) so
  # a failure can be diagnosed. Single $() with an fd swap, no temp files: stdout
  # flows through fd 3, then a trailer carries the rc and the writer's LAST
  # stderr line (newlines stripped; parsed off the trailer's @@KAC_ERR= line).
  raw="$( { werr="$(bash "$REMEMBER" --store "$store" --staged "$cand" 2>&1 1>&3 3>&-)"; wrc=$?
            printf '\n@@KAC_RC=%s\n@@KAC_ERR=' "$wrc"
            printf '%s\n' "$werr" | LC_ALL=C grep -v '^[[:space:]]*$' | tail -n 1 | LC_ALL=C tr -d '\r\n'
          } 3>&1 )"
  werrline="${raw##*$'\n'@@KAC_ERR=}"
  raw="${raw%$'\n'@@KAC_ERR=*}"
  rc="${raw##*@@KAC_RC=}"
  out="${raw%@@KAC_RC=*}"
  case "$rc" in ''|*[!0-9]*) rc=1 ;; esac
  if [ "$rc" -eq 6 ]; then
    echo "auto-capture: reviewer-role refusal from the writer; aborting the pass (nothing further captured)." >&2
    exit 6
  fi
  if [ "$rc" -eq 7 ]; then
    echo "auto-capture: writer refused candidate by capture policy (evidence missing, MAX_PENDING or SESSION_LIMIT reached; rc=7): $cand" >&2
    rejected=$((rejected + 1)); continue
  fi
  if [ "$rc" -ne 0 ]; then
    echo "auto-capture: writer rejected candidate (rc=$rc): $cand" >&2
    echo "auto-capture:   reason: $(_kac_classify "$rc" "$werrline")" >&2
    werrline=""
    rejected=$((rejected + 1)); continue
  fi

  werrline=""
  cid="$(printf '%s\n' "$out" | grep -m1 '^capture_id: ' | sed 's/^capture_id: //')"
  noop="$(printf '%s\n' "$out" | grep -m1 '^status: no-op' | sed 's/^status: //')"
  if [ -n "$noop" ]; then
    # Existing-unchanged or dismissed candidate: nothing was queued.
    printf 'skipped: %s (%s)\n' "${cid:-unknown}" "$noop"
    skipped=$((skipped + 1))
    continue
  fi
  printf 'captured: %s\n' "${cid:-unknown}"
  accepted=$((accepted + 1))
  session_pending=$((session_pending + 1))
  # Track within-pass so a later duplicate in the same batch is also caught.
  [ -n "$n_name" ] && known_names="${known_names}${n_name}"$'\n'
  [ -n "$n_desc" ] && known_descs="${known_descs}${n_desc}"$'\n'
done

if [ "$total" -gt "$LIMIT" ]; then
  echo "auto-capture: received $total candidate(s); accepted up to LIMIT=$LIMIT, rejected $rejected (overflow not silently dropped)." >&2
fi
echo "auto-capture: ${accepted} candidate(s) queued to the inbox, ${skipped} no-op, ${rejected} rejected. Run /knowledge:consolidate to review and persist." >&2
exit 0
