#!/usr/bin/env bash
# test-context.sh — context lifecycle, store integrity and writer locking.
# Usage: bash test-context.sh [-v]
set -uo pipefail

# --- test isolation (do not remove) ---------------------------------------
# The workspace launcher exports KNOWLEDGE_MEMORY_HOME into every agent pane.
# Inherited here it outranks the store-discovery these suites exercise, which
# (a) made discovery/init cases assert against the real repo store instead of
# their temp fixtures, and (b) let a --store-less write in a discovery case
# stage a synthetic candidate into the REAL .inbox. Tests must never resolve
# or write to a live store, so drop it before anything else runs.
unset KNOWLEDGE_MEMORY_HOME
unset KNOWLEDGE_AUTO_RECALL KNOWLEDGE_AUTO_RECALL_LIMIT KNOWLEDGE_AUTO_RECALL_TERMS
unset KNOWLEDGE_AUTO_RECALL_BUDGET KNOWLEDGE_AUTO_RECALL_GRAPH KNOWLEDGE_CONSOLIDATE_NUDGE
unset KNOWLEDGE_AUTO_CAPTURE KNOWLEDGE_AUTO_CAPTURE_LIMIT
unset KNOWLEDGE_AUTO_CAPTURE_MAX_PENDING KNOWLEDGE_AUTO_CAPTURE_MAX_BYTES
# KNOWLEDGE_PANE_NAME is deliberately NOT unset: it is the writer's role-detection
# identity, and clearing it pushes role checks onto a tmux probe that fails closed
# for an unnamed pane. Suites that test role behaviour set it explicitly.
# ---------------------------------------------------------------------------

HERE="$(cd "$(dirname "$0")" && pwd)"
# Every remove-context invocation goes through this override so a rewritten
# regression can be shown failing against the original script.
REMOVE_SCRIPT="${KNOWLEDGE_TEST_REMOVE_CONTEXT_SCRIPT:-$HERE/remove-context.sh}"
PASS=0
FAIL=0
FAILURES=()
TMP="$(mktemp -d -t knowledge-context-test-XXXXXX)"
export SESSION_CONTEXT_HOME="$TMP/contexts"
mkdir -p "$SESSION_CONTEXT_HOME"

cleanup() {
  # The exact-root regression makes a parent directory read-only; restore write
  # permission even when a test failed mid-way so the temp tree is removable.
  chmod -R u+rwx "$TMP" 2>/dev/null || true
  rm -rf "$TMP" 2>/dev/null || true
}
trap cleanup EXIT

pass() { PASS=$((PASS + 1)); echo "  PASS  $1"; }
fail() { FAIL=$((FAIL + 1)); FAILURES+=("$1: $2"); echo "  FAIL  $1 — $2"; }

echo "=== context tests ==="

printf 'invalid timezone\n' > "$TMP/invalid-timezone.md"
if AGENT_PLUGINS_TIME_ZONE=Not/AZone SESSION_CONTEXT_HOME="$TMP/invalid-timezone-store" \
  bash "$HERE/save-context.sh" invalid "$TMP/invalid-timezone.md" > "$TMP/invalid-timezone.out" 2>&1; then
  fail "invalid_timezone_rejected" "save-context accepted Not/AZone"
elif grep -q "unknown IANA timezone" "$TMP/invalid-timezone.out"; then
  pass "invalid_timezone_rejected"
else
  fail "invalid_timezone_rejected" "unexpected output: $(cat "$TMP/invalid-timezone.out")"
fi

printf 'invalid context name\n' > "$TMP/invalid-context-name.md"
out=$(SESSION_CONTEXT_HOME="$TMP/name-store" bash "$HERE/save-context.sh" bad-name "$TMP/invalid-context-name.md" 2>&1); rc=$?
if [ "$rc" -ne 0 ] && echo "$out" | grep -q "canonical snake_case"; then
  pass "context_name_requires_snake_case"
else
  fail "context_name_requires_snake_case" "rc=$rc out=$out"
fi

STRICT_NAME_STORE="$TMP/strict-name-contexts"
mkdir -p "$STRICT_NAME_STORE/.history"
printf 'legacy hyphen\n' > "$STRICT_NAME_STORE/legacy-name.md"
out=$(SESSION_CONTEXT_HOME="$STRICT_NAME_STORE" bash "$HERE/list-contexts.sh" 2>&1)
rc=$?
if [ "$rc" -ne 0 ] && echo "$out" | grep -q "canonical snake_case"; then
  pass "context_store_rejects_legacy_snapshot_names"
else
  fail "context_store_rejects_legacy_snapshot_names" "rc=$rc out=$out"
fi
rm -f "$STRICT_NAME_STORE/legacy-name.md"
printf 'legacy history\n' > "$STRICT_NAME_STORE/.history/Legacy.20260710-000000Z.md"
out=$(SESSION_CONTEXT_HOME="$STRICT_NAME_STORE" bash "$HERE/list-contexts.sh" 2>&1)
rc=$?
if [ "$rc" -ne 0 ] && echo "$out" | grep -q "canonical snake_case"; then
  pass "context_store_rejects_legacy_history_names"
else
  fail "context_store_rejects_legacy_history_names" "rc=$rc out=$out"
fi

# New history filenames use the configured timezone on the Claude provider too.
TZ_STORE="$TMP/timezone-contexts"
printf 'first\n' > "$TMP/timezone-input.md"
SESSION_CONTEXT_HOME="$TZ_STORE" bash "$HERE/save-context.sh" timezone "$TMP/timezone-input.md" >/dev/null
printf 'second\n' > "$TMP/timezone-input.md"
SESSION_CONTEXT_HOME="$TZ_STORE" bash "$HERE/save-context.sh" timezone "$TMP/timezone-input.md" >/dev/null
timezone_history=$(find "$TZ_STORE/.history" -type f -name 'timezone.*.md' -print -quit)
expected_offset=$(TZ="${AGENT_PLUGINS_TIME_ZONE:-Asia/Kolkata}" date +%z)
if [ -n "$timezone_history" ] && [[ "$(basename "$timezone_history")" == *"${expected_offset}.md" ]]; then
  pass "history_uses_configured_timezone"
else
  fail "history_uses_configured_timezone" "file=$timezone_history expected_offset=$expected_offset"
fi

# Numeric-offset ordering must use real instants, not local wall-clock text.
MIXED_STORE="$TMP/mixed-order-contexts"
mkdir -p "$MIXED_STORE/.history"
printf 'current\n' > "$MIXED_STORE/mixed.md"
printf 'older\n' > "$MIXED_STORE/.history/mixed.20260720-140000Z.md"
printf 'newer\n' > "$MIXED_STORE/.history/mixed.20260720-100100-0400.md"
mixed_versions=$(SESSION_CONTEXT_HOME="$MIXED_STORE" bash "$HERE/diff-context.sh" mixed --versions)
mixed_first=$(printf '%s\n' "$mixed_versions" | sed -n '2p' | tr -d ' ')
if [ "$mixed_first" = "20260720-100100-0400" ]; then
  pass "history_orders_by_instant"
