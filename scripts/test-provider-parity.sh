#!/usr/bin/env bash
# Cross-provider smoke test: Claude and Codex scheduler/context scripts must
# operate on the same shared schemas and safety contracts without translation.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# macOS supplies a trailing slash. Exercise that spelling on CI too.
tmp_parent="${TMPDIR:-/tmp/}"
TMP="$(mktemp -d "${tmp_parent%/}/provider-parity-test.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

# These helpers have no provider-specific behavior; keep the reviewed bytes equal.
for helper in session-chat/scripts/own-draft-check.sh \
              session-scheduler/diagnostics/registry.json \
              session-scheduler/scripts/review/evidence.py \
              session-scheduler/scripts/verdict-file.py \
              session-scheduler/scripts/task-contract.py; do
  cmp -s "$ROOT/plugins/$helper" "$ROOT/codex/plugins/$helper" \
    || fail "shared verdict helper differs across providers: $helper"
done

# Provider-specific root syntax is the only difference in the main tour guide.
python3 - "$ROOT" <<'PY'
from pathlib import Path
import sys
root = Path(sys.argv[1])
skill = Path('plugins/session-walkthrough/skills/session-walkthrough/SKILL.md')
claude = (root / skill).read_text().replace('${CLAUDE_PLUGIN_ROOT}', '<PLUGIN_ROOT>')
if claude != (root / 'codex' / skill).read_text():
    sys.exit("walkthrough routing differs between providers")
PY

# The live tour overlay, its example and its reference are shared across providers.
diff -rq "$ROOT/plugins/session-walkthrough/scripts/tour" "$ROOT/codex/plugins/session-walkthrough/scripts/tour" \
  || fail "walkthrough tour overlay differs across providers"
diff -rq "$ROOT/plugins/session-walkthrough/examples" "$ROOT/codex/plugins/session-walkthrough/examples" \
  || fail "walkthrough examples differ across providers"
diff -rq "$ROOT/plugins/session-walkthrough/skills/session-walkthrough/references" \
  "$ROOT/codex/plugins/session-walkthrough/skills/session-walkthrough/references" \
  || fail "walkthrough references differ across providers"
cmp -s "$ROOT/plugins/session-walkthrough/scripts/test-session-walkthrough.sh" \
  "$ROOT/codex/plugins/session-walkthrough/scripts/test-session-walkthrough.sh" \
  || fail "walkthrough suite differs across providers"

# Both providers use the same evidence rules for written answers.
cmp -s "$ROOT/plugins/knowledge/skills/knowledge/references/briefing.md" \
  "$ROOT/codex/plugins/knowledge/skills/knowledge/references/briefing.md" \
  || fail "knowledge briefing differs across providers"

# The knowledge link validator has no provider-specific behavior.
cmp -s "$ROOT/plugins/knowledge/scripts/validate-links.sh" \
  "$ROOT/codex/plugins/knowledge/scripts/validate-links.sh" \
  || fail "knowledge validate-links.sh differs across providers"

# Extract one full creation record; unrelated hex in names is never an ID.
created_task_id() {
  local ids
  ids=$(printf '%s\n' "$1" | sed -nE \
    -e 's/^Created task: ([A-Za-z0-9_-]+)$/\1/p' \
    -e 's/^Created task ([A-Za-z0-9_-]+): .*$/\1/p')
  [[ "$ids" =~ ^task-[0-9]+-[a-f0-9]{8}$ ]] || fail "expected exactly one new-format creation record: $1"
  printf '%s\n' "$ids"
}

for record in 'Created task: task-1700000001-deadbeef' 'Created task task-1700000001-deadbeef: a cafebabe name'; do
  [ "$(created_task_id "$record")" = task-1700000001-deadbeef ] || fail "creation record positive control failed"
done
for record in 'diagnostic deadbeef' 'Created task: deadbeef' $'Created task: task-1700000001-deadbeef\nCreated task: task-1700000002-cafebabe'; do
  if (created_task_id "$record") >/dev/null 2>&1; then
    fail "creation parser accepted an absent, legacy-only or duplicate record"
  fi
done

# Review routing metadata describes one assignment cycle only. Both providers
# must clear every canonical field and every pre-.meta compatibility alias on
# reassignment; leaving even one value can suppress or corrupt the next review.
assert_review_cycle_cleared() {
  local file="$1" label="$2"
  if jq -e '
    [
      .meta.review_prompt_file,
      .meta.review_dispatched_at,
      .meta.review_dispatch_status,
      .meta.review_dispatch_attempt_at,
      .meta.review_last_dispatch_attempt_at,
      .meta.review_dispatch_attempts,
      .meta.review_dispatch_error,
      .review_prompt_file,
      .review_dispatched_at,
      .review_dispatch_status,
      .review_dispatch_attempt_at,
      .review_last_dispatch_attempt_at,
      .review_dispatch_attempts,
      .review_dispatch_error
    ] | all(. == null)
  ' "$file" >/dev/null; then
    return 0
  fi

  echo "Review-cycle residue after $label:" >&2
  jq '{
    canonical_meta: {
      review_prompt_file: .meta.review_prompt_file,
      review_dispatched_at: .meta.review_dispatched_at,
      review_dispatch_status: .meta.review_dispatch_status,
      review_dispatch_attempt_at: .meta.review_dispatch_attempt_at,
      review_last_dispatch_attempt_at: .meta.review_last_dispatch_attempt_at,
      review_dispatch_attempts: .meta.review_dispatch_attempts,
      review_dispatch_error: .meta.review_dispatch_error
    },
    legacy_root: {
      review_prompt_file,
      review_dispatched_at,
      review_dispatch_status,
      review_dispatch_attempt_at,
      review_last_dispatch_attempt_at,
      review_dispatch_attempts,
      review_dispatch_error
    }
  }' "$file" >&2
  fail "$label retained canonical or legacy review-cycle metadata"
}

