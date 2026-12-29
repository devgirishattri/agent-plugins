#!/usr/bin/env bash
# test-docs-create.sh — contract test: the validation scripts operate on ANY
# doc parent directory (project root, docs/, or a module-adjacent dir), not a
# hard-coded docs/. Proves the "run validators once per unique parent" contract.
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
# KNOWLEDGE_DOCS_TEST_CLAUDE_VALIDATE_LINKS selects another validate-links.sh,
# for example an original copy from `git show`, to run the same assertions.
VALIDATE_LINKS="${KNOWLEDGE_DOCS_TEST_CLAUDE_VALIDATE_LINKS:-$HERE/validate-links.sh}"
TMP=$(mktemp -d)
PASS=0; FAIL=0; FAILURES=()
pass() { PASS=$((PASS + 1)); echo "  PASS  $1"; }
fail() { FAIL=$((FAIL + 1)); FAILURES+=("$1: $2"); echo "  FAIL  $1 — $2"; }
cleanup() { rm -rf "$TMP"; }
trap cleanup EXIT

echo "=== docs-create contract tests ==="

# A module-adjacent docs location — deliberately NOT named docs/.
MOD="$TMP/src/api"
mkdir -p "$MOD"

# 1: check-todos accepts an arbitrary dir and passes on a clean doc
printf '# API\nSee [other](other.md).\n' > "$MOD/README.md"
printf '# Other\n' > "$MOD/other.md"
if bash "$HERE/check-todos.sh" "$MOD" >/dev/null 2>&1; then
  pass "check_todos_accepts_module_dir_clean"
else
  fail "check_todos_accepts_module_dir_clean" "clean module dir was flagged"
fi

# 2: check-todos DETECTS an embedded marker in the module dir
printf '# API\nTODO: finish this section\n' > "$MOD/README.md"
if ! bash "$HERE/check-todos.sh" "$MOD" >/dev/null 2>&1; then
  pass "check_todos_detects_in_module_dir"
else
  fail "check_todos_detects_in_module_dir" "embedded TODO not flagged in module dir"
fi

# 3: validate-links DETECTS a broken link in the module dir
printf '# API\nSee [missing](nope.md).\n' > "$MOD/README.md"
if ! bash "$VALIDATE_LINKS" "$MOD" >/dev/null 2>&1; then
  pass "validate_links_detects_in_module_dir"
else
  fail "validate_links_detects_in_module_dir" "broken link not flagged in module dir"
fi

# 4: validate-links passes a valid cross-link in the module dir
printf '# API\nSee [other](other.md).\n' > "$MOD/README.md"
if bash "$VALIDATE_LINKS" "$MOD" >/dev/null 2>&1; then
  pass "validate_links_accepts_module_dir"
else
  fail "validate_links_accepts_module_dir" "valid link in module dir flagged"
fi

# 4a-4f: a markdown link target is a URL, so a space or a literal percent sign
# in a file name is written %20 or %25. validate-links decodes the target
# before it looks for the file, and a BROKEN line names the decoded path.
# enc_docs <case> <link as written> [name of the file that exists in api/]
enc_docs() {
  local d="$TMP/enc/$1/docs"
  mkdir -p "$d/guide" "$d/api"
  printf '# Guide\n\nSee [the item](%s).\n' "$2" > "$d/guide/index.md"
  if [ -n "${3:-}" ]; then printf '# Item\n' > "$d/api/$3"; fi
  printf '%s' "$d"
}
links_valid() {  # <test name> <docs dir>
  local out rc
  out=$(bash "$VALIDATE_LINKS" "$2" 2>&1); rc=$?
  if [ "$rc" -eq 0 ] && [ "$out" = "All doc cross-references valid." ]; then
    pass "$1"
  else
    fail "$1" "rc=$rc out=$out"
  fi
}

d=$(enc_docs pct20 '../api/1.2%20List%20Items.md' '1.2 List Items.md')
links_valid "validate_links_decodes_percent20_space" "$d"

d=$(enc_docs pct25 '../api/100%25%20done.md' '100% done.md')
links_valid "validate_links_decodes_percent25_literal_percent" "$d"

d=$(enc_docs plain '../api/1.2 List Items.md' '1.2 List Items.md')
links_valid "validate_links_accepts_plain_space" "$d"