else
  fail "history_orders_by_instant" "first=$mixed_first output=$mixed_versions"
fi

# --- Test 8: store hardening migrates legacy modes (0400 included) to 0600 ---
harden_out=$(
  source "$HERE/lib.sh"
  B=$(mktemp -d); S="$B/store"; mkdir -p "$S/.history"
  umask 022
  printf x > "$S/a.md"; chmod 644 "$S/a.md"
  printf x > "$S/.history/a.20200101-000000Z.md"; chmod 640 "$S/.history/a.20200101-000000Z.md"
  printf x > "$S/auto.md"; chmod 400 "$S/auto.md"
  chmod 755 "$S" "$S/.history"
  m() { stat -c '%a' "$1" 2>/dev/null || stat -f '%Lp' "$1" 2>/dev/null; }
  if harden_existing_contexts_dir "$S"; then
    echo "RC0 STORE=$(m "$S") HIST=$(m "$S/.history") FILE=$(m "$S/a.md") HFILE=$(m "$S/.history/a.20200101-000000Z.md") AUTO=$(m "$S/auto.md")"
  fi
  rm -rf "$B"
)
if echo "$harden_out" | grep -q "RC0" && echo "$harden_out" | grep -q "STORE=700" \
   && echo "$harden_out" | grep -q "HIST=700" && echo "$harden_out" | grep -q "FILE=600" \
   && echo "$harden_out" | grep -q "HFILE=600" && echo "$harden_out" | grep -q "AUTO=600"; then
  pass "harden_migrates_legacy_modes"
else
  fail "harden_migrates_legacy_modes" "out=$harden_out"
fi

# --- Test 9: store hardening rejects root + nested symlinks (fail closed) ---
reject_out=$(
  source "$HERE/lib.sh"
  B=$(mktemp -d); mkdir -p "$B/real"; ln -s "$B/real" "$B/link"
  harden_existing_contexts_dir "$B/link" >/dev/null 2>&1 && echo ROOT_ACCEPT || echo ROOT_REJECT
  mkdir -p "$B/store"; ln -s /etc/hosts "$B/store/evil.md"
  harden_existing_contexts_dir "$B/store" >/dev/null 2>&1 && echo NESTED_ACCEPT || echo NESTED_REJECT
  rm -rf "$B"
)
if echo "$reject_out" | grep -q "ROOT_REJECT" && echo "$reject_out" | grep -q "NESTED_REJECT"; then
  pass "harden_rejects_symlinks"
else
  fail "harden_rejects_symlinks" "out=$reject_out"
fi

# --- Test 10: context removal is confirmation-gated ---
RMHOME="$TMP/rmstore"; mkdir -p "$RMHOME/.history"
printf '# snap\n' > "$RMHOME/rmproj.md"
printf '# v1\n' > "$RMHOME/.history/rmproj.20200101-000000Z.md"
printf '# v2\n' > "$RMHOME/.history/rmproj.20200102-000000Z.md"
printf '# other\n' > "$RMHOME/other.md"
printf '# ov1\n' > "$RMHOME/.history/other.20200101-000000Z.md"
out=$(SESSION_CONTEXT_HOME="$RMHOME" bash "$REMOVE_SCRIPT" rmproj 2>&1); rc=$?
if [ "$rc" -eq 2 ] && echo "$out" | grep -q "REFUSED" && [ -f "$RMHOME/rmproj.md" ]; then
  pass "remove_refuses_without_confirmed"
else
  fail "remove_refuses_without_confirmed" "rc=$rc out=$out"
fi

# --- Test 11: confirmed removal deletes snapshot + its history, preserves others ---
out=$(SESSION_CONTEXT_HOME="$RMHOME" bash "$REMOVE_SCRIPT" rmproj --confirmed 2>&1); rc=$?
hist_left=$(ls "$RMHOME/.history/rmproj."*.md 2>/dev/null | wc -l | tr -d ' ')
if [ "$rc" -eq 0 ] && [ ! -f "$RMHOME/rmproj.md" ] && [ "$hist_left" = "0" ] \
   && [ -f "$RMHOME/other.md" ] && [ -f "$RMHOME/.history/other.20200101-000000Z.md" ] \
   && echo "$out" | grep -q "3 file(s) deleted"; then
  pass "remove_confirmed_deletes_snapshot_and_history"
else
  fail "remove_confirmed_deletes_snapshot_and_history" "rc=$rc hist_left=$hist_left out=$out"
fi

# --- Test 12: store-shape validation rejects an unexpected project tree, NO chmod ---
shape_out=$(
  source "$HERE/lib.sh"
  B=$(mktemp -d); S="$B/store"; mkdir -p "$S/src"
  printf 'code' > "$S/src/main.c"
  printf '# snap' > "$S/proj.md"
  chmod 755 "$S" "$S/src"
  before=$(stat -c '%a' "$S" 2>/dev/null || stat -f '%Lp' "$S" 2>/dev/null)
  harden_existing_contexts_dir "$S" >/dev/null 2>&1 && echo ACCEPT || echo REJECT
  after=$(stat -c '%a' "$S" 2>/dev/null || stat -f '%Lp' "$S" 2>/dev/null)
  echo "UNCHANGED=$([ "$before" = "$after" ] && echo yes || echo no)"
  rm -rf "$B"
)
if echo "$shape_out" | grep -q REJECT && echo "$shape_out" | grep -q "UNCHANGED=yes"; then
  pass "store_shape_reject_no_chmod"
else
  fail "store_shape_reject_no_chmod" "out=$shape_out"
fi

# --- Test 13: confirmed removal cleans ORPHANED history when snapshot is gone ---
ORPH="$TMP/orphstore"; mkdir -p "$ORPH/.history"
printf '# v1' > "$ORPH/.history/gone.20200101-000000Z.md"
printf '# v2' > "$ORPH/.history/gone.20200102-000000Z.md"
out=$(SESSION_CONTEXT_HOME="$ORPH" bash "$REMOVE_SCRIPT" gone --confirmed 2>&1); rc=$?
left=$(ls "$ORPH/.history/gone."*.md 2>/dev/null | wc -l | tr -d ' ')
if [ "$rc" -eq 0 ] && [ "$left" = "0" ] && echo "$out" | grep -q "orphaned history"; then
  pass "remove_orphan_history"
else
  fail "remove_orphan_history" "rc=$rc left=$left out=$out"
fi

