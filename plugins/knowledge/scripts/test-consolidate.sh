#!/usr/bin/env bash
# test-consolidate.sh — hermetic tests for Phase D (consolidate skill): the
# DETERMINISTIC subset of Phase D acceptance,
# scripted. skills/consolidate/SKILL.md is a user-run, agent-judgment
# workflow (near-duplicate judgment, which section a new index row belongs
# under, what counts as a "session learning") that cannot be exercised by a
# shell script — this suite instead simulates the skill's MECHANICAL steps
# exactly as SKILL.md prescribes them (resolve → baseline health → read
# MEMORY.md → dedup pass → build staged target/index → apply one item at a
# time → exit gate) against the already-landed B1-B3 kernel scripts
# (memory-write.sh, memory-lint.sh, memory-index.sh, memory-backlinks.sh,
# memory-search.sh, memory-remember.sh), proving the rails the skill depends
# on actually behave the way the skill document says they do. All fixture
# content is synthetic (ProjectA/ProjectB-style), never real project names.
# Uses isolated git repos under a temp dir; cleans up on exit.
#
# This suite intentionally does not re-test memory-write.sh's own
# lock/journal/recovery/CAS internals (test-memory-kernel.sh already covers
# those exhaustively) or memory-search.sh's scoring/output-schema contract
# (test-retrieval.sh covers that) — it tests the Phase D SURFACE: the exact
# sequences skills/consolidate/SKILL.md documents, end to end.
#
# Usage: bash test-consolidate.sh [-v]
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
WRITER="$HERE/memory-write.sh"
REMEMBER="$HERE/memory-remember.sh"
LINT="$HERE/memory-lint.sh"
INDEXTOOL="$HERE/memory-index.sh"
BACKLINKS="$HERE/memory-backlinks.sh"
SEARCH="$HERE/memory-search.sh"
SKILL_MD="$HERE/../skills/consolidate/SKILL.md"
COMMAND_MD="$HERE/../commands/consolidate.md"

PASS=0
FAIL=0
FAILURES=()
TMP="$(mktemp -d -t kmconsolidate-test-XXXXXX)"
TMP="$(cd "$TMP" && pwd -P)"

cleanup() {
  chmod -R u+rwx "$TMP" 2>/dev/null || true
  rm -rf "$TMP" 2>/dev/null || true
}
trap cleanup EXIT

pass() { PASS=$((PASS + 1)); echo "  PASS  $1"; }
fail() { FAIL=$((FAIL + 1)); FAILURES+=("$1: $2"); echo "  FAIL  $1 -- $2"; }

# Default identity: a non-reviewer executor name, so writes proceed by
# default. Role-refusal tests override/unset this per invocation.
export KNOWLEDGE_PANE_NAME=test-executor
unset SESSION_CHAT_PANE_NAME 2>/dev/null || true

echo "=== consolidate (Phase D) tests (tmp: $TMP) ==="

# ---------------------------------------------------------------------------
# helpers (conventions match test-capture.sh / test-memory-kernel.sh)
# ---------------------------------------------------------------------------
new_repo() {
  local d="$1"
  rm -rf "$d"
  mkdir -p "$d"
  (cd "$d" && git init -q .)
}

# bootstrap_store <repo-dir> -> echoes the canonical (root) store path.
bootstrap_store() {
  local d="$1" store
  new_repo "$d"
  (cd "$d" && echo ".agents/memory/" >> .gitignore && git add .gitignore && git commit -q -m init)
  store="$d/.agents/memory"
  bash "$WRITER" bootstrap --store "$store" > /dev/null 2>&1
  (cd "$store" && pwd -P)
}

# bootstrap_nested_store <repo-dir> <child-name> -> echoes the nested
# (per-role/per-child) store path -- the OTHER real layout shape from the
# spec's "Multi-store layouts" section.
bootstrap_nested_store() {
  local d="$1" child="$2" store
  new_repo "$d"
  (cd "$d" && echo ".agents/memory/" >> .gitignore && git add .gitignore && git commit -q -m init)
  mkdir -p "$d/.agents/memory"
  store="$d/.agents/memory/$child"
  bash "$WRITER" bootstrap --store "$store" > /dev/null 2>&1
  (cd "$store" && pwd -P)
}

mw_call() {
  bash -c "source '$WRITER'; $1"
}

sha_of() {
  mw_call "km_sha256_file '$1' 2>/dev/null"
}

# write_canonical <path> <type> <name> <desc> [created] [updated]
write_canonical() {
  local path="$1" type="$2" name="$3" desc="$4" created="${5:-2026-01-01}" updated="${6:-2026-01-02}"
  cat > "$path" <<EOF
---
schema_version: 1
name: $name
description: $desc
metadata:
  type: $type
created: $created
updated: $updated
---
**Why:** synthetic fixture reason.

**How to apply:** synthetic fixture application.
EOF
}

# stage_candidate <path> <source> <sensitivity> <name> <desc> <type>
stage_candidate() {
  local path="$1" src="$2" sens="$3" name="$4" desc="$5" type="$6"
  {
    echo "---"
    echo "source: $src"
    echo "sensitivity: $sens"
    echo "proposed:"
    echo "  schema_version: \"1\""
    echo "  name: $name"
    echo "  description: $desc"
    echo "  metadata:"
    echo "    type: $type"
    echo "---"
    echo "**Why:** synthetic capture."
    echo
    echo "**How to apply:** n/a."
  } > "$path"
}

assert_rc() {
  local label="$1" expected="$2" actual="$3"
  if [ "$actual" = "$expected" ]; then
    pass "$label"
  else
    fail "$label" "expected rc=$expected got rc=$actual"
  fi
}

assert_eq() {
  local label="$1" expected="$2" actual="$3"
  if [ "$actual" = "$expected" ]; then
    pass "$label"
  else
    fail "$label" "expected [$expected] got [$actual]"
  fi
}

assert_contains() {
  local label="$1" haystack="$2" needle="$3"
  case "$haystack" in
    *"$needle"*) pass "$label" ;;
    *) fail "$label" "expected output to contain [$needle], got: $haystack" ;;
  esac
}

assert_not_contains() {
  local label="$1" haystack="$2" needle="$3"
  case "$haystack" in
    *"$needle"*) fail "$label" "expected output NOT to contain [$needle], got: $haystack" ;;
    *) pass "$label" ;;
  esac
}

assert_file_present() {
  local label="$1" path="$2"
  if [ -e "$path" ]; then
    pass "$label"
  else
    fail "$label" "expected $path to be present"
  fi
}

assert_file_absent() {
  local label="$1" path="$2"
  if [ ! -e "$path" ] && [ ! -L "$path" ]; then
    pass "$label"
  else
    fail "$label" "expected $path to be absent"
  fi
}