d=$(enc_docs bare '../api/50%off.md' '50%off.md')
links_valid "validate_links_keeps_bare_percent_literal" "$d"

# Markdown allows spaces between "(" and the link target.
d=$(enc_docs lead ' ../api/item.md' 'item.md')
links_valid "validate_links_ignores_space_before_target" "$d"

# Control: a %20 link to a file that does not exist is still BROKEN, and the
# line shows the link as written and the decoded expected path.
d=$(enc_docs missing '../api/1.2%20Missing%20Item.md')
out=$(bash "$VALIDATE_LINKS" "$d" 2>&1); rc=$?
want="BROKEN: $d/guide/index.md -> ../api/1.2%20Missing%20Item.md (expected at $d/guide/../api/1.2 Missing Item.md)"
if [ "$rc" -eq 1 ] && <<< "$out" grep -qxF "$want"; then
  pass "validate_links_percent20_missing_names_decoded_path"
else
  fail "validate_links_percent20_missing_names_decoded_path" "rc=$rc out=$out"
fi

# 4g: every link on a line is checked, without its #part. Control: the same
# line passes once both files exist. Web links are never looked up.
d="$TMP/several"
mkdir -p "$d"
line='[One](one%20a.md#setup), [Web](https://example.invalid/x.md#top), [Two](two.md) and [Three](three.md)'
printf '%s\n' "$line" > "$d/index.md"
printf '# Three\n' > "$d/three.md"
out=$(bash "$VALIDATE_LINKS" "$d" 2>&1); rc=$?
want="BROKEN: $d/index.md -> one%20a.md (expected at $d/one a.md)
BROKEN: $d/index.md -> two.md (expected at $d/two.md)"
if [ "$rc" -eq 1 ] && [ "$(<<< "$out" grep '^BROKEN')" = "$want" ]; then
  pass "validate_links_checks_every_link_without_its_part"
else
  fail "validate_links_checks_every_link_without_its_part" "rc=$rc out=$out"
fi
printf '# One\n' > "$d/one a.md"
printf '# Two\n' > "$d/two.md"
links_valid "validate_links_accepts_several_links_on_a_line" "$d"

# 4h: spaces, a #part and an http name do not change which file is checked.
# Each row is a link and the missing file it names, if any.
d="$TMP/targets"
mkdir -p "$d"
printf '# OK\n' > "$d/ok.md"
for row in '[Web]( https://example.invalid/guide.md#top)|' '[Local](http-client.md#install)|http-client.md' \
  '[Local](client.md )|client.md' '[Same page](#topic.md)|'; do
  printf '%s [OK](ok.md)\n' "${row%|*}" > "$d/index.md"
  want=""
  if [ -n "${row#*|}" ]; then want="BROKEN: $d/index.md -> ${row#*|} (expected at $d/${row#*|})"; fi
  out=$(bash "$VALIDATE_LINKS" "$d" 2>&1)
  if [ "$(<<< "$out" grep '^BROKEN')" = "$want" ]; then
    pass "validate_links_target ${row%|*}"
  else
    fail "validate_links_target ${row%|*}" "$out"
  fi
done

# 5: check-freshness accepts the dir without erroring (skips cleanly outside git)
if bash "$HERE/check-freshness.sh" "$MOD" 30 >/dev/null 2>&1; then
  pass "check_freshness_accepts_module_dir"
else
  fail "check_freshness_accepts_module_dir" "check-freshness errored on module dir"
fi

# An uncommitted edit makes a doc fresh. Control: the same doc is STALE before
# the edit, so the pass below cannot come from a check that finds nothing.
FRESH="$TMP/fresh-repo"
fresh_git() { git -C "$FRESH" -c user.name=test -c user.email=test@example.invalid -c commit.gpgsign=false -c core.hooksPath=/dev/null "$@"; }
mkdir -p "$FRESH/docs" "$FRESH/src"
printf 'x = 1\n' > "$FRESH/src/app.py"
printf '# Guide\n\nSee `src/app.py`.\n' > "$FRESH/docs/guide.md"
git init -q "$FRESH"
fresh_git add .
GIT_AUTHOR_DATE='2020-01-01T00:00:00' GIT_COMMITTER_DATE='2020-01-01T00:00:00' fresh_git commit -qm old
printf 'x = 2\n' > "$FRESH/src/app.py"
fresh_git commit -qam code
if out=$(cd "$FRESH" && bash "$HERE/check-freshness.sh" docs 30 2>&1); then
  fail "check_freshness_flags_committed_stale_doc" "$out"