# --- Test 14: removal errors only when NEITHER snapshot nor history exists ---
out=$(SESSION_CONTEXT_HOME="$ORPH" bash "$REMOVE_SCRIPT" totally_absent --confirmed 2>&1); rc=$?
if [ "$rc" -ne 0 ] && echo "$out" | grep -q "No current or archived context snapshot"; then
  pass "remove_errors_when_nothing_exists"
else
  fail "remove_errors_when_nothing_exists" "rc=$rc out=$out"
fi

# --- Test 14b: remove rejects an unexpected extra operand (capability boundary) ---
out=$(SESSION_CONTEXT_HOME="$ORPH" bash "$REMOVE_SCRIPT" rmproj extra --confirmed 2>&1); rc=$?
if [ "$rc" -ne 0 ] && echo "$out" | grep -q "unexpected argument"; then
  pass "remove_rejects_extra_operand"
else
  fail "remove_rejects_extra_operand" "rc=$rc out=$out"
fi

# --- Tests 14c-14i: remove-context --dry-run (leaves snapshot/history files and permissions unchanged; store bootstrap and lock bookkeeping may still occur) ---
mode_of() { stat -c '%a' "$1" 2>/dev/null || stat -f '%Lp' "$1" 2>/dev/null; }

# 14c (a): dry-run lists exactly the snapshot + its history, deletes nothing;
# a confirmed run on the same store then removes them and reports the same count.
# Expected paths are physical (pwd -P): bootstrap prints resolved paths, and a
# macOS TMPDIR under /var resolves to /private/var.
DRY="$TMP/drystore"; mkdir -p "$DRY/.history"
printf '# snap\n' > "$DRY/rmproj.md"
printf '# v1\n' > "$DRY/.history/rmproj.20200101-000000Z.md"
printf '# v2\n' > "$DRY/.history/rmproj.20200102-000000Z.md"
printf '# other\n' > "$DRY/other.md"
printf '# ov1\n' > "$DRY/.history/other.20200101-000000Z.md"
DRYP="$(cd "$DRY" && pwd -P)"
pre_ok=1
for f in "$DRY/rmproj.md" "$DRY/.history/rmproj.20200101-000000Z.md" "$DRY/.history/rmproj.20200102-000000Z.md"; do
  [ -f "$f" ] || pre_ok=0   # control: the files exist before the run
done
out=$(SESSION_CONTEXT_HOME="$DRY" bash "$REMOVE_SCRIPT" rmproj --dry-run 2>&1); rc=$?
expected=$(printf '%s\n' "$DRYP/rmproj.md" "$DRYP/.history/rmproj.20200101-000000Z.md" "$DRYP/.history/rmproj.20200102-000000Z.md" "Would delete 3 file(s).")
still_ok=1
for f in "$DRY/rmproj.md" "$DRY/.history/rmproj.20200101-000000Z.md" "$DRY/.history/rmproj.20200102-000000Z.md" "$DRY/other.md" "$DRY/.history/other.20200101-000000Z.md"; do
  [ -f "$f" ] || still_ok=0
done
if [ "$pre_ok" -eq 1 ] && [ "$rc" -eq 0 ] && [ "$out" = "$expected" ] && [ "$still_ok" -eq 1 ]; then
  pass "remove_dry_run_lists_and_keeps_files"
else
  fail "remove_dry_run_lists_and_keeps_files" "pre_ok=$pre_ok rc=$rc still_ok=$still_ok out=$out"
fi
out=$(SESSION_CONTEXT_HOME="$DRY" bash "$REMOVE_SCRIPT" rmproj --confirmed 2>&1); rc=$?
if [ "$rc" -eq 0 ] && echo "$out" | grep -q "3 file(s) deleted" && [ ! -e "$DRY/rmproj.md" ] \
   && [ ! -e "$DRY/.history/rmproj.20200101-000000Z.md" ] && [ ! -e "$DRY/.history/rmproj.20200102-000000Z.md" ] \
   && [ -f "$DRY/other.md" ] && [ -f "$DRY/.history/other.20200101-000000Z.md" ]; then
  pass "remove_dry_run_count_matches_confirmed"
else
  fail "remove_dry_run_count_matches_confirmed" "rc=$rc out=$out"
fi

# 14d (b): orphan-only history previews with the orphan notice; files remain.
DORPH="$TMP/dryorph"; mkdir -p "$DORPH/.history"
printf '# v1' > "$DORPH/.history/gone.20200101-000000Z.md"
printf '# v2' > "$DORPH/.history/gone.20200102-000000Z.md"
DORPHP="$(cd "$DORPH" && pwd -P)"
out=$(SESSION_CONTEXT_HOME="$DORPH" bash "$REMOVE_SCRIPT" gone --dry-run 2>&1); rc=$?
if [ "$rc" -eq 0 ] && echo "$out" | grep -qF "Orphaned history for 'gone' (no current snapshot)." \
   && echo "$out" | grep -qxF "$DORPHP/.history/gone.20200101-000000Z.md" \
   && echo "$out" | grep -qxF "$DORPHP/.history/gone.20200102-000000Z.md" \
   && echo "$out" | grep -qF "Would delete 2 file(s)." \
   && [ "$(printf '%s\n' "$out" | tail -n 1)" = "Would delete 2 file(s)." ] \
   && [ "$(printf '%s\n' "$out" | sed -n '3p')" = "Orphaned history for 'gone' (no current snapshot)." ] \
   && [ -f "$DORPH/.history/gone.20200101-000000Z.md" ] && [ -f "$DORPH/.history/gone.20200102-000000Z.md" ]; then
  pass "remove_dry_run_orphan_history"
else
  fail "remove_dry_run_orphan_history" "rc=$rc out=$out"
fi
# Control: a name WITH a current snapshot does not print the orphan notice.
DRY2="$TMP/drystore2"; mkdir -p "$DRY2"; printf '# s\n' > "$DRY2/present.md"
out=$(SESSION_CONTEXT_HOME="$DRY2" bash "$REMOVE_SCRIPT" present --dry-run 2>&1); rc=$?
if [ "$rc" -eq 0 ] && ! echo "$out" | grep -q "Orphaned history" && echo "$out" | grep -qF "Would delete 1 file(s)."; then
  pass "remove_dry_run_orphan_notice_control"
else
  fail "remove_dry_run_orphan_notice_control" "rc=$rc out=$out"
fi