assert_provider_neutral_packet() {
  local packet="$1" label="$2"
  local scheduler_home_abs context_home_abs
  [ -f "$packet" ] || fail "$label packet missing: $packet"
  scheduler_home_abs=$(cd "$SESSION_SCHEDULER_HOME" && pwd -P)
  context_home_abs=$(cd "$SESSION_CONTEXT_HOME" && pwd -P)
  grep -F "Shared scheduler home (provenance): $scheduler_home_abs" "$packet" >/dev/null \
    || fail "$label packet missing exact canonical scheduler home provenance"
  # Only an EXPLICIT --context NAME attachment references the knowledge store;
  # --context auto packets must not (their handoff lives under the scheduler home).
  if [ "${3:-}" = "explicit" ]; then
    grep -F "Shared context home (provenance): $context_home_abs" "$packet" >/dev/null \
      || fail "$label packet missing exact canonical context home provenance"
  else
    if grep -F "Shared context home (provenance):" "$packet" >/dev/null; then
      fail "$label packet references the knowledge context home without an explicit --context NAME"
    fi
  fi
  grep -F "inherited" "$packet" >/dev/null \
    || fail "$label packet missing inherited-environment guidance"
  grep -F "relaunch" "$packet" >/dev/null \
    || fail "$label packet missing relaunch guidance"
  grep -F "Transport contract:" "$packet" >/dev/null \
    || fail "$label packet missing nested-transport contract"
  grep -F "on the first attempt" "$packet" >/dev/null \
    || fail "$label packet missing first-attempt escalation guidance"
  grep -F "never rerun task-done or task-block" "$packet" >/dev/null \
    || fail "$label packet missing partial-success non-retry guidance"
  if grep -E '^[[:space:]]*export SESSION_(SCHEDULER|CONTEXT)_HOME' "$packet" >/dev/null; then
    fail "$label packet contains an executable export line"
  fi
  if grep -E '(^|[[:space:]])env[[:space:]]+SESSION_(SCHEDULER|CONTEXT)_HOME=' "$packet" >/dev/null \
    || grep -E 'SESSION_(SCHEDULER|CONTEXT)_HOME=[^[:space:]]*[[:space:]]+bash([[:space:]]|$)' "$packet" >/dev/null; then
    fail "$label packet instructs an env/assignment prefix before a helper"
  fi
  grep -F '$session-scheduler:task-done' "$packet" >/dev/null \
    || fail "$label packet missing Codex completion command"
  grep -F '/session-scheduler:task-done' "$packet" >/dev/null \
    || fail "$label packet missing Claude completion command"
  grep -F '$session-scheduler:task-block' "$packet" >/dev/null \
    || fail "$label packet missing Codex block command"
  grep -F '/session-scheduler:task-block' "$packet" >/dev/null \
    || fail "$label packet missing Claude block command"
  if [ "${3:-}" = "explicit" ]; then
    grep -F '$knowledge:context-load' "$packet" >/dev/null \
      || fail "$label packet missing Codex context-load command"
    grep -F '/knowledge:context-load' "$packet" >/dev/null \
      || fail "$label packet missing Claude context-load command"
  else
    if grep -F 'knowledge:context-load' "$packet" >/dev/null; then
      fail "$label packet tells the executor to context-load a scheduler handoff"
    fi
    grep -F "Auto handoff (read it first): $scheduler_home_abs/handoffs/" "$packet" >/dev/null \
      || fail "$label packet missing the absolute scheduler-owned handoff path"
  fi
}

# --context auto handoffs are SCHEDULER-owned: handoffs/<id>/<32-hex>.md under
# the shared scheduler home, recorded as meta.handoff_file/meta.handoff_home,
# 0600, never in the knowledge context store, and never overwritten (each
# assignment adds a file). The body layout is provider-shared.
assert_scheduler_auto_context_consumable() {
  local task_file="$1" label="$2" id handoff home expect_dir nonce mode
  id=$(jq -r '.id' "$task_file")
  handoff=$(jq -r '.meta.handoff_file // empty' "$task_file")
  home=$(jq -r '.meta.handoff_home // empty' "$task_file")
  [ -n "$handoff" ] || fail "$label did not record meta.handoff_file"
  expect_dir="$(cd "$SESSION_SCHEDULER_HOME" && pwd -P)/handoffs"
  [ "$home" = "$expect_dir" ] || fail "$label recorded meta.handoff_home outside the scheduler home: $home"
  [ "$(dirname "$handoff")" = "$expect_dir/$id" ] || fail "$label handoff is not under handoffs/<id>/: $handoff"
  nonce=$(basename "$handoff" .md)
  printf '%s\n' "$nonce" | grep -Eq '^[0-9a-f]{32}$' || fail "$label handoff name is not a 32-hex nonce: $nonce"
  [ -f "$handoff" ] || fail "$label handoff file is missing: $handoff"
  mode=$(stat -c '%a' "$handoff" 2>/dev/null || stat -f '%Lp' "$handoff" 2>/dev/null)
  [ "$mode" = "600" ] || fail "$label handoff mode is $mode, expected 600"
  [ "$(jq -r '.meta.context // "absent"' "$task_file")" = "absent" ] \
    || fail "$label auto assignment set meta.context (knowledge store key)"
  # parity_ctx.md is this gate's own explicit-context fixture; anything else new is a leak.
  [ -z "$(find "$SESSION_CONTEXT_HOME" -maxdepth 1 -name '*.md' ! -name 'parity_ctx.md' -newer "$TMP/.parity-start" 2>/dev/null)" ] \
    || fail "$label wrote into the knowledge context store"
  for line in "# Auto handoff — task $id:" "## Task" "- id: $id" "- status before assignment:" \
              "- shared ledger: $(cd "$SESSION_SCHEDULER_HOME" && pwd -P)" "## Dispatched prompt"; do
    grep -F -- "$line" "$handoff" >/dev/null || fail "$label handoff body missing '$line'"
  done
}

# Spaces and an apostrophe prove both providers record the raw canonical paths
# as provenance without shell-quoting games (packets carry no executable
# export/env lines at all).
export SESSION_SCHEDULER_HOME="$TMP/shared scheduler's ledger"
export SESSION_CONTEXT_HOME="$TMP/shared context's store"
export SESSION_CHAT_ROOT_OVERRIDE="$TMP/session-chat"
mkdir -p "$SESSION_CHAT_ROOT_OVERRIDE/.codex-plugin" "$SESSION_CHAT_ROOT_OVERRIDE/scripts" "$SESSION_CONTEXT_HOME"
: > "$TMP/.parity-start"
printf '{"name":"session-chat","version":"0.17.24"}\n' > "$SESSION_CHAT_ROOT_OVERRIDE/.codex-plugin/plugin.json"

# Synthetic tmux server for the recording transport. The test shell is the
# pane process, so each scheduler invocation follows its real parent chain.
parity_original_path="$PATH"
export PATH="$ROOT/scripts/fixtures/pane-actor:$PATH"
export TEST_PANE_PID="$$" TMUX="parity-fixture" TMUX_PANE="%1"
set_parity_identity() {
  export TEST_PANE_NAME="$1" SESSION_CHAT_PANE_NAME="$1"
}
set_parity_identity parity-orchestrator