else
  pass "check_freshness_flags_committed_stale_doc"
fi
chmod +x "$FRESH/docs/guide.md"
if out=$(cd "$FRESH" && bash "$HERE/check-freshness.sh" docs 30 2>&1); then
  fail "check_freshness_ignores_mode_change" "$out"
else
  pass "check_freshness_ignores_mode_change"
fi
chmod -x "$FRESH/docs/guide.md"
printf '\nUpdated.\n' >> "$FRESH/docs/guide.md"
# Each shim breaks one lookup. The edited doc must then keep its commit date.
mkdir -p "$TMP/no-diff" "$TMP/no-date"
printf '#!/bin/bash\n[ "$1" = diff ] && exit 128\nexec "%s" "$@"\n' "$(command -v git)" > "$TMP/no-diff/git"
printf '#!/bin/bash\n[ "$1" = -r ] && exit 1\nexec "%s" "$@"\n' "$(command -v date)" > "$TMP/no-date/date"
chmod +x "$TMP/no-diff/git" "$TMP/no-date/date"
for broken in no-diff no-date; do
  if out=$(cd "$FRESH" && PATH="$TMP/$broken:$PATH" bash "$HERE/check-freshness.sh" docs 30 2>&1); then
    fail "check_freshness_keeps_commit_date_$broken" "$out"
  else
    pass "check_freshness_keeps_commit_date_$broken"
  fi
done
if out=$(cd "$FRESH" && bash "$HERE/check-freshness.sh" docs 30 2>&1); then
  pass "check_freshness_accepts_uncommitted_edit"
else
  fail "check_freshness_accepts_uncommitted_edit" "$out"
fi

# 6: contract — the user-invocable SKILL mandates an independent review after
# every docs edit (so a direct skill invocation cannot bypass it), with a safe
# no-Agent fallback and a repeat-after-fixes rule.
SKILL="$(cd "$HERE/.." && pwd)/skills/docs-create/SKILL.md"
if grep -q "Independent review" "$SKILL" \
   && grep -q "knowledge:doc-reviewer" "$SKILL" \
   && grep -qi "Fallback" "$SKILL" \
   && grep -qi "Repeat after fixes" "$SKILL"; then
  pass "skill_mandates_independent_review"
else
  fail "skill_mandates_independent_review" "SKILL.md missing the mandatory-review contract"
fi

# --- docs-write.sh: the ONE deliberate Phase A behavior change ------------
# The docs-create workflow must run this reviewer-role preflight FIRST and
# stop on any non-zero exit, before writing or editing any doc.
DW="$HERE/docs-write.sh"

# 7: usage grammar — anything other than exactly `--repo <path>` is exit 2.
out=$(bash "$DW" 2>&1); rc=$?
if [ "$rc" -eq 2 ]; then pass "docs_write_usage_rejects_no_args"; else fail "docs_write_usage_rejects_no_args" "rc=$rc out=$out"; fi
out=$(bash "$DW" --repo "" 2>&1); rc=$?
if [ "$rc" -eq 2 ]; then pass "docs_write_usage_rejects_empty_value"; else fail "docs_write_usage_rejects_empty_value" "rc=$rc out=$out"; fi
out=$(bash "$DW" --repo "$TMP" extra 2>&1); rc=$?
if [ "$rc" -eq 2 ]; then pass "docs_write_usage_rejects_trailing_token"; else fail "docs_write_usage_rejects_trailing_token" "rc=$rc out=$out"; fi
out=$(bash "$DW" --wrong-flag "$TMP" 2>&1); rc=$?
if [ "$rc" -eq 2 ]; then pass "docs_write_usage_rejects_unknown_flag"; else fail "docs_write_usage_rejects_unknown_flag" "rc=$rc out=$out"; fi

# 8: a *-reviewer pane name refuses with the exact stderr line, exit 6.
out=$(KNOWLEDGE_PANE_NAME="test-reviewer" bash "$DW" --repo "$TMP" 2>&1); rc=$?
if [ "$rc" -eq 6 ] && <<< "$out" grep -qF "reviewer role: docs writes refused"; then
  pass "docs_write_refuses_reviewer_role"