# 14e (c, g): an absent name exits 1 listing the existing names, and the dry-run
# performs NO chmod (0644 snapshot, 0755 store/history dirs and 0644 history stay).
DABS="$TMP/dryabsent"; mkdir -p "$DABS/.history"
printf '# keep\n' > "$DABS/keepme.md"; chmod 644 "$DABS/keepme.md"
printf '# h\n' > "$DABS/.history/keepme.20200101-000000Z.md"; chmod 644 "$DABS/.history/keepme.20200101-000000Z.md"
chmod 755 "$DABS" "$DABS/.history"
before="$(mode_of "$DABS") $(mode_of "$DABS/.history") $(mode_of "$DABS/keepme.md") $(mode_of "$DABS/.history/keepme.20200101-000000Z.md")"
out=$(SESSION_CONTEXT_HOME="$DABS" bash "$REMOVE_SCRIPT" nosuchname --dry-run 2>&1); rc=$?
after="$(mode_of "$DABS") $(mode_of "$DABS/.history") $(mode_of "$DABS/keepme.md") $(mode_of "$DABS/.history/keepme.20200101-000000Z.md")"
if [ "$rc" -eq 1 ] && echo "$out" | grep -q "No current or archived context snapshot found for 'nosuchname'" \
   && echo "$out" | grep -q "Available snapshots:" && echo "$out" | grep -qx "keepme" \
   && [ "$before" = "755 755 644 644" ] && [ "$before" = "$after" ]; then
  pass "remove_dry_run_absent_name_lists_available_no_chmod"
else
  fail "remove_dry_run_absent_name_lists_available_no_chmod" "rc=$rc before=$before after=$after out=$out"
fi
# Control: an existing name does not exit 1 (the rc assertion above can fail),
# and its dry-run leaves the 0644 snapshot and 0755 dirs untouched too.
out=$(SESSION_CONTEXT_HOME="$DABS" bash "$REMOVE_SCRIPT" keepme --dry-run 2>&1); rc=$?
after="$(mode_of "$DABS") $(mode_of "$DABS/.history") $(mode_of "$DABS/keepme.md") $(mode_of "$DABS/.history/keepme.20200101-000000Z.md")"
if [ "$rc" -eq 0 ] && echo "$out" | grep -qF "Would delete 2 file(s)." && [ "$after" = "$before" ]; then
  pass "remove_dry_run_present_snapshot_no_chmod"
else
  fail "remove_dry_run_present_snapshot_no_chmod" "rc=$rc before=$before after=$after out=$out"
fi
# Control for the no-chmod assertions: the non-dry-run (hardening) path DOES
# normalize modes on the same store, so "unchanged" above is a meaningful result.
out=$(SESSION_CONTEXT_HOME="$DABS" bash "$REMOVE_SCRIPT" nosuchname --confirmed 2>&1); rc=$?
hardened="$(mode_of "$DABS") $(mode_of "$DABS/.history") $(mode_of "$DABS/keepme.md")"
if [ "$rc" -eq 1 ] && [ "$hardened" = "700 700 600" ]; then
  pass "remove_confirmed_path_hardens_modes_control"
else
  fail "remove_confirmed_path_hardens_modes_control" "rc=$rc hardened=$hardened out=$out"
fi

# 14f (d): --dry-run and --confirmed together are rejected (usage error, exit 1,
# on stdout), in either order, and nothing is deleted.
MX="$TMP/mxstore"; mkdir -p "$MX"; printf '# s\n' > "$MX/mxproj.md"
for order in "--dry-run --confirmed" "--confirmed --dry-run"; do
  # shellcheck disable=SC2086
  out=$(SESSION_CONTEXT_HOME="$MX" bash "$REMOVE_SCRIPT" mxproj $order 2>/dev/null); rc=$?
  if [ "$rc" -eq 1 ] && echo "$out" | grep -qF "ERROR: Usage: remove-context.sh <project-name> (--dry-run | --confirmed)" \
     && echo "$out" | grep -qF "List available snapshots with the context-list command." \
     && [ -f "$MX/mxproj.md" ]; then
    pass "remove_dry_run_confirmed_exclusive ($order)"
  else
    fail "remove_dry_run_confirmed_exclusive ($order)" "rc=$rc out=$out"
  fi
done
# Control: either flag alone is accepted for the same store.
out=$(SESSION_CONTEXT_HOME="$MX" bash "$REMOVE_SCRIPT" mxproj --dry-run 2>&1); rc=$?
if [ "$rc" -eq 0 ] && ! echo "$out" | grep -q "ERROR: Usage" && echo "$out" | grep -qF "Would delete 1 file(s)."; then
  pass "remove_dry_run_alone_accepted_control"
else
  fail "remove_dry_run_alone_accepted_control" "rc=$rc out=$out"
fi

# 14g (e): exact name boundary — rmproj never matches rmproj_two.
BND="$TMP/bndstore"; mkdir -p "$BND/.history"
printf '# a\n' > "$BND/rmproj.md"
printf '# a1\n' > "$BND/.history/rmproj.20200101-000000Z.md"
printf '# b\n' > "$BND/rmproj_two.md"
printf '# b1\n' > "$BND/.history/rmproj_two.20200101-000000Z.md"
out=$(SESSION_CONTEXT_HOME="$BND" bash "$REMOVE_SCRIPT" rmproj --dry-run 2>&1); rc=$?
if [ "$rc" -eq 0 ] && ! echo "$out" | grep -q "rmproj_two" && echo "$out" | grep -qF "Would delete 2 file(s)."; then
  pass "remove_dry_run_exact_name_boundary"
else
  fail "remove_dry_run_exact_name_boundary" "rc=$rc out=$out"
fi
# Control: the sibling name is itself previewable (its own files are matched).
out=$(SESSION_CONTEXT_HOME="$BND" bash "$REMOVE_SCRIPT" rmproj_two --dry-run 2>&1); rc=$?
if [ "$rc" -eq 0 ] && echo "$out" | grep -q "rmproj_two.md" && echo "$out" | grep -qF "Would delete 2 file(s)."; then
  pass "remove_dry_run_boundary_sibling_control"
else
  fail "remove_dry_run_boundary_sibling_control" "rc=$rc out=$out"
fi
out=$(SESSION_CONTEXT_HOME="$BND" bash "$REMOVE_SCRIPT" rmproj --confirmed 2>&1); rc=$?
if [ "$rc" -eq 0 ] && echo "$out" | grep -q "2 file(s) deleted" && [ ! -e "$BND/rmproj.md" ] \
   && [ -f "$BND/rmproj_two.md" ] && [ -f "$BND/.history/rmproj_two.20200101-000000Z.md" ]; then
  pass "remove_confirmed_leaves_sibling_name"
else
  fail "remove_confirmed_leaves_sibling_name" "rc=$rc out=$out"
fi