printf '%s\n' '#!/usr/bin/env bash' 'if [ "${PARITY_DISPATCH_FAIL:-0}" = "1" ]; then exit 1; fi' \
  'printf "%s\t%s\n" "$1" "$2" >> "${PARITY_DISPATCH_LOG:?}"' \
  'if [ "${PARITY_DISPATCH_QUEUE:-0}" = "1" ]; then printf "Queued dispatch to %s\n" "$1"; fi' \
  > "$SESSION_CHAT_ROOT_OVERRIDE/scripts/dispatch-to-session.sh"
printf '%s\n' '#!/usr/bin/env bash' 'if [ "${PARITY_SEND_FAIL:-0}" = "1" ]; then exit 1; fi' \
  'printf "%s\t%s\n" "$1" "$2" >> "${PARITY_SEND_LOG:?}"' \
  > "$SESSION_CHAT_ROOT_OVERRIDE/scripts/send-message.sh"
printf '%s\n' '#!/usr/bin/env bash' 'printf "%s\n" "$TEST_PANE_NAME"' \
  > "$SESSION_CHAT_ROOT_OVERRIDE/scripts/get-my-name.sh"
chmod +x "$SESSION_CHAT_ROOT_OVERRIDE/scripts/"*.sh
export PARITY_DISPATCH_LOG="$TMP/dispatch.log"
export PARITY_SEND_LOG="$TMP/send.log"
: > "$PARITY_DISPATCH_LOG"
: > "$PARITY_SEND_LOG"

CLAUDE_SCRIPTS="$ROOT/plugins/session-scheduler/scripts"
CODEX_SCRIPTS="$ROOT/codex/plugins/session-scheduler/scripts"

claude_created=$(bash "$CLAUDE_SCRIPTS/task-new.sh" "Claude-created shared task" --workflow shared-claude)
CLAUDE_ID=$(created_task_id "$claude_created")
[ -n "$CLAUDE_ID" ] || fail "could not parse Claude-created task id"
bash "$CODEX_SCRIPTS/task-assign.sh" parity-worker "$CLAUDE_ID" --reviewer parity-reviewer --context auto "Codex assigns Claude task" >/dev/null
CLAUDE_FILE="$SESSION_SCHEDULER_HOME/tasks/$CLAUDE_ID.json"
assert_scheduler_auto_context_consumable "$CLAUDE_FILE" "Codex auto context"
jq -e '.meta.workflow_id == "shared-claude" and .meta.scheduler_home != null and .reviewer == "parity-reviewer"' "$CLAUDE_FILE" >/dev/null \
  || fail "Codex did not preserve canonical schema on Claude-created task"
assert_provider_neutral_packet "$SESSION_SCHEDULER_HOME/prompts/$CLAUDE_ID.md" "Codex assignment"
bash "$CLAUDE_SCRIPTS/task-status.sh" --workflow shared-claude | grep -F "$CLAUDE_ID" >/dev/null \
  || fail "Claude could not filter task after Codex assignment"
bash "$CLAUDE_SCRIPTS/task-review.sh" "$CLAUDE_ID" "cross-provider review" >/dev/null
assert_provider_neutral_packet "$SESSION_SCHEDULER_HOME/prompts/${CLAUDE_ID}-review.md" "Claude review"
CLAUDE_REVIEW_DISPATCHED_AT=$(jq -r '.meta.review_dispatched_at // empty' "$CLAUDE_FILE")
[ -n "$CLAUDE_REVIEW_DISPATCHED_AT" ] || fail "Claude review did not write canonical success metadata"
CLAUDE_REVIEW_HISTORY=$(jq '[.history[] | select(.event == "review")] | length' "$CLAUDE_FILE")
DISPATCHES_BEFORE_CODEX_REENTRY=$(wc -l < "$PARITY_DISPATCH_LOG" | tr -d ' ')
bash "$CODEX_SCRIPTS/task-review.sh" "$CLAUDE_ID" "must not duplicate Claude review" \
  > "$TMP/codex-no-duplicate.out"
DISPATCHES_AFTER_CODEX_REENTRY=$(wc -l < "$PARITY_DISPATCH_LOG" | tr -d ' ')
[ "$DISPATCHES_BEFORE_CODEX_REENTRY" = "$DISPATCHES_AFTER_CODEX_REENTRY" ] \
  || fail "Codex duplicated a Claude-recorded reviewer dispatch"
grep -F 'Not re-dispatching' "$TMP/codex-no-duplicate.out" >/dev/null \
  || fail "Codex did not explain duplicate reviewer suppression"
jq -e --arg at "$CLAUDE_REVIEW_DISPATCHED_AT" --argjson history "$CLAUDE_REVIEW_HISTORY" '
  .meta.review_dispatched_at == $at
  and ([.history[] | select(.event == "review")] | length) == $history
  and ([keys[] | select(startswith("review_"))] | length) == 0
' "$CLAUDE_FILE" >/dev/null || fail "Codex changed Claude canonical review metadata/history"
bash "$CODEX_SCRIPTS/task-done.sh" "$CLAUDE_ID" "approved by Codex" >/dev/null
[ "$(jq -r '.status' "$CLAUDE_FILE")" = "done" ] || fail "Codex could not complete Claude-created task"

codex_created=$(bash "$CODEX_SCRIPTS/task-new.sh" "Codex-created shared task" --workflow shared-codex --reviewer parity-reviewer)
CODEX_ID=$(created_task_id "$codex_created")
[ -n "$CODEX_ID" ] || fail "could not parse Codex-created task id"
bash "$CLAUDE_SCRIPTS/task-assign.sh" parity-worker "$CODEX_ID" --context auto "Claude assigns Codex task" >/dev/null
CODEX_FILE="$SESSION_SCHEDULER_HOME/tasks/$CODEX_ID.json"
assert_scheduler_auto_context_consumable "$CODEX_FILE" "Claude auto context"
jq -e '.meta.workflow_id == "shared-codex" and .meta.scheduler_home != null and .reviewer == "parity-reviewer"' "$CODEX_FILE" >/dev/null \
  || fail "Claude did not preserve canonical schema on Codex-created task"
assert_provider_neutral_packet "$SESSION_SCHEDULER_HOME/prompts/$CODEX_ID.md" "Claude assignment"
bash "$CODEX_SCRIPTS/task-status.sh" --workflow shared-codex | grep -F "$CODEX_ID" >/dev/null \
  || fail "Codex could not filter task after Claude assignment"