else
  fail "docs_write_refuses_reviewer_role" "rc=$rc out=$out"
fi

# 9: true solo use (no pane-name source, outside tmux) proceeds, exit 0.
out=$(env -u TMUX -u TMUX_PANE -u KNOWLEDGE_PANE_NAME -u SESSION_CHAT_PANE_NAME \
  bash "$DW" --repo "$TMP" 2>&1); rc=$?
if [ "$rc" -eq 0 ] && [ -z "$out" ]; then
  pass "docs_write_solo_outside_tmux_proceeds"
else
  fail "docs_write_solo_outside_tmux_proceeds" "rc=$rc out=$out"
fi

# 10: inside tmux with no resolvable name is an UNRESOLVED FLEET IDENTITY —
# fail closed rather than silently defaulting to executor authority.
out=$(env -u KNOWLEDGE_PANE_NAME -u SESSION_CHAT_PANE_NAME -u TMUX_PANE \
  TMUX="fake-socket,0,0" bash "$DW" --repo "$TMP" 2>&1); rc=$?
if [ "$rc" -eq 6 ] && <<< "$out" grep -qF "unresolved pane identity: set KNOWLEDGE_PANE_NAME"; then
  pass "docs_write_unresolved_fleet_identity_fails_closed"
else
  fail "docs_write_unresolved_fleet_identity_fails_closed" "rc=$rc out=$out"
fi

# 11: SESSION_CHAT_PANE_NAME is consulted when KNOWLEDGE_PANE_NAME is absent.
out=$(env -u KNOWLEDGE_PANE_NAME SESSION_CHAT_PANE_NAME="peer-reviewer" bash "$DW" --repo "$TMP" 2>&1); rc=$?
if [ "$rc" -eq 6 ] && <<< "$out" grep -qF "reviewer role: docs writes refused"; then
  pass "docs_write_falls_back_to_session_chat_pane_name"
else
  fail "docs_write_falls_back_to_session_chat_pane_name" "rc=$rc out=$out"
fi

# 12: KNOWLEDGE_PANE_NAME takes precedence over SESSION_CHAT_PANE_NAME even
# when the latter looks like a reviewer — first non-empty source wins.
out=$(KNOWLEDGE_PANE_NAME="executor-1" SESSION_CHAT_PANE_NAME="peer-reviewer" bash "$DW" --repo "$TMP" 2>&1); rc=$?
if [ "$rc" -eq 0 ] && [ -z "$out" ]; then
  pass "docs_write_knowledge_pane_name_takes_precedence"
else
  fail "docs_write_knowledge_pane_name_takes_precedence" "rc=$rc out=$out"
fi

# 13: the docs-create command and skill both wire the preflight in as step
# one, with a stop-on-non-zero instruction — a direct invocation of either
# cannot silently skip the gate.
CMD="$(cd "$HERE/.." && pwd)/commands/docs-create.md"
if grep -q "docs-write.sh" "$CMD" && grep -qi "stop" "$CMD" \
   && grep -q "docs-write.sh" "$SKILL" && grep -q "Reviewer-role preflight" "$SKILL" \
   && grep -q "run first" "$SKILL"; then
  pass "docs_create_wires_preflight_first"
else
  fail "docs_create_wires_preflight_first" "command or skill missing the preflight wiring"
fi

# 14: the preflight invocation is a single literal trusted-helper segment in
# both surfaces — repo root resolved in a separate step, never via command
# substitution embedded in the helper call.
LITERAL='bash "${CLAUDE_PLUGIN_ROOT}/scripts/docs-write.sh" --repo "<REPO_ROOT>"'
if grep -qF "$LITERAL" "$CMD" && grep -qF "$LITERAL" "$SKILL" \
   && ! grep -F "docs-write.sh" "$CMD" | grep -q '\$(' \
   && ! grep -F "docs-write.sh" "$SKILL" | grep -q '\$('; then
  pass "docs_create_preflight_is_literal_segment"
else
  fail "docs_create_preflight_is_literal_segment" "embedded substitution or non-literal helper call"
fi

echo
echo "=== Results: $PASS passed, $FAIL failed ==="
if [ "$FAIL" -gt 0 ]; then
  for f in "${FAILURES[@]}"; do echo "  - $f"; done
  exit 1
fi
exit 0