# 14h (f): invalid names are rejected and never create a store directory.
for bad in "Bad.Name" "../x"; do
  NOSTORE="$TMP/nostore-${#bad}"
  out=$(SESSION_CONTEXT_HOME="$NOSTORE" bash "$REMOVE_SCRIPT" "$bad" --dry-run 2>&1); rc=$?
  # The validator's own error must be what rejected it (not a parser error).
  if [ "$rc" -ne 0 ] && [ ! -e "$NOSTORE" ] && echo "$out" | grep -q "canonical snake_case"; then
    pass "remove_dry_run_invalid_name_no_store ($bad)"
  else
    fail "remove_dry_run_invalid_name_no_store ($bad)" "rc=$rc exists=$([ -e "$NOSTORE" ] && echo yes || echo no) out=$out"
  fi
done
# Control: a VALID absent name against a not-yet-existing store does bootstrap it
# (documented, accepted), proving the no-directory assertion above can fail.
NOSTORE="$TMP/nostore-valid"
out=$(SESSION_CONTEXT_HOME="$NOSTORE" bash "$REMOVE_SCRIPT" valid_name --dry-run 2>&1); rc=$?
if [ "$rc" -eq 1 ] && [ -d "$NOSTORE" ] && echo "$out" | grep -q "(none)"; then
  pass "remove_dry_run_valid_name_bootstraps_store_control"
else
  fail "remove_dry_run_valid_name_bootstraps_store_control" "rc=$rc out=$out"
fi

# 14h2: an unknown option is rejected (exit 1) and nothing is deleted. The
# control below shows the same fixture is valid without the bogus option.
UNK="$TMP/unkstore"; mkdir -p "$UNK/.history"
printf '# s\n' > "$UNK/rmproj.md"
printf '# h\n' > "$UNK/.history/rmproj.20200101-000000Z.md"
for mode_flag in "--dry-run" "--confirmed"; do
  out=$(SESSION_CONTEXT_HOME="$UNK" bash "$REMOVE_SCRIPT" rmproj --bogus "$mode_flag" 2>&1); rc=$?
  if [ "$rc" -eq 1 ] && echo "$out" | grep -qF "ERROR: unknown option '--bogus'." \
     && [ -f "$UNK/rmproj.md" ] && [ -f "$UNK/.history/rmproj.20200101-000000Z.md" ]; then
    pass "remove_rejects_unknown_option ($mode_flag)"
  else
    fail "remove_rejects_unknown_option ($mode_flag)" "rc=$rc out=$out"
  fi
done
# Control: without the bogus option the same fixture previews fine (exit 0).
out=$(SESSION_CONTEXT_HOME="$UNK" bash "$REMOVE_SCRIPT" rmproj --dry-run 2>&1); rc=$?
if [ "$rc" -eq 0 ] && echo "$out" | grep -qF "Would delete 2 file(s)." && ! echo "$out" | grep -q "unknown option"; then
  pass "remove_unknown_option_fixture_control"
else
  fail "remove_unknown_option_fixture_control" "rc=$rc out=$out"
fi

# 14i: both flags are rejected BEFORE any store access (no store created).
NOSTORE="$TMP/nostore-mx"
out=$(SESSION_CONTEXT_HOME="$NOSTORE" bash "$REMOVE_SCRIPT" valid_name --dry-run --confirmed 2>&1); rc=$?
if [ "$rc" -eq 1 ] && [ ! -e "$NOSTORE" ]; then
  pass "remove_exclusive_flags_rejected_before_store_access"
else
  fail "remove_exclusive_flags_rejected_before_store_access" "rc=$rc out=$out"
fi

# --- Test 15: concurrent first-use saves serialize — one safe store, all land ---
# Regression for the store-init race Tier B closed on the Claude side: parallel
# first-time saves each ran the whole-store harden sweep UNLOCKED and one
# spuriously failed. The writer lock now serializes harden + atomic write.
RACE_STORE="$TMP/race-contexts"
race_pids=()
for race_index in 1 2 3 4 5 6; do
  printf 'race %s\n' "$race_index" > "$TMP/race-$race_index.md"
  SESSION_CONTEXT_HOME="$RACE_STORE" \
    bash "$HERE/save-context.sh" "race$race_index" "$TMP/race-$race_index.md" \
      > "$TMP/race-$race_index.out" 2>&1 &
  race_pids+=("$!")
done
race_failed=0
for race_pid in "${race_pids[@]}"; do wait "$race_pid" || race_failed=1; done
race_present=0
for race_index in 1 2 3 4 5 6; do
  [ -f "$RACE_STORE/race$race_index.md" ] && race_present=$((race_present + 1))
done
race_mode=$(stat -c '%a' "$RACE_STORE" 2>/dev/null || stat -f '%Lp' "$RACE_STORE" 2>/dev/null)
race_temp=$(find "$RACE_STORE" -name '.knowledge-context.tmp.*' -print -quit 2>/dev/null)
if [ "$race_failed" -eq 0 ] && [ "$race_present" -eq 6 ] && [ "$race_mode" = "700" ] && [ -z "$race_temp" ]; then
  pass "concurrent_store_saves"
else
  fail "concurrent_store_saves" "failed=$race_failed present=$race_present/6 mode=$race_mode temp=$race_temp"
fi

# --- Test 16: the writer lock serializes saves (event-gated, no wall-clock race) ---
# A save must hold the exclusive writer lock before it hardens/writes, so while
# another holder holds it the save BLOCKS rather than racing the holder's tree,
# then completes once released. The holder waits for a RELEASE marker instead of
# sleeping — it CANNOT release on its own, so a descheduled test process cannot
# race the observation window. Markers live OUTSIDE the store so tree validation
# ignores them.
LSTORE="$TMP/lock-serial"; mkdir -p "$LSTORE"
LS_ACQ="$TMP/ls-acquired"; LS_REL="$TMP/ls-release"; rm -f "$LS_ACQ" "$LS_REL"
(
  source "$HERE/lib.sh"
  acquire_context_store_lock "$LSTORE" >/dev/null 2>&1 || exit 1
  : > "$LS_ACQ"
  hw=0; while [ ! -e "$LS_REL" ] && [ "$hw" -lt 4000 ]; do sleep 0.05; hw=$((hw + 50)); done
  release_context_store_lock >/dev/null 2>&1
) &
lock_holder_pid=$!
lw=0; while [ ! -e "$LS_ACQ" ] && [ "$lw" -lt 3000 ]; do sleep 0.05; lw=$((lw + 50)); done
if [ ! -e "$LS_ACQ" ]; then
  fail "writer_lock_serializes_saves" "holder never acquired the writer lock"