PARITY_DISPATCH_FAIL=1 bash "$CODEX_SCRIPTS/task-review.sh" "$CODEX_ID" "original Codex review note" \
  > "$TMP/codex-failed-review.out" 2> "$TMP/codex-failed-review.err"
assert_provider_neutral_packet "$SESSION_SCHEDULER_HOME/prompts/${CODEX_ID}-review.md" "Codex failed review"
jq -e '
  .status == "review"
  and (.meta.review_dispatched_at // "") == ""
  and .meta.review_dispatch_status == "failed"
  and (.meta.review_dispatch_attempt_at // "") != ""
  and .meta.review_dispatch_attempts == 1
  and (.meta.review_dispatch_error | startswith("session-chat dispatch failed"))
  and ([.history[] | select(.event == "review")] | length) == 1
  and ([keys[] | select(startswith("review_"))] | length) == 0
' "$CODEX_FILE" >/dev/null || fail "Codex failure did not produce Claude-compatible retry metadata"
bash "$CLAUDE_SCRIPTS/task-review.sh" "$CODEX_ID" "Claude retries Codex transport" >/dev/null
jq -e '
  .status == "review"
  and (.meta.review_dispatched_at // "") != ""
  and (.meta.review_dispatch_status == "delivered" or .meta.review_dispatch_status == "queued")
  and .meta.review_dispatch_error == null
  and ([.history[] | select(.event == "review")] | length) == 1
' "$CODEX_FILE" >/dev/null || fail "Claude could not retry Codex failure metadata without duplicate history"
assert_provider_neutral_packet "$SESSION_SCHEDULER_HOME/prompts/${CODEX_ID}-review.md" "Claude retry review"

# A new assignment cycle must clear both providers' canonical transport state
# and every legacy root alias so an old success cannot suppress the next review.
bash "$CLAUDE_SCRIPTS/task-block.sh" "$CODEX_ID" "changes requested after retry" >/dev/null
bash "$CODEX_SCRIPTS/task-assign.sh" parity-worker "$CODEX_ID" --context auto \
  "Codex reassigns after Claude review retry" >/dev/null
assert_scheduler_auto_context_consumable "$CODEX_FILE" "Codex reassignment auto context"
[ "$(find "$SESSION_SCHEDULER_HOME/handoffs/$CODEX_ID" -name '*.md' | wc -l | tr -d ' ')" = "2" ] \
  || fail "reassignment did not keep the prior handoff (handoffs are never overwritten)"
jq -e '
  .status == "assigned"
' "$CODEX_FILE" >/dev/null || fail "Codex did not reassign the Claude-reviewed task"
assert_review_cycle_cleared "$CODEX_FILE" "Codex reassignment after Claude review"
PARITY_DISPATCH_QUEUE=1 bash "$CODEX_SCRIPTS/task-review.sh" "$CODEX_ID" \
  "second-cycle queued Codex review" >/dev/null
jq -e '
  .status == "review"
  and .meta.review_dispatch_status == "queued"
  and (.meta.review_dispatched_at // "") != ""
  and .meta.review_dispatch_attempts == 1
  and .meta.review_dispatch_error == null
  and ([.history[] | select(.event == "review")] | length) == 2
' "$CODEX_FILE" >/dev/null || fail "Codex did not classify a successful queued reviewer dispatch"

# Reverse direction: seed all compatibility aliases alongside Codex's
# canonical review metadata, block the cycle, then have Claude reassign it.
# Claude must reset every field just as Codex does above.
jq '
  .review_prompt_file=.meta.review_prompt_file
  | .review_dispatched_at=.meta.review_dispatched_at
  | .review_dispatch_status=.meta.review_dispatch_status
  | .review_dispatch_attempt_at=.meta.review_dispatch_attempt_at
  | .review_last_dispatch_attempt_at=.meta.review_dispatch_attempt_at
  | .review_dispatch_attempts=.meta.review_dispatch_attempts
  | .review_dispatch_error="legacy error must be cleared"
' "$CODEX_FILE" > "$TMP/codex-review-with-legacy.tmp"
mv "$TMP/codex-review-with-legacy.tmp" "$CODEX_FILE"
bash "$CODEX_SCRIPTS/task-block.sh" "$CODEX_ID" "rework before Claude reassignment" >/dev/null
bash "$CLAUDE_SCRIPTS/task-assign.sh" parity-worker "$CODEX_ID" --context auto \
  "Claude reassigns after Codex review metadata" >/dev/null
assert_scheduler_auto_context_consumable "$CODEX_FILE" "Claude reassignment auto context"
jq -e '.status == "assigned"' "$CODEX_FILE" >/dev/null \
  || fail "Claude did not reassign the Codex-reviewed task"
assert_review_cycle_cleared "$CODEX_FILE" "Claude reassignment after Codex review"

# Upgrade-state regression: an explicit canonical null is newer and therefore
# authoritative over stale pre-.meta aliases. Each consumer must retry the
# reviewer hand-off instead of reviving the legacy success timestamp and
# suppressing dispatch. Seed the same valid shared task independently before
# each provider retry so both paths see the exact mixed-version state.
for provider in claude codex; do
  if [ "$provider" = "claude" ]; then
    review_scripts="$CLAUDE_SCRIPTS"
  else
    review_scripts="$CODEX_SCRIPTS"
  fi

  stale_review_at="2025-01-02T03:04:05Z"
  jq --arg stale "$stale_review_at" '
    .status = "review"
    | .meta.review_dispatched_at = null
    | .meta.review_dispatch_status = "failed"
    | .meta.review_dispatch_attempt_at = "2026-07-10T00:00:00Z"
    | .meta.review_last_dispatch_attempt_at = "2026-07-10T00:00:00Z"
    | .meta.review_dispatch_attempts = 1
    | .meta.review_dispatch_error = "canonical retry remains pending"
    | .review_prompt_file = "stale-legacy-review-prompt.md"
    | .review_dispatched_at = $stale
    | .review_dispatch_status = "delivered"
    | .review_dispatch_attempt_at = $stale
    | .review_last_dispatch_attempt_at = $stale
    | .review_dispatch_attempts = 99
    | .review_dispatch_error = "stale legacy state must not suppress retry"
  ' "$CODEX_FILE" > "$TMP/${provider}-canonical-null-upgrade.tmp"
  mv "$TMP/${provider}-canonical-null-upgrade.tmp" "$CODEX_FILE"

  upgrade_history_before=$(jq '[.history[] | select(.event == "review")] | length' "$CODEX_FILE")
  upgrade_dispatches_before=$(wc -l < "$PARITY_DISPATCH_LOG" | tr -d ' ')
  bash "$review_scripts/task-review.sh" "$CODEX_ID" \
    "$provider retries canonical-null upgrade state" \
    > "$TMP/${provider}-canonical-null-retry.out"
  upgrade_dispatches_after=$(wc -l < "$PARITY_DISPATCH_LOG" | tr -d ' ')
  [ "$upgrade_dispatches_after" -eq $((upgrade_dispatches_before + 1)) ] \
    || fail "$provider suppressed a canonical-null retry because of stale legacy metadata"
  jq -e --arg stale "$stale_review_at" --argjson history "$upgrade_history_before" '
    .status == "review"
    and (.meta.review_dispatched_at // "") != ""
    and .meta.review_dispatched_at != $stale
    and (.meta.review_dispatch_status == "delivered" or .meta.review_dispatch_status == "queued")
    and .meta.review_dispatch_error == null
    and ([.history[] | select(.event == "review")] | length) == $history
    and ([keys[] | select(startswith("review_"))] | length) == 0
  ' "$CODEX_FILE" >/dev/null \
    || fail "$provider did not normalize canonical-null upgrade state after retry"
done

# Inverse upgrade state: when the canonical .meta object itself is absent, a
# root-only legacy success timestamp remains authoritative. Both consumers must
# create .meta, suppress a duplicate dispatch, migrate the timestamp/status,
# remove all root aliases, and leave review history untouched.
for provider in claude codex; do
  if [ "$provider" = "claude" ]; then
    review_scripts="$CLAUDE_SCRIPTS"
  else
    review_scripts="$CODEX_SCRIPTS"
  fi

  legacy_success_at="2025-02-03T04:05:06Z"
  jq --arg success "$legacy_success_at" '
    .status = "review"
    | del(.meta)
    | .review_prompt_file = "legacy-success-review-prompt.md"
    | .review_dispatched_at = $success
    | .review_dispatch_status = "delivered"
    | .review_dispatch_attempt_at = $success
    | .review_last_dispatch_attempt_at = $success
    | .review_dispatch_attempts = 7
    | .review_dispatch_error = null
  ' "$CODEX_FILE" > "$TMP/${provider}-legacy-success-upgrade.tmp"
  mv "$TMP/${provider}-legacy-success-upgrade.tmp" "$CODEX_FILE"

  legacy_history_before=$(jq '[.history[] | select(.event == "review")] | length' "$CODEX_FILE")
  legacy_dispatches_before=$(wc -l < "$PARITY_DISPATCH_LOG" | tr -d ' ')
  bash "$review_scripts/task-review.sh" "$CODEX_ID" \
    "$provider suppresses migrated legacy success" \
    > "$TMP/${provider}-legacy-success-suppression.out"
  legacy_dispatches_after=$(wc -l < "$PARITY_DISPATCH_LOG" | tr -d ' ')
  [ "$legacy_dispatches_after" -eq "$legacy_dispatches_before" ] \
    || fail "$provider duplicated a legacy-recorded successful reviewer dispatch"
  grep -F 'Not re-dispatching' "$TMP/${provider}-legacy-success-suppression.out" >/dev/null \
    || fail "$provider did not explain legacy-success duplicate suppression"
  jq -e --arg success "$legacy_success_at" --argjson history "$legacy_history_before" '
    .status == "review"
    and .meta.review_dispatched_at == $success
    and .meta.review_dispatch_status == "delivered"
    and ([.history[] | select(.event == "review")] | length) == $history
    and ([keys[] | select(startswith("review_"))] | length) == 0
  ' "$CODEX_FILE" >/dev/null \
    || fail "$provider did not canonically migrate and clean legacy success metadata"
done

[ "$(grep -c 'parity-reviewer' "$PARITY_DISPATCH_LOG")" -ge 2 ] \
  || fail "reviewer routing did not dispatch across both provider paths"

# Lifecycle acks (done/blocked/review notifications to the assigner) are
# durable on both providers: the primary path is the same file-backed dispatch
# task-assign uses, inline send is only a fallback, and meta.last_ack records
# the outcome. The ack packet body must be byte-identical across providers
# once the provider-specific task id is normalized out.
new_ack_task() {
  # new_ack_task <scripts-dir> — create+assign a task named
  # "Ack parity task" as parity-orchestrator; echo the parsed id.
  local scripts="$1" created id
  created=$(bash "$scripts/task-new.sh" "Ack parity task")
  id=$(created_task_id "$created")
  [ -n "$id" ] || fail "could not parse ack-parity task id from $scripts"
  bash "$scripts/task-assign.sh" parity-worker "$id" "ack parity work" >/dev/null
  printf '%s\n' "$id"
}

# Completion by a distinct worker sends an acknowledgement to the assigner.
for provider in claude codex; do
  if [ "$provider" = "claude" ]; then
    ack_scripts="$CLAUDE_SCRIPTS"
  else
    ack_scripts="$CODEX_SCRIPTS"
  fi

  # Happy path: done-ack goes through durable dispatch, never inline send.
  set_parity_identity parity-orchestrator
  ack_id=$(new_ack_task "$ack_scripts")
  ack_file="$SESSION_SCHEDULER_HOME/prompts/${ack_id}-ack-done.md"
  ack_sends_before=$(wc -l < "$PARITY_SEND_LOG" | tr -d ' ')
  set_parity_identity parity-worker
  bash "$ack_scripts/task-done.sh" "$ack_id" "ack parity note" >/dev/null
  grep -F "parity-orchestrator	$ack_file" "$PARITY_DISPATCH_LOG" >/dev/null \
    || fail "$provider done-ack did not use durable file-backed dispatch"
  ack_sends_after=$(wc -l < "$PARITY_SEND_LOG" | tr -d ' ')
  [ "$ack_sends_after" = "$ack_sends_before" ] \
    || fail "$provider done-ack used inline send despite durable dispatch succeeding"
  [ -f "$ack_file" ] || fail "$provider done-ack packet missing: $ack_file"
  head -1 "$ack_file" | grep -Fx "task $ack_id (Ack parity task) done by parity-worker — ack parity note" >/dev/null \
    || fail "$provider done-ack first line is not canonical"
  grep -F "Claude: /session-scheduler:task-status $ack_id" "$ack_file" >/dev/null \
    || fail "$provider done-ack missing Claude task-status form"
  grep -F "Codex:  \$session-scheduler:task-status $ack_id" "$ack_file" >/dev/null \
    || fail "$provider done-ack missing Codex task-status form"
  jq -e --arg file "$ack_file" '
    .meta.last_ack.event == "done"
    and .meta.last_ack.target == "parity-orchestrator"
    and .meta.last_ack.status == "dispatched"
    and (.meta.last_ack.at // "") != ""
    and .meta.last_ack.file == $file
  ' "$SESSION_SCHEDULER_HOME/tasks/$ack_id.json" >/dev/null \
    || fail "$provider done-ack did not record dispatched meta.last_ack"
  sed "s/$ack_id/NORMALIZED_ID/g" "$ack_file" > "$TMP/${provider}-ack-normalized.md"

  # Failure ladder: dispatch down + send up => inline-fallback recorded.
  set_parity_identity parity-orchestrator
  fb_id=$(new_ack_task "$ack_scripts")
  set_parity_identity parity-worker
  PARITY_DISPATCH_FAIL=1 bash "$ack_scripts/task-block.sh" "$fb_id" "fallback reason" \
    >/dev/null 2> "$TMP/${provider}-ack-fallback.err"
  grep -F "parity-orchestrator	task $fb_id (Ack parity task) BLOCKED by parity-worker: fallback reason" \
    "$PARITY_SEND_LOG" >/dev/null \
    || fail "$provider blocked-ack fallback did not send the canonical inline line"
  jq -e '
    .status == "blocked"
    and .meta.last_ack.event == "blocked"
    and .meta.last_ack.status == "inline-fallback"
  ' "$SESSION_SCHEDULER_HOME/tasks/$fb_id.json" >/dev/null \
    || fail "$provider blocked-ack fallback did not record inline-fallback meta.last_ack"
  grep -F "durable ack dispatch to 'parity-orchestrator' failed; ack delivered inline instead." \
    "$TMP/${provider}-ack-fallback.err" >/dev/null \
    || fail "$provider blocked-ack fallback did not warn about the inline downgrade"

  # Failure ladder: both transports down => transition intact, failed recorded.
  set_parity_identity parity-orchestrator
  ff_id=$(new_ack_task "$ack_scripts")
  set_parity_identity parity-worker
  PARITY_DISPATCH_FAIL=1 PARITY_SEND_FAIL=1 bash "$ack_scripts/task-done.sh" "$ff_id" "total ack failure" \
    >/dev/null 2> "$TMP/${provider}-ack-failed.err" \
    || fail "$provider task-done aborted because both ack transports failed"
  jq -e '
    .status == "done"
    and .meta.last_ack.event == "done"
    and .meta.last_ack.status == "failed"
  ' "$SESSION_SCHEDULER_HOME/tasks/$ff_id.json" >/dev/null \
    || fail "$provider total ack failure did not record failed meta.last_ack (or rolled back the transition)"
done
set_parity_identity parity-orchestrator

diff "$TMP/claude-ack-normalized.md" "$TMP/codex-ack-normalized.md" >/dev/null \
  || fail "done-ack packets are not byte-identical across providers after id normalization"

# Context stores are dedicated private data directories, not arbitrary trees.
# Both providers must reject a misconfigured project-like root before changing
# any modes, and confirmed removal must clean legacy orphan history even when
# the current snapshot has already disappeared.
CLAUDE_CONTEXT_SCRIPTS="$ROOT/plugins/knowledge/scripts"
CODEX_CONTEXT_SCRIPTS="$ROOT/codex/plugins/knowledge/scripts"
cmp -s "$CLAUDE_CONTEXT_SCRIPTS/remove-context.sh" "$CODEX_CONTEXT_SCRIPTS/remove-context.sh" \
  || fail "knowledge remove-context helper differs between providers"
for provider in claude codex; do
  if [ "$provider" = "claude" ]; then
    context_scripts="$CLAUDE_CONTEXT_SCRIPTS"
  else
    context_scripts="$CODEX_CONTEXT_SCRIPTS"
  fi

  wrong_store="$TMP/${provider}-misconfigured-context-root"
  mkdir -p "$wrong_store/src"
  printf 'do not chmod a project tree\n' > "$wrong_store/src/app.txt"
  chmod 755 "$wrong_store" "$wrong_store/src"
  chmod 644 "$wrong_store/src/app.txt"
  if SESSION_CONTEXT_HOME="$wrong_store" bash "$context_scripts/list-contexts.sh" \
    > "$TMP/${provider}-wrong-store.out" 2>&1; then
    fail "$provider context accepted a project-like store with unexpected nested content"
  fi
  [ "$(stat -c '%a' "$wrong_store" 2>/dev/null || stat -f '%Lp' "$wrong_store")" = "755" ] \
    || fail "$provider context changed the misconfigured root mode before rejecting it"
  [ "$(stat -c '%a' "$wrong_store/src" 2>/dev/null || stat -f '%Lp' "$wrong_store/src")" = "755" ] \
    || fail "$provider context recursively changed an unexpected directory"
  [ "$(stat -c '%a' "$wrong_store/src/app.txt" 2>/dev/null || stat -f '%Lp' "$wrong_store/src/app.txt")" = "644" ] \
    || fail "$provider context changed an unexpected project file"

  orphan_store="$TMP/${provider}-orphan-contexts"
  mkdir -p "$orphan_store/.history"
  orphan_history="$orphan_store/.history/orphan.20260710-000000Z.md"
  printf 'private orphan history\n' > "$orphan_history"
  SESSION_CONTEXT_HOME="$orphan_store" \
    bash "$context_scripts/remove-context.sh" orphan --dry-run \
    > "$TMP/${provider}-orphan-preview.out" 2>&1 \
    || fail "$provider context could not preview orphan-only history"
  grep -Fxq "$(cd "$orphan_store" && pwd -P)/.history/orphan.20260710-000000Z.md" \
    "$TMP/${provider}-orphan-preview.out" || fail "$provider preview omitted its orphan path"
  grep -Fxq 'Would delete 1 file(s).' "$TMP/${provider}-orphan-preview.out" \
    || fail "$provider preview count differs from its deletion set"
  [ -f "$orphan_history" ] || fail "$provider preview deleted orphan-only history"
  SESSION_CONTEXT_HOME="$orphan_store" \
    bash "$context_scripts/remove-context.sh" orphan --confirmed \
    > "$TMP/${provider}-orphan-remove.out" 2>&1 \
    || fail "$provider context could not remove orphan-only history"
  [ ! -e "$orphan_history" ] || fail "$provider context left orphan-only history behind"
done

# Reply correlation is transport-owned on both providers: valid ids receive one
# leading marker, repeated exact markers normalize to one, and conflicting or
# malformed ids fail closed instead of falsely resolving another message.
for provider in claude codex; do
  if [ "$provider" = "claude" ]; then
    chat_lib="$ROOT/plugins/session-chat/scripts/lib.sh"
    reply_fn="apply_reply_to"
  else
    chat_lib="$ROOT/codex/plugins/session-chat/scripts/lib.sh"
    reply_fn="correlate_reply"
  fi

  reply_out=$(bash -c 'source "$1"; "$2" "$3" "$4"' _ \
    "$chat_lib" "$reply_fn" deadbeef "reply body") \
    || fail "$provider reply helper rejected a valid id"
  [ "$reply_out" = "[re:deadbeef] reply body" ] \
    || fail "$provider reply helper produced the wrong marker: $reply_out"

  reply_out=$(bash -c 'source "$1"; "$2" "$3" "$4"' _ \
    "$chat_lib" "$reply_fn" deadbeef "[re:deadbeef] [re:deadbeef] reply once") \
    || fail "$provider reply helper rejected repeated exact markers"
  [ "$reply_out" = "[re:deadbeef] reply once" ] \
    || fail "$provider reply helper did not normalize exactly once: $reply_out"

  if bash -c 'source "$1"; "$2" "$3" "$4"' _ \
    "$chat_lib" "$reply_fn" deadbeef "[re:cafebabe] conflict" \
    > "$TMP/${provider}-reply-conflict.out" 2>&1; then
    fail "$provider reply helper accepted a conflicting marker"
  fi
  grep -F "conflicting correlation token" "$TMP/${provider}-reply-conflict.out" >/dev/null \
    || fail "$provider reply helper did not explain the conflicting marker"

  if bash -c 'source "$1"; "$2" "$3" "$4"' _ \
    "$chat_lib" "$reply_fn" NOT_HEX "invalid" \
    > "$TMP/${provider}-reply-invalid.out" 2>&1; then
    fail "$provider reply helper accepted a malformed id"
  fi
done

# --- 0.6.0 contract: shared literals, explicit-context packets, retry notes, no context home ---
# Canonical snapshot-name regex must be byte-identical across all four libs.
regex_lines=$(grep -hoE "(SESSION_SCHEDULER|KNOWLEDGE)_CANONICAL_NAME_REGEX='[^']*'" \
  "$ROOT/plugins/session-scheduler/scripts/lib.sh" "$ROOT/codex/plugins/session-scheduler/scripts/lib.sh" \
  "$ROOT/plugins/knowledge/scripts/lib.sh" "$ROOT/codex/plugins/knowledge/scripts/lib.sh" \
  | sed -E "s/^[A-Z_]+=//" | sort -u)
[ "$(printf '%s\n' "$regex_lines" | wc -l | tr -d ' ')" = "1" ] \
  || fail "canonical-name regex differs across scheduler/knowledge libs: $regex_lines"
# Cross-provider lock exclusion must be REAL, not a shared literal: a lock held
# under one provider's path must block the other provider's mutation (and the
# same call succeeds once released). Both directions.
lock_created=$(bash "$CLAUDE_SCRIPTS/task-new.sh" "lock parity")
LOCK_ID=$(created_task_id "$lock_created")
for provider in claude codex; do
  [ "$provider" = "claude" ] && scripts="$CLAUDE_SCRIPTS" || scripts="$CODEX_SCRIPTS"
  mkdir -p "$SESSION_SCHEDULER_HOME/locks/$LOCK_ID.lock"
  printf '%s\n' "$$" > "$SESSION_SCHEDULER_HOME/locks/$LOCK_ID.lock/pid"
  if SESSION_SCHEDULER_LOCK_TIMEOUT_SECS=1 bash "$scripts/task-block.sh" "$LOCK_ID" "$provider must wait" >/dev/null 2>&1; then
    fail "$provider task-block ignored a live lock held under the shared locks/ path"
  fi
  [ "$(jq -r '.status' "$SESSION_SCHEDULER_HOME/tasks/$LOCK_ID.json")" = "created" ] \
    || fail "$provider mutated a task while its lock was held"
  rm -rf "$SESSION_SCHEDULER_HOME/locks/$LOCK_ID.lock"
  bash "$scripts/task-block.sh" "$LOCK_ID" "$provider proceeds" >/dev/null 2>&1 \
    || fail "$provider task-block failed after the lock was released"
  [ "$(jq -r '.status' "$SESSION_SCHEDULER_HOME/tasks/$LOCK_ID.json")" = "blocked" ] \
    || fail "$provider task-block did not land after the lock was released"
  [ ! -e "$SESSION_SCHEDULER_HOME/locks/$LOCK_ID.lock" ] || fail "$provider left its lock behind"
  bash "$CLAUDE_SCRIPTS/task-assign.sh" parity-worker "$LOCK_ID" "reset for next provider" >/dev/null 2>&1
  jq '.status = "created"' "$SESSION_SCHEDULER_HOME/tasks/$LOCK_ID.json" > "$TMP/lock-reset.json" \
    && mv "$TMP/lock-reset.json" "$SESSION_SCHEDULER_HOME/tasks/$LOCK_ID.json"
done
# A stale lock (dead holder) is reclaimed by either provider.
for provider in claude codex; do
  [ "$provider" = "claude" ] && scripts="$CLAUDE_SCRIPTS" || scripts="$CODEX_SCRIPTS"
  mkdir -p "$SESSION_SCHEDULER_HOME/locks/$LOCK_ID.lock"
  printf '%s\n' "999999" > "$SESSION_SCHEDULER_HOME/locks/$LOCK_ID.lock/pid"
  bash "$scripts/task-block.sh" "$LOCK_ID" "$provider reclaims" >/dev/null 2>&1 \
    || fail "$provider could not reclaim a stale lock"
  [ ! -e "$SESSION_SCHEDULER_HOME/locks/$LOCK_ID.lock" ] || fail "$provider left a reclaimed lock behind"
  jq '.status = "created"' "$SESSION_SCHEDULER_HOME/tasks/$LOCK_ID.json" > "$TMP/lock-reset.json" \
    && mv "$TMP/lock-reset.json" "$SESSION_SCHEDULER_HOME/tasks/$LOCK_ID.json"
done

# Explicit --context NAME still goes through the knowledge store, from either provider.
printf 'shared snapshot\n' > "$SESSION_CONTEXT_HOME/parity_ctx.md"
explicit_created=$(bash "$CLAUDE_SCRIPTS/task-new.sh" "explicit context task")
EXPLICIT_ID=$(created_task_id "$explicit_created")
bash "$CODEX_SCRIPTS/task-assign.sh" parity-worker "$EXPLICIT_ID" --context parity_ctx "Codex explicit context" >/dev/null \
  || fail "Codex could not assign with an explicit context"
assert_provider_neutral_packet "$SESSION_SCHEDULER_HOME/prompts/$EXPLICIT_ID.md" "Codex explicit-context assignment" explicit
[ "$(jq -r '.meta.context' "$SESSION_SCHEDULER_HOME/tasks/$EXPLICIT_ID.json")" = "parity_ctx" ] \
  || fail "Codex explicit context not recorded as meta.context"
bash "$CLAUDE_SCRIPTS/task-assign.sh" parity-worker "$EXPLICIT_ID" --context parity_ctx "Claude explicit context" >/dev/null \
  || fail "Claude could not reassign with an explicit context"
assert_provider_neutral_packet "$SESSION_SCHEDULER_HOME/prompts/$EXPLICIT_ID.md" "Claude explicit-context assignment" explicit
[ "$(jq -r '.meta.handoff_file // "absent"' "$SESSION_SCHEDULER_HOME/tasks/$EXPLICIT_ID.json")" = "absent" ] \
  || fail "explicit context assignment left a handoff key behind"

# --context auto needs NO context home on either provider.
for provider in claude codex; do
  [ "$provider" = "claude" ] && scripts="$CLAUDE_SCRIPTS" || scripts="$CODEX_SCRIPTS"
  nc_created=$(bash "$CLAUDE_SCRIPTS/task-new.sh" "$provider no-context-home task")
  NC_ID=$(created_task_id "$nc_created")
  env -u SESSION_CONTEXT_HOME bash "$scripts/task-assign.sh" parity-worker "$NC_ID" --context auto "$provider auto without context home" >/dev/null \
    || fail "$provider --context auto required SESSION_CONTEXT_HOME"
  assert_scheduler_auto_context_consumable "$SESSION_SCHEDULER_HOME/tasks/$NC_ID.json" "$provider auto without context home"
  env -u SESSION_CONTEXT_HOME bash "$scripts/task-assign.sh" parity-worker "$NC_ID" "$provider plain reassignment" >/dev/null \
    || fail "$provider plain assignment required SESSION_CONTEXT_HOME"
  jq -e '(.meta.handoff_file // null) == null and (.meta.context // null) == null' "$SESSION_SCHEDULER_HOME/tasks/$NC_ID.json" >/dev/null \
    || fail "$provider no-attachment reassignment kept a stale attachment key"
done

# Review retry from the OTHER provider reuses the original note in the packet.
rn_created=$(bash "$CODEX_SCRIPTS/task-new.sh" "retry note parity" --reviewer parity-reviewer)
RN_ID=$(created_task_id "$rn_created")
bash "$CLAUDE_SCRIPTS/task-assign.sh" parity-worker "$RN_ID" "work" >/dev/null
PARITY_DISPATCH_FAIL=1 bash "$CLAUDE_SCRIPTS/task-review.sh" "$RN_ID" "sha-parity-original" >/dev/null 2>&1
bash "$CODEX_SCRIPTS/task-review.sh" "$RN_ID" "codex retry typo" >/dev/null 2>&1 || fail "Codex retry of a Claude review failed"
grep -F "sha-parity-original" "$SESSION_SCHEDULER_HOME/prompts/${RN_ID}-review.md" >/dev/null \
  || fail "Codex retry packet lost the original Claude review note"
if grep -F "codex retry typo" "$SESSION_SCHEDULER_HOME/prompts/${RN_ID}-review.md" >/dev/null; then
  fail "Codex retry packet carries the retry note instead of the original"
fi
rn2_created=$(bash "$CLAUDE_SCRIPTS/task-new.sh" "retry note parity 2" --reviewer parity-reviewer)
RN2_ID=$(created_task_id "$rn2_created")
bash "$CODEX_SCRIPTS/task-assign.sh" parity-worker "$RN2_ID" "work" >/dev/null
PARITY_DISPATCH_FAIL=1 bash "$CODEX_SCRIPTS/task-review.sh" "$RN2_ID" "sha-parity-original-2" >/dev/null 2>&1
bash "$CLAUDE_SCRIPTS/task-review.sh" "$RN2_ID" "claude retry typo" >/dev/null 2>&1 || fail "Claude retry of a Codex review failed"
grep -F "sha-parity-original-2" "$SESSION_SCHEDULER_HOME/prompts/${RN2_ID}-review.md" >/dev/null \
  || fail "Claude retry packet lost the original Codex review note"

# tasks-clean: bare --older-than means DAYS on both providers (a fresh done task survives --older-than 1).
for provider in claude codex; do
  [ "$provider" = "claude" ] && scripts="$CLAUDE_SCRIPTS" || scripts="$CODEX_SCRIPTS"
  bash "$scripts/tasks-clean.sh" --older-than 1 --apply >/dev/null 2>&1 || fail "$provider tasks-clean --older-than 1 failed"
  [ -f "$SESSION_SCHEDULER_HOME/tasks/$CLAUDE_ID.json" ] \
    || fail "$provider tasks-clean treated a bare --older-than integer as something shorter than days"
done

# A doubled slash still has to fail even when it names the same ledger.
if SESSION_SCHEDULER_HOME="$TMP//${SESSION_SCHEDULER_HOME##*/}" \
    bash "$CODEX_SCRIPTS/tasks-clean.sh" --older-than 1 >"$TMP/invalid-store.out" 2>&1; then
  fail "Codex tasks-clean accepted a doubled slash in the store path"
fi
grep -Fq 'invalid scheduler store' "$TMP/invalid-store.out" || fail "unexpected tasks-clean refusal"

export PATH="$parity_original_path"
unset TMUX TMUX_PANE TEST_PANE_NAME TEST_PANE_PID SESSION_CHAT_PANE_NAME
python3 -B "$ROOT/scripts/test-chat-draft-consumption.py" \
  || fail "cross-provider draft consumption regression failed"

python3 -B "$ROOT/scripts/test-chat-envelope.py" || fail "cross-provider envelope regression failed"
python3 -B "$ROOT/scripts/test-scheduler-create.py" || fail "cross-provider creation regression failed"
python3 -B "$ROOT/scripts/test-verdict-events.py" || fail "cross-provider verdict event regression failed"
python3 -B "$ROOT/scripts/test-scheduler-diagnostics.py" || fail "cross-provider scheduler diagnostic regression failed"

echo "cross-provider scheduler, context, reply-correlation, and draft consumption parity tests passed"