# tree_hash <dir> -- stable aggregate hash of relpath+content for every
# regular file under dir (sorted); proves a sequence of steps left the store
# byte-identical.
tree_hash() {
  local dir="$1" f rel
  {
    find "$dir" -type f 2>/dev/null | LC_ALL=C sort | while IFS= read -r f; do
      rel="${f#"$dir"/}"
      printf '%s\n' "$rel"
      shasum -a 256 "$f" 2>/dev/null | awk '{print $1}'
    done
  } | shasum -a 256 | awk '{print $1}'
}

# seed_alpha_beta_files <store> -- two authoritative files + a flat index,
# used by the dedup-determinism fixtures on both layout shapes.
seed_alpha_beta_files() {
  local store="$1"
  write_canonical "$store/project_alpha_timeout_fix.md" project "ProjectA Alpha Timeout Fix" "extends retry timeout for alpha background jobs"
  write_canonical "$store/reference_beta_config_notes.md" reference "ProjectB Beta Config Notes" "environment variable reference for the beta service"
  chmod 600 "$store"/*.md
  cat > "$store/MEMORY.md" <<'EOF'
- [ProjectA Alpha Timeout Fix](project_alpha_timeout_fix.md) -- extends retry timeout for alpha background jobs
- [ProjectB Beta Config Notes](reference_beta_config_notes.md) -- environment variable reference for the beta service
EOF
  chmod 600 "$store/MEMORY.md"
}

# ===========================================================================
# 1. DEDUP CANDIDATE-SET DETERMINISM (both real layout shapes: root store,
# and a nested per-role/per-child store) -- same query -> same ranked slugs
# feeding the near-duplicate judgment (SKILL.md step 5).
# ===========================================================================
echo "--- 1. dedup candidate-set determinism ---"

dedup_case() {
  local label="$1" store="$2" out1 out2 rc1 top_slug g1 g2

  out1=$(bash "$SEARCH" --store "$store" alpha timeout 2>&1); rc1=$?
  out2=$(bash "$SEARCH" --store "$store" alpha timeout 2>&1)
  assert_rc "${label}_search_exit0" 0 "$rc1"
  assert_eq "${label}_search_deterministic_repeat" "$out1" "$out2"
  top_slug=$(printf '%s\n' "$out1" | head -1 | cut -f2)
  assert_eq "${label}_search_top_hit_is_expected_duplicate" "project_alpha_timeout_fix" "$top_slug"

  g1=$(grep -n -i -E -- "name:.*alpha|description:.*alpha" "$store"/*.md 2>/dev/null)
  g2=$(grep -n -i -E -- "name:.*alpha|description:.*alpha" "$store"/*.md 2>/dev/null)
  assert_eq "${label}_grep_backstop_deterministic_repeat" "$g1" "$g2"
  assert_contains "${label}_grep_backstop_finds_duplicate" "$g1" "project_alpha_timeout_fix.md"
}

storeA=$(bootstrap_store "$TMP/dedup_root")
seed_alpha_beta_files "$storeA"
dedup_case "dedup_root_layout" "$storeA"

storeB=$(bootstrap_nested_store "$TMP/dedup_nested" "roleA")
seed_alpha_beta_files "$storeB"
dedup_case "dedup_nested_layout" "$storeB"

# ===========================================================================
# 2. UPDATE-PATH APPLY THROUGH THE WRITER, PRESERVING EACH INDEX STYLE
# ===========================================================================

echo "--- 2a. UPDATE apply -- flat index style (sequential, one item at a time) ---"

fstore=$(bootstrap_store "$TMP/idx_flat")
write_canonical "$fstore/project_alpha_timeout_fix.md" project "ProjectA Alpha Timeout Fix" "extends retry timeout for alpha background jobs"
write_canonical "$fstore/reference_beta_config_notes.md" reference "ProjectB Beta Config Notes" "environment variable reference for the beta service"
chmod 600 "$fstore"/*.md
cat > "$fstore/MEMORY.md" <<'EOF'
- [ProjectA Alpha Timeout Fix](project_alpha_timeout_fix.md) -- extends retry timeout for alpha background jobs
- [ProjectB Beta Config Notes](reference_beta_config_notes.md) -- environment variable reference for the beta service
EOF
chmod 600 "$fstore/MEMORY.md"

# Item 1 (CREATE): a brand-new feedback learning gets its own new flat row.
ei=$(sha_of "$fstore/MEMORY.md")
cat > "$TMP/flat_create_target.md" <<'EOF'
---
schema_version: 1
name: ProjectA Commit Habits
description: structure commits around one logical change
metadata:
  type: feedback
created: 2026-01-01
updated: 2026-01-01
---
**Why:** synthetic fixture reason.

**How to apply:** synthetic fixture application.
EOF
cat > "$TMP/flat_index_after_create.md" <<'EOF'
- [ProjectA Alpha Timeout Fix](project_alpha_timeout_fix.md) -- extends retry timeout for alpha background jobs
- [ProjectB Beta Config Notes](reference_beta_config_notes.md) -- environment variable reference for the beta service
- [ProjectA Commit Habits](feedback_projecta_commit_habits.md) -- structure commits around one logical change
EOF
out=$(bash "$WRITER" apply --store "$fstore" --target feedback_projecta_commit_habits.md \
  --staged-target "$TMP/flat_create_target.md" --staged-index "$TMP/flat_index_after_create.md" \
  --expect-target absent --expect-index "$ei" 2>&1); rc=$?
assert_rc "flat_create_apply_exit0" 0 "$rc"
assert_file_present "flat_create_target_present" "$fstore/feedback_projecta_commit_habits.md"

# Item 2 (UPDATE): the alpha-timeout learning duplicates an existing file;
# extend its body, leave its index row exactly as-is. Section 11 covers the
# hashes that SKILL.md records before approval.
et=$(sha_of "$fstore/project_alpha_timeout_fix.md")
ei=$(sha_of "$fstore/MEMORY.md")
cat > "$TMP/flat_update_target.md" <<'EOF'
---
schema_version: 1
name: ProjectA Alpha Timeout Fix
description: extends retry timeout for alpha background jobs
metadata:
  type: project
created: 2026-01-01
updated: 2026-02-01
---
**Why:** synthetic fixture reason.

**How to apply:** synthetic fixture application. Extended further after a second alpha-job timeout was observed: the retry window now doubles on the third attempt.
EOF
cat > "$TMP/flat_index_after_update.md" <<'EOF'
- [ProjectA Alpha Timeout Fix](project_alpha_timeout_fix.md) -- extends retry timeout for alpha background jobs
- [ProjectB Beta Config Notes](reference_beta_config_notes.md) -- environment variable reference for the beta service
- [ProjectA Commit Habits](feedback_projecta_commit_habits.md) -- structure commits around one logical change
EOF
out=$(bash "$WRITER" apply --store "$fstore" --target project_alpha_timeout_fix.md \
  --staged-target "$TMP/flat_update_target.md" --staged-index "$TMP/flat_index_after_update.md" \
  --expect-target "$et" --expect-index "$ei" 2>&1); rc=$?
assert_rc "flat_update_apply_exit0" 0 "$rc"
assert_contains "flat_update_body_extended" "$(cat "$fstore/project_alpha_timeout_fix.md")" "doubles on the third attempt"

idx_out=$(bash "$INDEXTOOL" --store "$fstore" 2>&1); idx_rc=$?
assert_rc "flat_update_index_clean_exit0" 0 "$idx_rc"
assert_eq "flat_update_index_no_drift_output" "" "$idx_out"

echo "--- 2b. UPDATE apply -- sectioned index style ---"

sstore=$(bootstrap_store "$TMP/idx_sectioned")
write_canonical "$sstore/project_alpha_timeout_fix.md" project "ProjectA Alpha Timeout Fix" "extends retry timeout for alpha background jobs"
write_canonical "$sstore/feedback_team_commit_habits.md" feedback "ProjectA Commit Habits" "structure commits around one logical change"
chmod 600 "$sstore"/*.md
cat > "$sstore/MEMORY.md" <<'EOF'
## Project
- [ProjectA Alpha Timeout Fix](project_alpha_timeout_fix.md) -- extends retry timeout for alpha background jobs
## Feedback
- [ProjectA Commit Habits](feedback_team_commit_habits.md) -- structure commits around one logical change
EOF
chmod 600 "$sstore/MEMORY.md"

ei=$(sha_of "$sstore/MEMORY.md")
cat > "$TMP/sectioned_new_target.md" <<'EOF'
---
schema_version: 1
name: ProjectB Cache Warm Notes
description: cache warm-up sequence for the ProjectB service
metadata:
  type: project
created: 2026-01-01
updated: 2026-01-01
---
**Why:** synthetic fixture reason.

**How to apply:** synthetic fixture application.
EOF
cat > "$TMP/sectioned_index_after_create.md" <<'EOF'
## Project
- [ProjectA Alpha Timeout Fix](project_alpha_timeout_fix.md) -- extends retry timeout for alpha background jobs
- [ProjectB Cache Warm Notes](project_cache_warm_notes.md) -- cache warm-up sequence for the ProjectB service
## Feedback
- [ProjectA Commit Habits](feedback_team_commit_habits.md) -- structure commits around one logical change
EOF
out=$(bash "$WRITER" apply --store "$sstore" --target project_cache_warm_notes.md \
  --staged-target "$TMP/sectioned_new_target.md" --staged-index "$TMP/sectioned_index_after_create.md" \
  --expect-target absent --expect-index "$ei" 2>&1); rc=$?
assert_rc "sectioned_create_apply_exit0" 0 "$rc"

idx_out=$(bash "$INDEXTOOL" --store "$sstore" 2>&1); idx_rc=$?
assert_rc "sectioned_create_index_clean_exit0" 0 "$idx_rc"
assert_eq "sectioned_create_index_no_drift_output" "" "$idx_out"

final_index=$(cat "$sstore/MEMORY.md")
assert_contains "sectioned_feedback_section_preserved" "$final_index" "- [ProjectA Commit Habits](feedback_team_commit_habits.md) -- structure commits around one logical change"
assert_contains "sectioned_headings_preserved" "$final_index" "## Feedback"

echo "--- 2c. UPDATE apply -- multi-link index rows ---"

mstore=$(bootstrap_store "$TMP/idx_multilink")
write_canonical "$mstore/redis_tls_incident.md" project "Redis TLS Incident" "TLS handshake fix for Redis 7"
write_canonical "$mstore/redis_setup_guide.md" reference "Redis Setup Guide" "how the shared Redis instance is provisioned"
chmod 600 "$mstore"/*.md
cat > "$mstore/MEMORY.md" <<'EOF'
- [Redis TLS Incident](redis_tls_incident.md) -- TLS handshake fix for Redis 7 (see also [Redis Setup Guide](redis_setup_guide.md))
- [Redis Setup Guide](redis_setup_guide.md) -- how the shared Redis instance is provisioned
EOF
chmod 600 "$mstore/MEMORY.md"

et=$(sha_of "$mstore/redis_tls_incident.md")
ei=$(sha_of "$mstore/MEMORY.md")
cat > "$TMP/multilink_target_update.md" <<'EOF'
---
schema_version: 1
name: Redis TLS Incident
description: TLS handshake fix for Redis 7
metadata:
  type: project
created: 2026-01-01
updated: 2026-02-01
---
**Why:** synthetic fixture reason.

**How to apply:** synthetic fixture application. A second incident confirmed
the fix also applies to the read-replica connections.
EOF
# Only the FIRST row's hook text changes; its same-row cross-reference link
# to [Redis Setup Guide](redis_setup_guide.md) must be preserved untouched.
cat > "$TMP/multilink_index_after_update.md" <<'EOF'
- [Redis TLS Incident](redis_tls_incident.md) -- TLS handshake fix, now covering read replicas too (see also [Redis Setup Guide](redis_setup_guide.md))
- [Redis Setup Guide](redis_setup_guide.md) -- how the shared Redis instance is provisioned
EOF
out=$(bash "$WRITER" apply --store "$mstore" --target redis_tls_incident.md \
  --staged-target "$TMP/multilink_target_update.md" --staged-index "$TMP/multilink_index_after_update.md" \
  --expect-target "$et" --expect-index "$ei" 2>&1); rc=$?
assert_rc "multilink_update_apply_exit0" 0 "$rc"

idx_out=$(bash "$INDEXTOOL" --store "$mstore" 2>&1); idx_rc=$?
assert_rc "multilink_update_index_clean_exit0" 0 "$idx_rc"
assert_eq "multilink_update_index_no_drift_output" "" "$idx_out"

final_index=$(cat "$mstore/MEMORY.md")
assert_contains "multilink_cross_reference_preserved" "$final_index" "(see also [Redis Setup Guide](redis_setup_guide.md))"

# ===========================================================================
# 3. INBOX-CANDIDATE PROMOTION END TO END + TASK-CLOSE ROUND TRIP
# (capture -> list -> apply --candidate -> candidate gone only after
# verified install; a fixture tracked item closes -> remember captures the
# learning -> consolidate-mechanics promote it -> tracker file untouched)
# ===========================================================================
echo "--- 3. inbox-candidate promotion + task-close round trip ---"

proot="$TMP/promote_flow"
pstore=$(bootstrap_store "$proot")

# The tracker fixture lives OUTSIDE the memory store, exactly like a real
# repo's docs/TODO.md -- this suite never touches it via any knowledge-plugin
# surface; it only asserts the memory-side flow never reaches it.
cat > "$proot/TODO.md" <<'EOF'
# TODO

- [ ] ProjectA: investigate deploy timeout flakiness
- [ ] ProjectB: rotate staging credentials
EOF
# Simulate the tracked item closing (a human docs-authoring action -- never
# performed by this plugin).
sed -i.bak 's/\[ \] ProjectA: investigate deploy timeout flakiness/[x] ProjectA: investigate deploy timeout flakiness/' "$proot/TODO.md"
rm -f "$proot/TODO.md.bak"
todo_hash_after_close=$(shasum -a 256 "$proot/TODO.md" | awk '{print $1}')

f_learn="$TMP/task_close_staged.md"
stage_candidate "$f_learn" "task-close-projecta-deploy" "normal" "ProjectA Deploy Timeout Root Cause" "root cause: handshake retries exhausted before backoff kicked in" feedback

out=$(bash "$REMEMBER" --store "$pstore" --staged "$f_learn" 2>&1); rc=$?
assert_rc "task_close_capture_exit0" 0 "$rc"
tkey=$(printf '%s\n' "$out" | grep '^capture_id: ' | sed 's/^capture_id: //')

out_list=$(bash "$REMEMBER" --store "$pstore" --list 2>&1); rc=$?
assert_rc "task_close_list_exit0" 0 "$rc"
assert_contains "task_close_list_shows_candidate" "$out_list" "$tkey"

ei=$(sha_of "$pstore/MEMORY.md")
ec=$(sha_of "$pstore/.inbox/${tkey}.md")
cat > "$TMP/task_close_target.md" <<'EOF'
---
schema_version: 1
name: ProjectA Deploy Timeout Root Cause
description: root cause: handshake retries exhausted before backoff kicked in
metadata:
  type: feedback
created: 2026-01-01
updated: 2026-01-01
---
**Why:** synthetic fixture reason.

**How to apply:** synthetic fixture application.
EOF
cat > "$TMP/task_close_index.md" <<'EOF'
- [ProjectA Deploy Timeout Root Cause](feedback_projecta_deploy_timeout_root_cause.md) -- root cause: handshake retries exhausted before backoff kicked in
EOF
out=$(bash "$WRITER" apply --store "$pstore" --target feedback_projecta_deploy_timeout_root_cause.md \
  --staged-target "$TMP/task_close_target.md" --staged-index "$TMP/task_close_index.md" \
  --expect-target absent --expect-index "$ei" \
  --candidate "$tkey" --expect-candidate "$ec" 2>&1); rc=$?
assert_rc "task_close_apply_exit0" 0 "$rc"
assert_file_present "task_close_target_created" "$pstore/feedback_projecta_deploy_timeout_root_cause.md"
assert_file_absent "task_close_candidate_consumed_only_after_apply" "$pstore/.inbox/${tkey}.md"

todo_hash_final=$(shasum -a 256 "$proot/TODO.md" | awk '{print $1}')
assert_eq "task_close_tracker_untouched_by_memory_flow" "$todo_hash_after_close" "$todo_hash_final"

idx_out=$(bash "$INDEXTOOL" --store "$pstore" 2>&1); idx_rc=$?
assert_rc "task_close_index_clean_exit0" 0 "$idx_rc"
assert_eq "task_close_index_no_drift_output" "" "$idx_out"

# ===========================================================================
# 4. DANGLING-[[LINK]] FLAG SURFACING
# ===========================================================================
echo "--- 4. dangling link flag surfacing ---"

dstore=$(bootstrap_store "$TMP/dangling_flag")
ei=$(sha_of "$dstore/MEMORY.md")
cat > "$TMP/dangling_target.md" <<'EOF'
---
schema_version: 1
name: ProjectA Rollback Runbook
description: steps to roll back a bad ProjectA deploy
metadata:
  type: project
created: 2026-01-01
updated: 2026-01-01
---
**Why:** synthetic fixture reason.

**How to apply:** see [[projecta_rollback_prereqs]] before running this --
that memory file does not exist yet, and forward-pointing links are legal.
EOF
cat > "$TMP/dangling_index.md" <<'EOF'
- [ProjectA Rollback Runbook](project_rollback_runbook.md) -- steps to roll back a bad ProjectA deploy
EOF
out=$(bash "$WRITER" apply --store "$dstore" --target project_rollback_runbook.md \
  --staged-target "$TMP/dangling_target.md" --staged-index "$TMP/dangling_index.md" \
  --expect-target absent --expect-index "$ei" 2>&1); rc=$?
assert_rc "dangling_fixture_apply_exit0" 0 "$rc"

bl_out=$(bash "$BACKLINKS" --store "$dstore" report 2>&1); rc=$?
assert_rc "dangling_report_exit0" 0 "$rc"
assert_contains "dangling_report_flags_link" "$bl_out" "dangling: [[projecta_rollback_prereqs]]"

# ===========================================================================
# 5. REVIEWER-ROLE / UNRESOLVED-IDENTITY REFUSAL PROPAGATION ON APPLY
# ===========================================================================
echo "--- 5. reviewer role / unresolved identity refusal on apply ---"

rstore=$(bootstrap_store "$TMP/role_refusal")
ei=$(sha_of "$rstore/MEMORY.md")
cat > "$TMP/role_target.md" <<'EOF'
---
schema_version: 1
name: ProjectA Role Test Item
description: fixture for role refusal
metadata:
  type: project
created: 2026-01-01
updated: 2026-01-01
---
**Why:** synthetic fixture reason.

**How to apply:** synthetic fixture application.
EOF
cat > "$TMP/role_index.md" <<'EOF'
- [ProjectA Role Test Item](project_role_test_item.md) -- fixture for role refusal
EOF

out=$(KNOWLEDGE_PANE_NAME=fleet-reviewer bash "$WRITER" apply --store "$rstore" --target project_role_test_item.md \
  --staged-target "$TMP/role_target.md" --staged-index "$TMP/role_index.md" \
  --expect-target absent --expect-index "$ei" 2>&1); rc=$?
assert_rc "apply_reviewer_refused_exit6" 6 "$rc"
assert_contains "apply_reviewer_refused_message" "$out" "reviewer role: memory writes refused"
assert_file_absent "apply_reviewer_refused_no_target" "$rstore/project_role_test_item.md"
assert_eq "apply_reviewer_refused_index_unchanged" "$ei" "$(sha_of "$rstore/MEMORY.md")"

out=$(env -u KNOWLEDGE_PANE_NAME -u SESSION_CHAT_PANE_NAME TMUX=/fake/sock,1,1 bash "$WRITER" apply --store "$rstore" --target project_role_test_item.md \
  --staged-target "$TMP/role_target.md" --staged-index "$TMP/role_index.md" \
  --expect-target absent --expect-index "$ei" 2>&1); rc=$?
assert_rc "apply_unresolved_identity_exit6" 6 "$rc"
assert_contains "apply_unresolved_identity_message" "$out" "unresolved pane identity"
assert_file_absent "apply_unresolved_identity_no_target" "$rstore/project_role_test_item.md"
assert_eq "apply_unresolved_identity_index_unchanged" "$ei" "$(sha_of "$rstore/MEMORY.md")"

# ===========================================================================
# 6. ABORTED-APPROVAL INVARIANT: everything up to (never including) the
# apply call is non-mutating -- if the user declines, the store is
# byte-identical to before the run started.
# ===========================================================================
echo "--- 6. aborted-approval invariant ---"

astore=$(bootstrap_store "$TMP/aborted_approval")
write_canonical "$astore/project_alpha_timeout_fix.md" project "ProjectA Alpha Timeout Fix" "extends retry timeout for alpha background jobs"
chmod 600 "$astore"/*.md
cat > "$astore/MEMORY.md" <<'EOF'
- [ProjectA Alpha Timeout Fix](project_alpha_timeout_fix.md) -- extends retry timeout for alpha background jobs
EOF
chmod 600 "$astore/MEMORY.md"

hash_before=$(tree_hash "$astore")

# Simulate SKILL.md steps 2-6 (baseline health, read MEMORY.md, dedup pass,
# build the full staged target+index) -- every staged file lands in $TMP,
# never inside the store.
bash "$LINT" --store "$astore" > /dev/null 2>&1
bash "$INDEXTOOL" --store "$astore" > /dev/null 2>&1
bash "$BACKLINKS" --store "$astore" report > /dev/null 2>&1
bash "$SEARCH" --store "$astore" alpha timeout > /dev/null 2>&1
grep -n -i -E -- "name:.*alpha" "$astore"/*.md > /dev/null 2>&1
cat "$astore/MEMORY.md" > /dev/null
cat > "$TMP/aborted_staged_target.md" <<'EOF'
---
schema_version: 1
name: ProjectA Alpha Timeout Fix
description: extends retry timeout for alpha background jobs
metadata:
  type: project
created: 2026-01-01
updated: 2026-02-01
---
**Why:** synthetic fixture reason.

**How to apply:** would have been extended, but the user declined approval.
EOF
cat > "$TMP/aborted_staged_index.md" <<'EOF'
- [ProjectA Alpha Timeout Fix](project_alpha_timeout_fix.md) -- extends retry timeout for alpha background jobs
- [ProjectA New Item](project_new_item.md) -- would have been proposed
EOF
# The user declines at SKILL.md step 7. No memory-write.sh apply call is made.

hash_after=$(tree_hash "$astore")
assert_eq "aborted_approval_store_byte_identical" "$hash_before" "$hash_after"

# ===========================================================================
# 7. LEGACY UPGRADE STAMPING ON AN UPDATE (upgrade only-on-UPDATE rule)
# ===========================================================================
echo "--- 7. legacy upgrade stamping on an update ---"

legstore=$(bootstrap_store "$TMP/legacy_upgrade")
cat > "$legstore/2025-03-04-deploy-notes.md" <<'EOF'
---
type: project
name: Deploy Notes
---
old legacy body content.
EOF
cat > "$legstore/credential_rotation_notes.md" <<'EOF'
---
type: feedback
name: Credential Rotation Notes
---
old legacy body content, no date anywhere in the name.
EOF
chmod 600 "$legstore"/*.md
cat > "$legstore/MEMORY.md" <<'EOF'
- [Deploy Notes](2025-03-04-deploy-notes.md) -- legacy deploy notes
- [Credential Rotation Notes](credential_rotation_notes.md) -- legacy credential rotation notes
EOF
chmod 600 "$legstore/MEMORY.md"

lint_pre_rc_check=$(bash "$LINT" --store "$legstore" > /dev/null 2>&1; echo $?)
assert_rc "legacy_pre_upgrade_lint_advisory_only_exit0" 0 "$lint_pre_rc_check"

# Case A: created derivable from the filename.
et=$(sha_of "$legstore/2025-03-04-deploy-notes.md")
ei=$(sha_of "$legstore/MEMORY.md")
cat > "$TMP/legacy_a_target.md" <<'EOF'
---
schema_version: 1
name: Deploy Notes
description: legacy deploy notes migrated to canonical schema
metadata:
  type: project
created: 2025-03-04
updated: 2026-01-02
---
**Why:** synthetic fixture reason.

**How to apply:** synthetic fixture application.
EOF
cat > "$TMP/legacy_a_index.md" <<'EOF'
- [Deploy Notes](2025-03-04-deploy-notes.md) -- legacy deploy notes
- [Credential Rotation Notes](credential_rotation_notes.md) -- legacy credential rotation notes
EOF
out=$(bash "$WRITER" apply --store "$legstore" --target "2025-03-04-deploy-notes.md" \
  --staged-target "$TMP/legacy_a_target.md" --staged-index "$TMP/legacy_a_index.md" \
  --expect-target "$et" --expect-index "$ei" 2>&1); rc=$?
assert_rc "legacy_upgrade_date_from_filename_apply_exit0" 0 "$rc"

lint_after_a=$(bash "$LINT" --store "$legstore" 2>&1)
assert_not_contains "legacy_upgrade_date_from_filename_no_error" "$lint_after_a" $'ERROR\t2025-03-04-deploy-notes.md'

# Case B: no derivable date -> created: unknown + migrated: <today>.
ei=$(sha_of "$legstore/MEMORY.md")
et2=$(sha_of "$legstore/credential_rotation_notes.md")
cat > "$TMP/legacy_b_target.md" <<'EOF'
---
schema_version: 1
name: Credential Rotation Notes
description: legacy credential rotation notes migrated to canonical schema
metadata:
  type: feedback
created: unknown
migrated: 2026-01-02
updated: 2026-01-02
---
**Why:** synthetic fixture reason.

**How to apply:** synthetic fixture application.
EOF
cat > "$TMP/legacy_b_index.md" <<'EOF'
- [Deploy Notes](2025-03-04-deploy-notes.md) -- legacy deploy notes
- [Credential Rotation Notes](credential_rotation_notes.md) -- legacy credential rotation notes
EOF
out=$(bash "$WRITER" apply --store "$legstore" --target "credential_rotation_notes.md" \
  --staged-target "$TMP/legacy_b_target.md" --staged-index "$TMP/legacy_b_index.md" \
  --expect-target "$et2" --expect-index "$ei" 2>&1); rc=$?
assert_rc "legacy_upgrade_created_unknown_migrated_apply_exit0" 0 "$rc"

lint_after_b=$(bash "$LINT" --store "$legstore" 2>&1)
assert_not_contains "legacy_upgrade_created_unknown_no_error" "$lint_after_b" $'ERROR\tcredential_rotation_notes.md'

# Negative control, isolated store: created: unknown WITHOUT migrated: must
# still be a lint ERROR -- proves case B's migrated: stamp was load-bearing.
negstore=$(bootstrap_store "$TMP/legacy_upgrade_negative")
cat > "$negstore/bad_unknown.md" <<'EOF'
---
schema_version: 1
name: Bad Unknown
description: fixture
metadata:
  type: project
created: unknown
updated: 2026-01-02
---
**Why:** synthetic fixture reason.

**How to apply:** synthetic fixture application.
EOF
chmod 600 "$negstore"/*.md
echo "- [Bad Unknown](bad_unknown.md) -- fixture" > "$negstore/MEMORY.md"
chmod 600 "$negstore/MEMORY.md"
lint_neg=$(bash "$LINT" --store "$negstore" 2>&1); lint_neg_rc=$?
assert_rc "legacy_upgrade_negative_control_exit4" 4 "$lint_neg_rc"
assert_contains "legacy_upgrade_negative_control_error_message" "$lint_neg" "created: unknown requires a migrated"

# ===========================================================================
# 8. EXIT-GATE RE-RUN ASSERTIONS
# ===========================================================================
echo "--- 8. exit gate re-run ---"

gate_lint=$(bash "$LINT" --store "$fstore" 2>&1); gate_lint_rc=$?
assert_rc "exit_gate_lint_clean_exit0" 0 "$gate_lint_rc"
assert_not_contains "exit_gate_lint_no_error_rows" "$gate_lint" "ERROR"$'\t'
gate_index=$(bash "$INDEXTOOL" --store "$fstore" 2>&1); gate_index_rc=$?
assert_rc "exit_gate_index_clean_exit0" 0 "$gate_index_rc"
assert_eq "exit_gate_index_no_drift_output" "" "$gate_index"
gate_bl=$(bash "$BACKLINKS" --store "$fstore" report 2>&1); gate_bl_rc=$?
assert_rc "exit_gate_backlinks_clean_exit0" 0 "$gate_bl_rc"
assert_eq "exit_gate_backlinks_no_findings" "" "$gate_bl"

# ===========================================================================
# 9. ZERO-NETWORK-EGRESS STATIC CHECK (this phase's own surfaces)
# ===========================================================================
echo "--- 9. zero network egress (static) ---"

egress_hit=""
# (This test script itself is deliberately excluded -- its own grep pattern
# below contains the literal substrings "curl"/"wget"/etc. and would always
# self-match; test-memory-kernel.sh / test-retrieval.sh follow the same
# convention of only scanning the scripts under test.)
for f in "$SKILL_MD" "$COMMAND_MD" "$WRITER" "$REMEMBER" "$SEARCH" "$BACKLINKS" "$LINT" "$INDEXTOOL"; do
  if grep -Eniq 'curl|wget|[^a-zA-Z]nc[[:space:]]|http\.client|urllib|requests\.|socket\.connect' "$f" 2>/dev/null; then
    egress_hit="$egress_hit $f"
  fi
done
if [ -z "$egress_hit" ]; then
  pass "no_network_client_invocations_in_consolidate_surfaces"
else
  fail "no_network_client_invocations_in_consolidate_surfaces" "matches in:$egress_hit"
fi

# ===========================================================================
# 10. CROSS-PROVIDER CONSOLIDATION OF A CANDIDATE CAPTURED UNDER THE OTHER
# PROVIDER (exercised only once the codex mirror's memory-remember.sh lands)
# ===========================================================================
echo "--- 10. cross-provider candidate visibility for consolidation ---"

CODEX_REMEMBER="$HERE/../../../codex/plugins/knowledge/scripts/memory-remember.sh"
cpstore=$(bootstrap_store "$TMP/cross_provider_consolidate")
f_cp="$TMP/cross_provider_consolidate_staged.md"
stage_candidate "$f_cp" "sess-cp-claude" "normal" "Cross Provider Consolidation Item" "captured under one provider, consolidated after being listed from the other" project

if [ -f "$CODEX_REMEMBER" ]; then
  echo "  (codex mirror's memory-remember.sh exists -- running the real cross-provider fixture)"
  out=$(bash "$REMEMBER" --store "$cpstore" --staged "$f_cp" 2>&1)
  cpkey=$(printf '%s\n' "$out" | grep '^capture_id: ' | sed 's/^capture_id: //')
  out_codex_list=$(bash "$CODEX_REMEMBER" --store "$cpstore" --list 2>&1); rc=$?
  assert_rc "cross_provider_consolidate_codex_list_exit0" 0 "$rc"
  assert_contains "cross_provider_consolidate_codex_sees_claude_capture" "$out_codex_list" "$cpkey"
else
  echo "  SKIP  cross_provider_consolidate -- codex/plugins/knowledge/scripts/memory-remember.sh not present yet; this fixture will be exercised at the E/F gates once the codex mirror lands."
fi

# ===========================================================================
# 11. APPROVED HASHES: the skill stages every file and records every hash
# before approval. It passes those same hashes to the writer. A hash computed
# at apply time always matches, so it hides a change made after approval.
# ===========================================================================
echo "--- 11. approved hashes bind the apply ---"

# approved_batch <label> -- builds one store and stages a two-item batch before
# approval: item 1 promotes an inbox candidate (CREATE), item 2 is an UPDATE.
# Sets hstore, hkey, h_index, h_index1, h_target, h_candidate, hs (staged dir).
approved_batch() {
  local label="$1" out
  hstore=$(bootstrap_store "$TMP/approved_$label")
  hs="$TMP/approved_staged_$label"
  mkdir -p "$hs"
  seed_alpha_beta_files "$hstore"
  stage_candidate "$hs/candidate.md" "sess-approved-$label" "normal" "ProjectA Queue Limit" "cap the alpha queue" project
  out=$(bash "$REMEMBER" --store "$hstore" --staged "$hs/candidate.md" 2>&1)
  hkey=$(printf '%s\n' "$out" | sed -n 's/^capture_id: //p')
  h_index=$(sha_of "$hstore/MEMORY.md")
  h_target=$(sha_of "$hstore/project_alpha_timeout_fix.md")
  h_candidate=$(sha_of "$hstore/.inbox/$hkey.md")

  write_canonical "$hs/target1.md" project "ProjectA Queue Limit" "cap the alpha queue"
  { cat "$hstore/MEMORY.md"; echo '- [ProjectA Queue Limit](project_queue_limit.md) -- cap the alpha queue'; } > "$hs/index1.md"
  write_canonical "$hs/target2.md" project "ProjectA Alpha Timeout Fix" "doubles the retry timeout for alpha background jobs" 2026-01-01 2026-02-01
  sed 's/-- extends retry timeout for alpha background jobs/-- doubles the retry timeout for alpha background jobs/' "$hs/index1.md" > "$hs/index2.md"
  h_index1=$(sha_of "$hs/index1.md")
}
# apply_item1 / apply_item2 <expect-target> -- only recorded hashes by default.
apply_item1() {
  bash "$WRITER" apply --store "$hstore" --target project_queue_limit.md \
    --staged-target "$hs/target1.md" --staged-index "$hs/index1.md" \
    --expect-target absent --expect-index "$h_index" --candidate "$hkey" --expect-candidate "$h_candidate" 2>&1
}
apply_item2() {
  bash "$WRITER" apply --store "$hstore" --target project_alpha_timeout_fix.md \
    --staged-target "$hs/target2.md" --staged-index "$hs/index2.md" \
    --expect-target "${1:-$h_target}" --expect-index "$h_index1" 2>&1
}

# control: an unchanged batch applies in order with no hash computed after approval.
approved_batch control
out=$(apply_item1); assert_rc "approved_control_item1_exit0" 0 "$?"
out=$(apply_item2); assert_rc "approved_control_item2_chained_index_exit0" 0 "$?"
assert_eq "approved_control_final_index_is_reviewed_index" "$(sha_of "$hs/index2.md")" "$(sha_of "$hstore/MEMORY.md")"
assert_eq "approved_control_final_target_is_reviewed_target" "$(sha_of "$hs/target2.md")" "$(sha_of "$hstore/project_alpha_timeout_fix.md")"
assert_file_absent "approved_control_candidate_consumed" "$hstore/.inbox/$hkey.md"

# the index changes after approval: nothing is written, and item 2 depends on item 1.
approved_batch index
echo '- [ProjectB Other Pane](project_other_pane.md) -- added after approval' >> "$hstore/MEMORY.md"
before=$(tree_hash "$hstore")
out=$(apply_item1); assert_rc "approved_index_change_refused_exit4" 4 "$?"
assert_contains "approved_index_change_message" "$out" "index CAS mismatch"
out=$(apply_item2); assert_rc "approved_index_change_later_item_refused_exit4" 4 "$?"
assert_eq "approved_index_change_no_write" "$before" "$(tree_hash "$hstore")"

# the index changes between two items: item 1 stays, item 2 is not written.
approved_batch between
out=$(apply_item1); assert_rc "approved_between_items_item1_exit0" 0 "$?"
echo '- [ProjectB Other Pane](project_other_pane.md) -- added between items' >> "$hstore/MEMORY.md"
before=$(tree_hash "$hstore")
out=$(apply_item2); assert_rc "approved_between_items_item2_refused_exit4" 4 "$?"
assert_contains "approved_between_items_message" "$out" "index CAS mismatch"
assert_eq "approved_between_items_no_write" "$before" "$(tree_hash "$hstore")"

# the candidate changes after approval.
approved_batch candidate
echo 'Changed after approval.' >> "$hstore/.inbox/$hkey.md"
before=$(tree_hash "$hstore")
out=$(apply_item1); assert_rc "approved_candidate_change_refused_exit4" 4 "$?"
assert_contains "approved_candidate_change_message" "$out" "candidate hash mismatch"
assert_eq "approved_candidate_change_no_write" "$before" "$(tree_hash "$hstore")"

# the target changes after approval. The last two checks repeat the earlier
# procedure, which took a new target hash here, to show what it overwrites.
approved_batch target
out=$(apply_item1); assert_rc "approved_target_change_item1_exit0" 0 "$?"
echo 'Edited by another pane after approval.' >> "$hstore/project_alpha_timeout_fix.md"
before=$(tree_hash "$hstore")
out=$(apply_item2); assert_rc "approved_target_change_refused_exit4" 4 "$?"
assert_contains "approved_target_change_message" "$out" "target CAS mismatch"
assert_eq "approved_target_change_no_write" "$before" "$(tree_hash "$hstore")"
out=$(apply_item2 "$(sha_of "$hstore/project_alpha_timeout_fix.md")"); assert_rc "new_hash_control_hides_the_change_exit0" 0 "$?"
assert_not_contains "new_hash_control_loses_the_other_edit" "$(cat "$hstore/project_alpha_timeout_fix.md")" "Edited by another pane"

# the user declines item 1. The index that item 2 expects and the index that it
# writes both change, so item 2 needs a new approval. The approved pair cannot
# apply. The revised pair gives exactly the approved row and nothing from item 1.
approved_batch subset
cp "$hstore/MEMORY.md" "$hs/reviewed-index.md"
old_expect="$h_index1"; old_staged=$(sha_of "$hs/index2.md")
before=$(tree_hash "$hstore")
out=$(apply_item2); assert_rc "subset_approved_pair_refused_exit4" 4 "$?"
assert_eq "subset_approved_pair_no_write" "$before" "$(tree_hash "$hstore")"
sed 's/-- extends retry timeout for alpha background jobs/-- doubles the retry timeout for alpha background jobs/' "$hs/reviewed-index.md" > "$hs/index2.md"
h_index1="$h_index"; new_staged=$(sha_of "$hs/index2.md")
if [ "$h_index1" != "$old_expect" ] && [ "$new_staged" != "$old_staged" ]; then
  pass "subset_changes_the_expected_and_staged_index"
else
  fail "subset_changes_the_expected_and_staged_index" "a declined item left the hashes of item 2 unchanged"
fi
out=$(apply_item2); assert_rc "subset_revised_pair_exit0" 0 "$?"
assert_eq "subset_final_index_is_revised_index" "$new_staged" "$(sha_of "$hstore/MEMORY.md")"
assert_contains "subset_approved_row_present" "$(cat "$hstore/MEMORY.md")" "- [ProjectA Alpha Timeout Fix](project_alpha_timeout_fix.md) -- doubles the retry timeout for alpha background jobs"
assert_not_contains "subset_declined_row_absent" "$(cat "$hstore/MEMORY.md")" "project_queue_limit.md"
assert_file_present "subset_declined_candidate_pending" "$hstore/.inbox/$hkey.md"

# two items update one file. Each later staged target must start from the one
# before it. The hash chain alone accepts a file that lost the first change.
# two_updates <label> <yes|no> -- "yes" builds the second update on the first.
two_updates() {
  local label="$1" chained="$2" t1 t2 base
  approved_batch "$label"
  base="$hstore/project_alpha_timeout_fix.md"
  t1="$hs/update1.md"; t2="$hs/update2.md"
  { cat "$base"; echo 'First approved addition.'; } > "$t1"
  if [ "$chained" = yes ]; then base="$t1"; fi
  { cat "$base"; echo 'Second approved addition.'; } > "$t2"
  cp "$hstore/MEMORY.md" "$hs/same-index.md"
  bash "$WRITER" apply --store "$hstore" --target project_alpha_timeout_fix.md --staged-target "$t1" \
    --staged-index "$hs/same-index.md" --expect-target "$h_target" --expect-index "$h_index" >/dev/null 2>&1 || return 1
  bash "$WRITER" apply --store "$hstore" --target project_alpha_timeout_fix.md --staged-target "$t2" \
    --staged-index "$hs/same-index.md" --expect-target "$(sha_of "$t1")" --expect-index "$h_index" >/dev/null 2>&1
}
two_updates same_file yes; assert_rc "two_updates_chained_exit0" 0 "$?"
assert_contains "two_updates_chained_keeps_first" "$(cat "$hstore/project_alpha_timeout_fix.md")" "First approved addition."
assert_contains "two_updates_chained_keeps_second" "$(cat "$hstore/project_alpha_timeout_fix.md")" "Second approved addition."
two_updates same_file_control no; assert_rc "two_updates_unchained_control_exit0" 0 "$?"
assert_not_contains "two_updates_unchained_control_loses_first" "$(cat "$hstore/project_alpha_timeout_fix.md")" "First approved addition."

# exit 4 before and after the install. The candidate changes at one writer
# checkpoint: step 3 is before the checks, step 8 is after both files are in place.
# apply_item1_candidate_changes_at <step>
apply_item1_candidate_changes_at() {
  CHANGE_AT="$1" CHANGE_FILE="$hstore/.inbox/$hkey.md" bash -c '
    writer="$1"; shift
    source "$writer"
    _km_maybe_die() { if [ "$1" = "$CHANGE_AT" ]; then echo "Changed during the write." >> "$CHANGE_FILE"; fi; }
    cmd_apply "$@"' _ "$WRITER" --store "$hstore" --target project_queue_limit.md \
    --staged-target "$hs/target1.md" --staged-index "$hs/index1.md" \
    --expect-target absent --expect-index "$h_index" --candidate "$hkey" --expect-candidate "$h_candidate" 2>&1
}
# add_dismissal -- a second, independent candidate that the user agreed to dismiss.
add_dismissal() {
  stage_candidate "$hs/dismiss.md" "sess-dismiss" "normal" "ProjectB Old Note" "obsolete beta note" reference
  dkey=$(bash "$REMEMBER" --store "$hstore" --staged "$hs/dismiss.md" 2>&1 | sed -n 's/^capture_id: //p')
  h_dismiss=$(sha_of "$hstore/.inbox/$dkey.md")
}
apply_dismissal() {
  bash "$WRITER" dismiss --store "$hstore" --candidate "$dkey" --expect-candidate "$h_dismiss" 2>&1
}
approved_batch exit4_none; add_dismissal
out=$(apply_item1_candidate_changes_at none); assert_rc "exit4_control_exit0" 0 "$?"
out=$(apply_dismissal); assert_rc "exit4_control_dismissal_exit0" 0 "$?"

approved_batch exit4_before; add_dismissal
out=$(apply_item1_candidate_changes_at 3); assert_rc "exit4_before_write_exit4" 4 "$?"
assert_contains "exit4_before_write_message" "$out" "candidate hash mismatch"
assert_file_absent "exit4_before_write_target_absent" "$hstore/project_queue_limit.md"
assert_eq "exit4_before_write_index_unchanged" "$h_index" "$(sha_of "$hstore/MEMORY.md")"
assert_file_absent "exit4_before_write_no_journal" "$hstore/.journal"
out=$(apply_dismissal); assert_rc "exit4_before_write_dismissal_exit0" 0 "$?"

approved_batch exit4_after; add_dismissal
out=$(apply_item1_candidate_changes_at 8); assert_rc "exit4_after_install_exit4" 4 "$?"
for phrase in "index CAS mismatch" "target CAS mismatch" "candidate hash mismatch"; do
  assert_not_contains "exit4_after_install_is_not_a_conflict_message: $phrase" "$out" "$phrase"
done
assert_eq "exit4_after_install_target_installed" "$(sha_of "$hs/target1.md")" "$(sha_of "$hstore/project_queue_limit.md")"
assert_eq "exit4_after_install_index_installed" "$h_index1" "$(sha_of "$hstore/MEMORY.md")"
assert_file_present "exit4_after_install_journal_kept" "$hstore/.journal"
out=$(apply_dismissal); assert_rc "exit4_after_install_dismissal_refused_exit4" 4 "$?"
assert_contains "exit4_after_install_dismissal_message" "$out" "pending memory journal"

# a staged file changes after approval. The writer has no flag for this, so it
# accepts the changed file. Only the hash check in SKILL.md step 8 finds it.
approved_batch staged
h_staged=$(sha_of "$hs/target1.md")
assert_eq "approved_staged_control_hash_matches" "$h_staged" "$(sha_of "$hs/target1.md")"
echo 'Changed after approval.' >> "$hs/target1.md"
if [ "$(sha_of "$hs/target1.md")" != "$h_staged" ]; then
  pass "approved_staged_change_found_by_hash_check"
else
  fail "approved_staged_change_found_by_hash_check" "the staged hash did not change"
fi
out=$(apply_item1); assert_rc "approved_staged_change_not_found_by_writer_exit0" 0 "$?"

# The instructions must ask for that procedure. Line wraps do not matter.
consolidate_docs=$(cat "$SKILL_MD" "$HERE"/../skills/consolidate/references/*.md | tr '\n' ' ' | tr -s ' ')
assert_contains "instructions_pass_the_approved_hashes" "$consolidate_docs" "Pass the approved hashes. Never hash the store files again for these flags."
assert_contains "instructions_hash_before_reading" "$consolidate_docs" "Hash each store file before you read it."
assert_contains "instructions_check_staged_files" "$consolidate_docs" "must equal the approved staged hashes"
assert_contains "instructions_subset_needs_approval" "$consolidate_docs" "Wait for approval before you apply these items."
assert_not_contains "instructions_no_subset_exception" "$consolidate_docs" "this needs no second approval"
assert_contains "instructions_chain_target_content" "$consolidate_docs" 'the "before" is the staged target of that item, not the stored file'
assert_contains "instructions_exit4_may_be_installed" "$consolidate_docs" "The item may already be installed. Stop, and run no dismissal."
assert_not_contains "instructions_no_hash_at_apply_time" "$consolidate_docs" "Compute the CAS hashes"
assert_not_contains "instructions_no_index_rebuild_from_current_bytes" "$consolidate_docs" "from the *current* bytes"

# ===========================================================================
# summary
# ===========================================================================
echo ""
echo "=== consolidate tests: $PASS passed, $FAIL failed ==="
if [ "$FAIL" -gt 0 ]; then
  echo "Failures:"
  for f in "${FAILURES[@]}"; do
    echo "  - $f"
  done
  exit 1
fi
exit 0