else
  printf 'lock probe\n' > "$TMP/lock-probe.md"
  SESSION_CONTEXT_HOME="$LSTORE" bash "$HERE/save-context.sh" lockprobe "$TMP/lock-probe.md" \
    > "$TMP/lock-probe.out" 2>&1 &
  lock_save_pid=$!
  sleep 0.4   # let the save reach acquire; the holder cannot release until we signal
  if kill -0 "$lock_save_pid" 2>/dev/null && [ ! -f "$LSTORE/lockprobe.md" ]; then
    lock_blocked=1
  else
    lock_blocked=0
  fi
  : > "$LS_REL"   # signal the holder to release
  wait "$lock_holder_pid"; lock_holder_rc=$?
  wait "$lock_save_pid"; lock_save_rc=$?
  if [ "$lock_blocked" -eq 1 ] && [ "$lock_holder_rc" -eq 0 ] && [ "$lock_save_rc" -eq 0 ] \
     && [ -f "$LSTORE/lockprobe.md" ]; then
    pass "writer_lock_serializes_saves"
  else
    fail "writer_lock_serializes_saves" "blocked=$lock_blocked holder_rc=$lock_holder_rc save_rc=$lock_save_rc out=$(cat "$TMP/lock-probe.out" 2>/dev/null)"
  fi
fi

# --- Test 17: owner release carries an in-flight takeover marker away ---
# A waiter's .reclaim marker can sit in the held lock while the owner releases
# (a file now, a directory from 0.5.9). The release renames the whole lock
# directory, marker included, so the lock path never shows a directory with no
# holder and no lock or quarantine is left behind.
RELEASE_CLAIM_STORE="$TMP/release-claim-contexts"
mkdir -m 700 "$RELEASE_CLAIM_STORE"
if bash -c '
  source "$1"
  root="$2"
  for marker in file dir; do
    acquire_context_store_lock "$root" || exit 1
    if [ "$marker" = file ]; then
      : > "$root/.knowledge-context.lock/.reclaim"
    else
      mkdir -m 700 "$root/.knowledge-context.lock/.reclaim"
    fi
    release_context_store_lock || exit 2
    [ ! -e "$root/.knowledge-context.lock" ] || exit 3
    [ -z "$(find "$root" -mindepth 1 -maxdepth 1 -name ".knowledge-context-stale.*" -print -quit)" ] || exit 4
  done
' _ "$HERE/lib.sh" "$RELEASE_CLAIM_STORE"; then
  pass "release_carries_inflight_reclaim_marker_away"
else
  fail "release_carries_inflight_reclaim_marker_away" "release with an in-flight reclaim marker failed or left residue"
fi

# --- Test 18: dead-lock recovery and generation turnover are both safe ---
STALE_STORE="$TMP/stale-contexts"
mkdir -m 700 "$STALE_STORE"
if bash -c '
  source "$1"
  root="$2"
  mkdir -m 700 "$root/.knowledge-context.lock"
  dead_pid=999999
  while kill -0 "$dead_pid" 2>/dev/null; do dead_pid=$((dead_pid + 1)); done
  printf "%s\n" "$dead_pid" > "$root/.knowledge-context.lock/pid"
  chmod 600 "$root/.knowledge-context.lock/pid"
  acquire_context_store_lock "$root" || exit 1
  [ "$(sed -n "1p" "$root/.knowledge-context.lock/pid")" = "$$" ] || exit 1
  release_context_store_lock || exit 1
  [ ! -e "$root/.knowledge-context.lock" ] || exit 1
  [ -z "$(find "$root" -mindepth 1 -maxdepth 1 -name ".knowledge-context-stale.*" -print -quit 2>/dev/null)" ] || exit 1
' _ "$HERE/lib.sh" "$STALE_STORE"; then
  pass "dead_writer_lock_reclaimed"
else
  fail "dead_writer_lock_reclaimed" "dead generation was not reclaimed safely"
fi

# A waiter may read a dead holder's pid, get descheduled while the lock turns
# over, then resume against a new live holder. Its in-place takeover must fail
# and leave the new holder's lock alone.
ABA_STORE="$TMP/aba-contexts"
mkdir -m 700 "$ABA_STORE"
if bash -c '
  source "$1"
  root="$2"
  dead_pid=999999
  while kill -0 "$dead_pid" 2>/dev/null; do dead_pid=$((dead_pid + 1)); done
  acquire_context_store_lock "$root" || exit 1
  if _context_reclaim_lock "$root/.knowledge-context.lock" "$dead_pid"; then exit 2; fi
  [ "$(sed -n "1p" "$root/.knowledge-context.lock/pid")" = "$$" ] || exit 3
  [ ! -e "$root/.knowledge-context.lock/.reclaim" ] || exit 4
  release_context_store_lock || exit 5
  [ ! -e "$root/.knowledge-context.lock" ] || exit 6
  [ -z "$(find "$root" -mindepth 1 -maxdepth 1 -name ".knowledge-context-stale.*" -print -quit 2>/dev/null)" ] || exit 7
' _ "$HERE/lib.sh" "$ABA_STORE"; then
  pass "stale_takeover_never_touches_a_newer_holder"
else
  fail "stale_takeover_never_touches_a_newer_holder" "a takeover for a dead pid changed a live holder's lock"
fi

# --- Test 19: the transient reclaim claim stays owner-only and empty ---
BAD_RECLAIM_STORE="$TMP/bad-reclaim-contexts"
mkdir -m 700 "$BAD_RECLAIM_STORE"
mkdir -m 700 "$BAD_RECLAIM_STORE/.knowledge-context.lock"
printf '%s\n' "$$" > "$BAD_RECLAIM_STORE/.knowledge-context.lock/pid"
chmod 600 "$BAD_RECLAIM_STORE/.knowledge-context.lock/pid"
mkdir -m 755 "$BAD_RECLAIM_STORE/.knowledge-context.lock/.reclaim"
bad_reclaim_out=$(SESSION_CONTEXT_HOME="$BAD_RECLAIM_STORE" bash "$HERE/list-contexts.sh" 2>&1); bad_reclaim_rc=$?
if [ "$bad_reclaim_rc" -ne 0 ] && echo "$bad_reclaim_out" | grep -q "reclaim claim must be mode 700"; then
  pass "loose_reclaim_claim_rejected"
else
  fail "loose_reclaim_claim_rejected" "rc=$bad_reclaim_rc out=$bad_reclaim_out"
fi

# --- Test 20: agent-facing docs carry the inherited-env contract, no executable export ---
doc_stale=""
# Scoped to the absorbed context-* surface only: plugins/knowledge/ is a
# multi-module plugin now, and its other commands/skills (docs-*, and later
# doctor/lint/consolidate/...) have nothing to do with SESSION_CONTEXT_HOME.
for doc in "$HERE/../commands"/context-*.md "$HERE/../skills/context/SKILL.md"; do
  [ -f "$doc" ] || continue
  if grep -qE '^[[:space:]]*export SESSION_CONTEXT_HOME' "$doc" \
     || grep -qE '(^|[[:space:]])env[[:space:]]+SESSION_CONTEXT_HOME=' "$doc" \
     || grep -qE 'SESSION_CONTEXT_HOME=[^[:space:]]*[[:space:]]+bash([[:space:]]|$)' "$doc"; then
    doc_stale="$doc_stale $(basename "$doc")(executable-export)"
  fi
  grep -q "inherited" "$doc" || doc_stale="$doc_stale $(basename "$doc")(missing-inherited)"
done
grep -qF "point-in-time preview" "$HERE/../commands/context-remove.md" \
  || doc_stale="$doc_stale context-remove(point-in-time)"
grep -qF '^[a-z0-9]+(_[a-z0-9]+)*$' "$HERE/../commands/context-remove.md" \
  || doc_stale="$doc_stale context-remove(label-validation)"
grep -qF "writer lock" "$HERE/../commands/context-remove.md" \
  || doc_stale="$doc_stale context-remove(concurrency-caveat)"
grep -qF "changing directories does not switch stores" "$HERE/../skills/context/SKILL.md" \
  || doc_stale="$doc_stale context(store-scope)"
if [ -z "$doc_stale" ]; then
  pass "docs_inherited_env_contract"
else
  fail "docs_inherited_env_contract" "stale/missing:$doc_stale"
fi

# --- Test 20b: exact-root sandbox — release and dead-lock reclaim never write the parent ---
# Models a child sandbox whose ONLY writable root is the store itself (e.g. a
# Codex pane granted .tmp/contexts but not .tmp/): the quarantine used by owner
# release and dead-lock reclaim must stay inside SESSION_CONTEXT_HOME.
XR_PARENT="$TMP/exact-root"
XR_STORE="$XR_PARENT/contexts"
mkdir -p "$XR_STORE"
chmod 700 "$XR_STORE"
printf '# exact-root snapshot\nsurvives lock turnover\n' > "$XR_STORE/proj_xr.md"
chmod 600 "$XR_STORE/proj_xr.md"
chmod 555 "$XR_PARENT"
xr_parent_before=$(ls -1a "$XR_PARENT" 2>/dev/null)
# (a) normal lock acquisition + owner release through a real entry point
xr_out1=$(SESSION_CONTEXT_HOME="$XR_STORE" bash "$HERE/list-contexts.sh" 2>&1); xr_rc1=$?
# (b) a valid dead writer-lock generation, recovered through the same entry point
mkdir -m 700 "$XR_STORE/.knowledge-context.lock" 2>/dev/null
xr_dead=999999
while kill -0 "$xr_dead" 2>/dev/null; do xr_dead=$((xr_dead + 1)); done
printf '%s\n' "$xr_dead" > "$XR_STORE/.knowledge-context.lock/pid"
chmod 600 "$XR_STORE/.knowledge-context.lock/pid"
xr_out2=$(SESSION_CONTEXT_HOME="$XR_STORE" bash "$HERE/list-contexts.sh" 2>&1); xr_rc2=$?
xr_parent_after=$(ls -1a "$XR_PARENT" 2>/dev/null)
xr_residue=$(find "$XR_STORE" -mindepth 1 \( -name '.knowledge-context.lock' -o -name '.knowledge-context-stale.*' -o -name '.knowledge-context.tmp.*' \) -print 2>/dev/null)
xr_sibling=$(find "${XR_STORE}.knowledge-context-stale."* -maxdepth 0 -print -quit 2>/dev/null)
chmod 755 "$XR_PARENT"
if [ "$xr_rc1" -eq 0 ] && [ "$xr_rc2" -eq 0 ] \
   && echo "$xr_out1" | grep -qF "proj_xr" \
   && echo "$xr_out2" | grep -qF "proj_xr" \
   && grep -qF "survives lock turnover" "$XR_STORE/proj_xr.md" \
   && [ "$xr_parent_before" = "$xr_parent_after" ] \
   && [ -z "$xr_residue" ] && [ -z "$xr_sibling" ]; then
  pass "exact_root_release_and_reclaim_no_parent_write"
else
  fail "exact_root_release_and_reclaim_no_parent_write" "rc1=$xr_rc1 rc2=$xr_rc2 residue=$xr_residue sibling=$xr_sibling out1=$xr_out1 out2=$xr_out2"
fi

# --- Test 20c: a quarantine orphaned by a killed teardown is swept under the lock ---
ORPHAN_STORE="$TMP/orphan-contexts"
mkdir -m 700 "$ORPHAN_STORE"
printf '# orphan store\n' > "$ORPHAN_STORE/proj_orphan.md"
chmod 600 "$ORPHAN_STORE/proj_orphan.md"
orph_dead=999999
while kill -0 "$orph_dead" 2>/dev/null; do orph_dead=$((orph_dead + 1)); done
ORPHAN_Q="$ORPHAN_STORE/.knowledge-context-stale.$orph_dead"
mkdir -m 700 "$ORPHAN_Q"
printf '%s\n' "$orph_dead" > "$ORPHAN_Q/pid"
chmod 600 "$ORPHAN_Q/pid"
mkdir -m 700 "$ORPHAN_Q/.reclaim"
orph_out=$(SESSION_CONTEXT_HOME="$ORPHAN_STORE" bash "$HERE/list-contexts.sh" 2>&1); orph_rc=$?
if [ "$orph_rc" -eq 0 ] && echo "$orph_out" | grep -qF "proj_orphan" \
   && [ ! -e "$ORPHAN_Q" ] \
   && [ ! -e "$ORPHAN_STORE/.knowledge-context.lock" ]; then
  pass "orphaned_quarantine_swept_under_lock"
else
  fail "orphaned_quarantine_swept_under_lock" "rc=$orph_rc exists=$([ -e "$ORPHAN_Q" ] && echo yes || echo no) out=$orph_out"
fi

# --- Test 20d: a planted symlink at a quarantine name is rejected, not followed ---
EVIL_STORE="$TMP/evil-quarantine-contexts"
mkdir -m 700 "$EVIL_STORE"
mkdir -m 700 "$TMP/evil-target"
ln -s "$TMP/evil-target" "$EVIL_STORE/.knowledge-context-stale.12345"
evil_out=$(SESSION_CONTEXT_HOME="$EVIL_STORE" bash "$HERE/list-contexts.sh" 2>&1); evil_rc=$?
if [ "$evil_rc" -ne 0 ] && echo "$evil_out" | grep -q "quarantine cannot be a symbolic link" \
   && [ -e "$TMP/evil-target" ] && [ -L "$EVIL_STORE/.knowledge-context-stale.12345" ]; then
  pass "quarantine_symlink_rejected_not_followed"
else
  fail "quarantine_symlink_rejected_not_followed" "rc=$evil_rc out=$evil_out"
fi

# --- Test 21: unset SESSION_CONTEXT_HOME fails closed with inherited/relaunch guidance ---
unset_out=$(env -u SESSION_CONTEXT_HOME bash "$HERE/list-contexts.sh" 2>&1); unset_rc=$?
if [ "$unset_rc" -ne 0 ] \
   && echo "$unset_out" | grep -q "inherited" \
   && echo "$unset_out" | grep -q "relaunch"; then
  pass "unset_home_fails_closed_with_relaunch_guidance"
else
  fail "unset_home_fails_closed_with_relaunch_guidance" "rc=$unset_rc out=$unset_out"
fi

# --- validator: the retry contract, deterministically ----------------------
# The race test below is realistic but probabilistic -- at this fixture size it
# only catches a regression about one run in three. THIS is the actual guard:
# it pins the three-valued walk contract that makes the retry possible, with no
# timing involved. _context_validate_tree must retry status 2 (transient walk
# failure) and must NOT retry status 1 (structural violation).
echo
echo "--- validator: retry contract (deterministic) ---"

retry_probe() {
  # $1 = statuses the stubbed walk returns, in order (space separated)
  local statuses="$1"
  (
    source "$HERE/lib.sh"
    # shellcheck disable=SC2317
    _context_validate_tree_walk() {
      local -a queue
      read -r -a queue <<< "$STUB_STATUSES"
      local idx="${STUB_CALLS:-0}"
      STUB_CALLS=$((idx + 1))
      printf '%s' "$STUB_CALLS" > "$STUB_COUNT_FILE"
      local st="${queue[$idx]:-${queue[${#queue[@]}-1]}}"
      return "$st"
    }
    # Neutralize the post-walk artifact checks: this probe is about the retry
    # loop alone, and both are separately covered above.
    # shellcheck disable=SC2317
    _context_validate_quarantine_artifact() { return 0; }
    # shellcheck disable=SC2317
    _context_validate_lock_artifact() { return 0; }
    export STUB_STATUSES="$statuses"
    STUB_COUNT_FILE="$TMP/stub_calls"
    export STUB_COUNT_FILE
    printf '0' > "$STUB_COUNT_FILE"
    STUB_CALLS=0
    _context_validate_tree "$retry_dir" >/dev/null 2>&1
    printf '%s:%s' "$?" "$(cat "$STUB_COUNT_FILE")"
  )
}

retry_dir="$TMP/retry_probe"
mkdir -p "$retry_dir"
chmod 700 "$retry_dir"

# transient twice then clean -> overall success, and it really did re-walk
probe=$(retry_probe "2 2 0")
case "$probe" in
  0:3) pass "validator_retries_transient_walk_failure" ;;
  *) fail "validator_retries_transient_walk_failure" "expected rc=0 after 3 walks, got rc:calls=$probe" ;;
esac

# structural violation -> reported immediately, exactly one walk, no retry
probe=$(retry_probe "1 0 0")
case "$probe" in
  1:1) pass "validator_does_not_retry_structural_violation" ;;
  *) fail "validator_does_not_retry_structural_violation" "expected rc=1 after 1 walk, got rc:calls=$probe" ;;
esac

# never stabilizes -> bounded, fails closed rather than looping forever
probe=$(retry_probe "2")
case "$probe" in
  1:*) pass "validator_bounded_when_walk_never_stabilizes" ;;
  *) fail "validator_bounded_when_walk_never_stabilizes" "expected rc=1, got rc:calls=$probe" ;;
esac

# --- validator: transient traversal failure is retried, not reported -------
# A concurrent writer creates and removes .knowledge-context.lock constantly.
# When that pathname vanished between find(1) enumerating and stat'ing it, BSD
# find exited nonzero and _context_validate_tree condemned a healthy store
# (~1-3 per 800 validations against an EMPTY store; a single snapshot masks the
# window, so this fixture is deliberately empty apart from .history). Each
# release also leaves a .knowledge-context-stale.<pid> quarantine for a moment,
# and a validator that saw it vanish between its checks used to report it as
# not a directory (scripts/test-context-locks.py has the deterministic case).
echo
echo "--- validator: bounded revalidation under a concurrent writer ---"

race_store="$TMP/race_store"
mkdir -p "$race_store/.history"
chmod 700 "$race_store" "$race_store/.history"
(
  # shellcheck source=lib.sh
  source "$HERE/lib.sh"
  (
    for _ in $(seq 1 200); do
      acquire_context_store_lock "$race_store" >/dev/null 2>&1 || exit 11
      release_context_store_lock >/dev/null 2>&1 || exit 12
    done
  ) &
  race_writer=$!
  race_fail=0
  race_checks=0
  while kill -0 "$race_writer" 2>/dev/null; do
    if ! _context_validate_tree "$race_store" >/dev/null 2>"$TMP/race_error"; then
      race_fail=$((race_fail + 1))
      # Keep the first rejection's message for the failure report.
      [ -s "$TMP/race_first_error" ] || cp "$TMP/race_error" "$TMP/race_first_error"
    fi
    race_checks=$((race_checks + 1))
  done
  wait "$race_writer"
  printf '%s %s\n' "$race_checks" "$race_fail"
) > "$TMP/race_result" 2>/dev/null
race_checks=$(cut -d' ' -f1 < "$TMP/race_result")
race_fail=$(cut -d' ' -f2 < "$TMP/race_result")
if [ "${race_fail:-1}" = "0" ] && [ "${race_checks:-0}" -gt 50 ]; then
  pass "validator_no_spurious_failure_under_writer_churn"
else
  fail "validator_no_spurious_failure_under_writer_churn" \
    "$race_fail spurious rejection(s) of a healthy store across $race_checks validations; first: $(head -1 "$TMP/race_first_error" 2>/dev/null)"
fi

# The retry must not soften a real violation: a structural problem is
# deterministic and has to be reported on the first pass.
race_bad="$TMP/race_bad"
mkdir -p "$race_bad/.history"
mkdir "$race_bad/.git"
race_bad_out=$( (source "$HERE/lib.sh"; _context_validate_tree "$race_bad") 2>&1 >/dev/null )
race_bad_rc=$?
if [ "$race_bad_rc" -ne 0 ]; then
  case "$race_bad_out" in
    *"unexpected nested directory"*) pass "validator_still_rejects_structural_violation" ;;
    *) fail "validator_still_rejects_structural_violation" "wrong error: $(printf '%s' "$race_bad_out" | head -1)" ;;
  esac
else
  fail "validator_still_rejects_structural_violation" "retry masked a real violation (rc=0)"
fi

# --- Summary ---
echo
echo "=== Results: $PASS passed, $FAIL failed ==="
if [ "$FAIL" -gt 0 ]; then
  for f in "${FAILURES[@]}"; do echo "  - $f"; done
  exit 1
fi
