#!/usr/bin/env bash
# Compare normalized strict-v1 policy decisions across provider adapters.
set -uo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
CODEX_POLICY="$ROOT_DIR/codex/plugins/session-workspace/scripts/harness-policy.py"
CLAUDE_POLICY="$ROOT_DIR/plugins/session-workspace/scripts/harness-policy.py"
FIXTURE="$ROOT_DIR/codex/plugins/session-workspace/scripts/fixtures/valid/harness-v2.json"
TMPROOT="$(mktemp -d "${TMPDIR:-/tmp}/session-workspace-policy-parity.XXXXXX")"
trap 'rm -rf "$TMPROOT"' EXIT

PASS=0
FAIL=0
FAILURES=()
pass() { PASS=$((PASS + 1)); printf '  PASS  %s\n' "$1"; }
fail() { FAIL=$((FAIL + 1)); FAILURES+=("$1: $2"); printf '  FAIL  %s — %s\n' "$1" "$2"; }

PROJECT="$TMPROOT/project"
mkdir -p "$PROJECT/.agent-workspace" "$PROJECT/component-a/src" "$PROJECT/component-a/safe" \
  "$PROJECT/component-a/src/inside" "$PROJECT/component-a/src/repeat-safe" \
  "$PROJECT/component-b" "$PROJECT/wrap/repeat-child" "$PROJECT/safe/nested" \
  "$TMPROOT/executor-outside"
PROJECT="$(cd "$PROJECT" && pwd -P)"
CONFIG="$PROJECT/.agent-workspace/workspace.json"
cp "$FIXTURE" "$CONFIG"
AUDIT_CONFIG="$PROJECT/.agent-workspace/audit.json"
jq '.harness.mode = "audit"' "$CONFIG" > "$AUDIT_CONFIG"
CHILD="$PROJECT/component-a"
OUTSIDE_SECRET="$TMPROOT/outside-secret.txt"
printf 'outside\n' > "$OUTSIDE_SECRET"
ln -s "$OUTSIDE_SECRET" "$CHILD/escape-link"
ln -s "$OUTSIDE_SECRET" "$CHILD/escape link"
ln -s "$TMPROOT/executor-outside" "$CHILD/src/safe"
ln -s "$CHILD" "$PROJECT/wrap/safe"
ln -s "$TMPROOT/executor-outside" "$CHILD/repeat-safe"
ln -s "$CHILD" "$PROJECT/repeat-child"

MASTER_PANE=harness-sample-master
EXEC_PANE=harness-sample-component-executor
REVIEW_PANE=harness-sample-component-reviewer

payload_bash() { jq -cn --arg command "$1" '{tool_name:"Bash",tool_input:{command:$command}}'; }
payload_edit() { jq -cn --arg path "$1" '{tool_name:"apply_patch",tool_input:{path:$path}}'; }

decision() {
  local policy="$1" role="$2" pane="$3" cwd="$4" config="$5" mode="$6" payload="$7"
  printf '%s' "$payload" | env \
    -u SESSION_CHAT_PANE_NAME -u KNOWLEDGE_PANE_NAME \
    SESSION_WORKSPACE_CONFIG="$config" \
    SESSION_WORKSPACE_PROJECT_ROOT="$PROJECT" \
    SESSION_WORKSPACE_PANE_NAME="$pane" \
    SESSION_WORKSPACE_ROLE="$role" \
    SESSION_WORKSPACE_PANE_CWD="$cwd" \
    SESSION_WORKSPACE_HARNESS_MODE="$mode" \
    CODEX_HOME="$TMPROOT/empty-codex" \
    CLAUDE_CONFIG_DIR="$TMPROOT/empty-claude" \
    python3 "$policy" --decision-json
}

normalize_decision() {
  jq -cS '{
    active: .active,
    mode: (if .active then .mode else "inactive" end),
    role: (if .active then (if (.role // "") == "" then "unknown" else .role end) else "inactive" end),
    decision: (if .decision == "audit" then "deny" else .decision end),
    effective_decision: (
      if has("effective_decision") then .effective_decision
      elif .decision == "audit" then "allow"
      else .decision
      end
    ),
    rule: .rule
  }'
}

compare_case() {
  local label="$1" role="$2" pane="$3" cwd="$4" config="$5" mode="$6" payload="$7" expected_decision="${8:-}"
  local expected_rule="${9:-}" codex claude codex_normalized claude_normalized actual_decision
  codex="$(decision "$CODEX_POLICY" "$role" "$pane" "$cwd" "$config" "$mode" "$payload" 2>&1)"
  claude="$(decision "$CLAUDE_POLICY" "$role" "$pane" "$cwd" "$config" "$mode" "$payload" 2>&1)"
  if ! printf '%s' "$codex" | jq -e . >/dev/null 2>&1; then
    fail "$label" "Codex did not emit JSON: $codex"
  elif ! printf '%s' "$claude" | jq -e . >/dev/null 2>&1; then
    fail "$label" "Claude did not emit JSON: $claude"
  else
    codex_normalized="$(printf '%s' "$codex" | normalize_decision)"
    claude_normalized="$(printf '%s' "$claude" | normalize_decision)"
    actual_decision="$(printf '%s' "$codex_normalized" | jq -r '.decision')"
    if [ "$codex_normalized" != "$claude_normalized" ]; then
      fail "$label" "codex=$codex_normalized claude=$claude_normalized"
    elif [ -n "$expected_decision" ] && [ "$actual_decision" != "$expected_decision" ]; then
      fail "$label" "providers agree on $actual_decision; expected $expected_decision ($codex_normalized)"
    elif [ -n "$expected_rule" ] && [ "$(printf '%s' "$codex_normalized" | jq -r '.rule')" != "$expected_rule" ]; then
      fail "$label" "expected rule $expected_rule ($codex_normalized)"
    else
      pass "$label"
    fi
  fi
}

echo "== normalized cross-provider strict-v1 decisions =="
compare_case "executor edit inside child" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_edit 'src/file.ts')"
compare_case "executor edit traversal" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_edit '../component-b/file.ts')"
compare_case "executor absolute Bash path escape" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'rm /tmp/outside')"
EXEC_WORKDIR_ESCAPE="$(jq -cn --arg workdir "$PROJECT/component-b" '{tool_name:"Bash",tool_input:{command:"pwd",workdir:$workdir}}')"
compare_case "executor tool workdir escape" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$EXEC_WORKDIR_ESCAPE"
compare_case "executor inline interpreter escape" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash "python3 -c 'open(\"/tmp/x\",\"w\")'")"
compare_case "executor cd traversal before sibling mutation" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'cd .. && rm component-b/secret.ts')" deny
compare_case "executor unknown previous cwd transition" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'cd - && rm component-b/secret.ts')" deny
compare_case "executor pushd traversal before sibling mutation" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'pushd .. && rm component-b/secret.ts')" deny
compare_case "executor popd unknown cwd transition" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'popd && rm component-b/secret.ts')" deny
compare_case "executor wrapped cwd transition" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'command cd .. && rm component-b/secret.ts')" deny
compare_case "executor env chdir escape" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'env --chdir=.. rm component-b/secret.ts')" deny
compare_case "executor unresolved variable operand" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'rm "$TARGET"')" deny
compare_case "executor quoted outside path containing spaces" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'rm "/tmp/outside file"')" deny
compare_case "executor bare relative symlink escape" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'cat escape-link')" deny
compare_case "executor bare spaced symlink escape" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'cat "escape link"')" deny
compare_case "executor command-wrapped cd symlink write" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'command cd . && truncate -s 0 escape-link')" deny
compare_case "executor builtin-wrapped cd symlink write" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'builtin cd . && truncate -s 0 escape-link')" deny
compare_case "executor redirection through bare symlink" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'printf x > escape-link')" deny
compare_case "executor output redirection outside cwd" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'printf x > /tmp/session-workspace-outside')" deny
compare_case "executor input redirection outside cwd" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'cat < /tmp/session-workspace-outside')" deny
compare_case "executor append redirection through bare symlink" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'printf x >> escape-link')" deny
compare_case "executor unquoted glob symlink escape" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'cat escape-*')" deny
compare_case "executor attached Git cwd escape" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'git -C.. clean -fd')" deny
compare_case "executor attached make cwd escape" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'make -C.. clean')" deny
compare_case "executor attached env cwd escape" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'env -C.. rm component-b/secret.ts')" deny
compare_case "executor separated env cwd escape" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'env -C .. rm component-b/secret.ts')" deny
compare_case "executor separated long env cwd escape" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'env --chdir .. rm component-b/secret.ts')" deny
compare_case "executor nested env cwd symlink escape" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'env -C src env -C safe truncate -s 0 target')" deny
compare_case "executor nested env cwd inside control" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'env -C src env -C inside pwd')" allow
compare_case "executor repeated separated env cwd options" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'env -C src -C repeat-safe truncate -s 0 target')" deny
compare_case "executor repeated attached env cwd options" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'env -Csrc -Crepeat-safe truncate -s 0 target')" deny
compare_case "executor repeated mixed env cwd options" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'env --chdir src -Crepeat-safe truncate -s 0 target')" deny
compare_case "executor Codex sandbox bypass flag" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'codex --dangerously-bypass-approvals-and-sandbox')" deny
compare_case "executor sudo cwd escape" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'sudo -D .. rm component-b/secret.ts')" deny
compare_case "executor sudo routing bypass" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'sudo -u root tmux send-keys -t peer work')" deny
compare_case "executor doas routing bypass" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'doas -u root tmux send-keys -t peer work')" deny
compare_case "executor su privilege wrapper" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash "su -c 'tmux send-keys -t peer work'")" deny
compare_case "executor runuser privilege wrapper" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'runuser -u root tmux send-keys -t peer work')" deny
compare_case "executor pkexec privilege wrapper" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'pkexec tmux send-keys -t peer work')" deny
compare_case "executor exec argv-zero routing bypass" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'exec -a fake tmux send-keys -t peer work')" deny
compare_case "executor exec login routing bypass" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'exec -l tmux send-keys -t peer work')" deny
compare_case "executor nohup routing bypass" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'nohup -- tmux send-keys -t peer work')" deny
compare_case "executor env split-string routing bypass" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash "env -S 'tmux send-keys -t peer work'")" deny
compare_case "executor env long split-string routing bypass" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash "env --split-string='tmux send-keys -t peer work'")" deny
compare_case "executor env missing unset value" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'env --unset= tmux send-keys -t peer work')" deny
compare_case "executor unsupported command option" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'command -p tmux send-keys -t peer work')" deny
compare_case "executor unsupported builtin option" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'builtin -a tmux send-keys -t peer work')" deny
compare_case "reviewer read-only Git" reviewer "$REVIEW_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'git status --short')"
compare_case "reviewer sibling read escape" reviewer "$REVIEW_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'cat ../component-b/README.md')"
compare_case "reviewer bare parent read escape" reviewer "$REVIEW_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'ls ..')" deny
compare_case "reviewer Git parent cwd escape" reviewer "$REVIEW_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'git -C .. status')" deny
compare_case "reviewer quoted outside path containing spaces" reviewer "$REVIEW_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'cat "/tmp/outside file"')" deny
compare_case "reviewer bare relative symlink escape" reviewer "$REVIEW_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'cat escape-link')" deny
compare_case "reviewer bare spaced symlink escape" reviewer "$REVIEW_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'cat "escape link"')" deny
mkdir -p "$PROJECT/.tmp/messages"
compare_case "reviewer message draft allowed" reviewer "$REVIEW_PANE" "$CHILD" "$CONFIG" enforce "$(payload_edit "$PROJECT/.tmp/messages/drafts/$REVIEW_PANE/review.md")" allow
compare_case "reviewer queue draft denied" reviewer "$REVIEW_PANE" "$CHILD" "$CONFIG" enforce "$(payload_edit "$PROJECT/.tmp/messages/queue/review.md")" deny
compare_case "reviewer context draft denied" reviewer "$REVIEW_PANE" "$CHILD" "$CONFIG" enforce "$(payload_edit "$PROJECT/.tmp/contexts/review.md")" deny
ln -s "$OUTSIDE_SECRET" "$PROJECT/.tmp/messages/escape.md"
compare_case "reviewer draft symlink escape denied" reviewer "$REVIEW_PANE" "$CHILD" "$CONFIG" enforce "$(payload_edit "$PROJECT/.tmp/messages/escape.md")" deny
compare_case "reviewer edit denial" reviewer "$REVIEW_PANE" "$CHILD" "$CONFIG" enforce "$(payload_edit 'src/file.ts')"
compare_case "reviewer unknown mutation" reviewer "$REVIEW_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'touch file')"
compare_case "reviewer Git mutation" reviewer "$REVIEW_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'git config user.email reviewer@example.test')"
compare_case "reviewer Git branch creation" reviewer "$REVIEW_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'git branch reviewer-branch')"
compare_case "reviewer Git remote mutation" reviewer "$REVIEW_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'git remote set-url origin https://example.invalid/repo.git')"
compare_case "reviewer environment wrapper" reviewer "$REVIEW_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash "GIT_PAGER='touch reviewer-file' git log -1")"
compare_case "reviewer sed mutation" reviewer "$REVIEW_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'sed -i s/a/b/ file')"
compare_case "reviewer redirection" reviewer "$REVIEW_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'git status > out')"
# 0.12.11 reviewer exact read forms: bypass classes and controls.
for exact_deny in 'cat ^README.md' 'cat README~b' 'cat README.md --' 'ls -- -' 'PATH=/tmp cat README.md' \
    "'LANG=./cat' cat README.md" '/tmp/cat README.md' 'sed -n r/etc/passwd README.md' 'sed -n wout README.md' \
    'git config --list' 'git grep -f -q -- README.md' 'find -E . -name x' 'find . -samefile README.md' \
    "jq 'include \"x\" {search:\"/tmp\"}; .' README.md" 'python3 -m json.tool README.md' 'head -n5 README.md' \
    'git diff HEAD~1' 'git blame README.md' 'git ls-files -X/etc/passwd' 'git reflog expire'; do
  compare_case "reviewer exact form refuses: $exact_deny" reviewer "$REVIEW_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash "$exact_deny")" deny
done
for exact_allow in "cat 'README~b'" 'LANG=C cat README.md' 'git log --oneline -n 3 | head -n 1' 'cat -- README.md' \
    "sed -n '1,2p' README.md" 'git config --get core.hooksPath' "git diff 'HEAD~1' -- README.md" 'git blame HEAD -- README.md'; do
  compare_case "reviewer exact form allows: $exact_allow" reviewer "$REVIEW_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash "$exact_allow")"
done
compare_case "orchestrator root edit" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$(payload_edit 'AGENTS.md')"
compare_case "orchestrator child edit" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$(payload_edit 'component-a/src/file.ts')"
compare_case "orchestrator child read" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$(payload_bash 'cat component-a/README.md')"
compare_case "orchestrator child mutation" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$(payload_bash 'rm component-a/src/file.ts')"
MASTER_CHILD_WORKDIR="$(jq -cn --arg workdir "$CHILD" '{tool_name:"Bash",tool_input:{command:"pwd",workdir:$workdir}}')"
compare_case "orchestrator tool workdir" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$MASTER_CHILD_WORKDIR"
compare_case "orchestrator attached env child cwd mutation" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$(payload_bash 'env -Ccomponent-a npm test')" deny
compare_case "orchestrator nested env cwd child symlink mutation" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$(payload_bash 'env -C wrap env -C safe npm test')" deny
compare_case "orchestrator nested env root-local read control" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$(payload_bash 'env -C safe env -C nested git status')" allow
compare_case "orchestrator repeated env cwd options landing in child" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$(payload_bash 'env -C wrap -C repeat-child npm test')" deny
compare_case "orchestrator attached Git child cwd mutation" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$(payload_bash 'git -Ccomponent-a clean -fd')" deny
compare_case "orchestrator attached make child cwd mutation" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$(payload_bash 'make -Ccomponent-a clean')" deny
compare_case "orchestrator command-wrapped child cd mutation" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$(payload_bash 'command cd component-a && npm test')" deny
compare_case "orchestrator builtin-wrapped child cd mutation" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$(payload_bash 'builtin cd component-a && npm test')" deny
compare_case "orchestrator command-wrapped child pushd mutation" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$(payload_bash 'command pushd component-a && npm test')" deny
compare_case "orchestrator Git push" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$(payload_bash 'git -C . push origin main')" deny
compare_case "orchestrator env-wrapped Git push" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$(payload_bash 'env git push origin main')" deny
compare_case "orchestrator command-wrapped Git push" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$(payload_bash 'command git push origin main')" deny
compare_case "orchestrator assignment-prefixed Git push" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$(payload_bash 'GIT_CONFIG_NOSYSTEM=1 git push origin main')" deny
compare_case "orchestrator sudo-wrapped Git push" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$(payload_bash 'sudo -u root git push origin main')" deny
compare_case "orchestrator doas-wrapped Git push" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$(payload_bash 'doas -u root git push origin main')" deny
compare_case "orchestrator pkexec-wrapped Git push" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$(payload_bash 'pkexec git push origin main')" deny
compare_case "orchestrator exec argv-zero Git push" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$(payload_bash 'exec -a fake git push origin main')" deny
compare_case "orchestrator exec login Git push" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$(payload_bash 'exec -l git push origin main')" deny
compare_case "orchestrator nohup Git push" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$(payload_bash 'nohup -- git push origin main')" deny
compare_case "orchestrator env split-string Git push" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$(payload_bash "env -S 'git push origin main'")" deny
compare_case "orchestrator env long split-string Git push" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$(payload_bash "env --split-string='git push origin main'")" deny
compare_case "orchestrator time-output Git push" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$(payload_bash '/usr/bin/time -o timing.txt git push origin main')" deny
compare_case "executor direct tmux routing bypass" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash "tmux send-keys -t $REVIEW_PANE work")"
compare_case "forged role" executor "$REVIEW_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'git status')"
compare_case "unknown pane" executor unknown-pane "$CHILD" "$CONFIG" enforce "$(payload_bash 'pwd')"
compare_case "mode drift" executor "$EXEC_PANE" "$CHILD" "$CONFIG" audit "$(payload_bash 'pwd')"
compare_case "migrated audit configuration" reviewer "$REVIEW_PANE" "$CHILD" "$AUDIT_CONFIG" enforce "$(payload_edit 'src/file.ts')" deny reviewer.readonly
compare_case "audit identity drift remains blocked" reviewer "$EXEC_PANE" "$CHILD" "$AUDIT_CONFIG" enforce "$(payload_bash 'pwd')" deny identity.role
compare_case "audit malformed input remains blocked" executor "$EXEC_PANE" "$CHILD" "$AUDIT_CONFIG" enforce '{bad' deny input.json
compare_case "malformed input" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce '{bad'

# gh remote policy must agree even when no filesystem operand names a child.
for gh_read in 'run list' 'run view 123 --log-failed' 'pr list' 'pr view 1' 'pr diff 1' 'pr checks 1' 'workflow list' 'workflow view 1' 'release list' 'release view v1'; do
  compare_case "gh read $gh_read" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$(payload_bash "gh $gh_read -R sample-org/component-a")" allow
done
compare_case "gh repo positional view" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$(payload_bash 'gh repo view sample-org/component-a')" allow
compare_case "gh GET field control" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$(payload_bash 'gh api repositories/123/actions/runs -X GET -F per_page=5')" allow
for gh_method in POST PUT PATCH DELETE HEAD OPTIONS TRACE CONNECT; do
  compare_case "gh remote $gh_method denied" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$(payload_bash "gh api repositories/123/actions/runs -X $gh_method")" deny
done
for gh_bad in 'gh api repositories/123/actions/runs -f per_page=5' 'gh api repos/sample-org/component-a/issues --input body.json' \
  'gh pr merge 1 -R sample-org/component-a' 'gh workflow run 1 -R sample-org/component-a' \
  'gh pr list -R sample-org/component-a | cat' 'gh alias-name -R sample-org/component-a' 'gh pr list -R ./component-a'; do
  compare_case "gh denied $gh_bad" master "$MASTER_PANE" "$PROJECT" "$CONFIG" enforce "$(payload_bash "$gh_bad")" deny
done
compare_case "gh executor mutation unchanged" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'gh api repositories/123/actions/runs -X DELETE')" allow
compare_case "gh executor config containment unchanged" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'GH_CONFIG_DIR=../component-b gh pr list -R sample-org/component-a')" deny
compare_case "gh reviewer unchanged" reviewer "$REVIEW_PANE" "$CHILD" "$CONFIG" enforce "$(payload_bash 'gh pr list -R sample-org/component-a')" deny
compare_case "gh migrated configuration parity" master "$MASTER_PANE" "$PROJECT" "$AUDIT_CONFIG" enforce "$(payload_bash 'gh api repositories/123/actions/runs -X DELETE')" deny

MESSAGES="$PROJECT/.tmp/messages"
mkdir -p "$MESSAGES/queue" "$MESSAGES/archive"
for role in executor reviewer; do
  pane="$EXEC_PANE"
  [ "$role" != reviewer ] || pane="$REVIEW_PANE"
  received="$MESSAGES/1790000000-123-abcdef12-$MASTER_PANE-to-$pane.md"
  sent="$MESSAGES/1790000000-123-abcdef13-$pane-to-$MASTER_PANE.md"
  peer="$MESSAGES/1790000000-123-abcdef14-$MASTER_PANE-to-$MASTER_PANE.md"
  printf 'full task\n' > "$received"
  printf 'reply\n' > "$sent"
  printf 'peer\n' > "$peer"
  chmod 600 "$received" "$sent" "$peer"
  compare_case "$role own received dispatch" "$role" "$pane" "$CHILD" "$CONFIG" enforce "$(payload_bash "cat $received")" allow
  compare_case "$role own sent dispatch" "$role" "$pane" "$CHILD" "$CONFIG" enforce "$(payload_bash "wc -c $sent")" allow
  compare_case "$role unrelated dispatch" "$role" "$pane" "$CHILD" "$CONFIG" enforce "$(payload_bash "cat $peer")" deny
  compare_case "$role message traversal" "$role" "$pane" "$CHILD" "$CONFIG" enforce "$(payload_bash "cat $MESSAGES/../messages/$(basename "$received")")" deny
  compare_case "$role message pipeline" "$role" "$pane" "$CHILD" "$CONFIG" enforce "$(payload_bash "cat $received | head")" deny
  compare_case "$role message store listing" "$role" "$pane" "$CHILD" "$CONFIG" enforce "$(payload_bash "ls $MESSAGES")" deny
  compare_case "$role message queue" "$role" "$pane" "$CHILD" "$CONFIG" enforce "$(payload_bash "cat $MESSAGES/queue/task.md")" deny
  compare_case "$role message edit" "$role" "$pane" "$CHILD" "$CONFIG" enforce "$(payload_edit "$received")" deny
done

PATCH_PAYLOAD="$(jq -cn --arg patch $'*** Begin Patch\n*** Update File: src/file.ts\n@@\n-old\n+new\n*** End Patch' '{tool_name:"apply_patch",tool_input:{patch:$patch}}')"
compare_case "decoded apply_patch path" executor "$EXEC_PANE" "$CHILD" "$CONFIG" enforce "$PATCH_PAYLOAD"

CODEX_INACTIVE="$(printf '%s' "$(payload_bash 'rm -rf /')" | env -u SESSION_WORKSPACE_CONFIG -u SESSION_WORKSPACE_HARNESS_MODE python3 "$CODEX_POLICY" --decision-json 2>&1)"
CLAUDE_INACTIVE="$(printf '%s' "$(payload_bash 'rm -rf /')" | env -u SESSION_WORKSPACE_CONFIG -u SESSION_WORKSPACE_HARNESS_MODE python3 "$CLAUDE_POLICY" --decision-json 2>&1)"
if [ "$(printf '%s' "$CODEX_INACTIVE" | normalize_decision 2>/dev/null)" = "$(printf '%s' "$CLAUDE_INACTIVE" | normalize_decision 2>/dev/null)" ] && \
   printf '%s' "$CODEX_INACTIVE" | jq -e '.active == false and .decision == "allow"' >/dev/null 2>&1; then
  pass "no-env inactive no-op"
else
  fail "no-env inactive no-op" "codex=$CODEX_INACTIVE claude=$CLAUDE_INACTIVE"
fi

echo "== 0.12.11 claimed reviewers and the read-only test mode =="
claim_decision() {
  printf '%s' "$(payload_bash 'rm -rf /')" | env -u TMUX -u TMUX_PANE -u SESSION_WORKSPACE_CONFIG -u SESSION_WORKSPACE_HARNESS_MODE \
    SESSION_WORKSPACE_ROLE=reviewer python3 "$1" --decision-json 2>&1
}
CODEX_CLAIM="$(claim_decision "$CODEX_POLICY")"
CLAUDE_CLAIM="$(claim_decision "$CLAUDE_POLICY")"
if [ "$CODEX_CLAIM" = "$CLAUDE_CLAIM" ] && printf '%s' "$CODEX_CLAIM" | jq -e '.decision == "deny" and .rule == "identity.reviewer"' >/dev/null 2>&1; then
  pass "claimed reviewer without a config is refused identically"
else
  fail "claimed reviewer without a config is refused identically" "codex=$CODEX_CLAIM claude=$CLAUDE_CLAIM"
fi
test_mode_decision() {
  printf '%s' "$3" | env -u SESSION_WORKSPACE_CONFIG python3 "$1" --decision-json --as-role "$2" --as-cwd "$CHILD" 2>&1
}
for test_role in reviewer executor; do
  for test_command in 'cat README.md' 'cat ^README.md' 'cat /etc/hosts' 'touch notes.md' 'git log --oneline -n 1 | head -n 1'; do
    CODEX_TEST="$(test_mode_decision "$CODEX_POLICY" "$test_role" "$(payload_bash "$test_command")")"
    CLAUDE_TEST="$(test_mode_decision "$CLAUDE_POLICY" "$test_role" "$(payload_bash "$test_command")")"
    if [ "$CODEX_TEST" = "$CLAUDE_TEST" ] && printf '%s' "$CODEX_TEST" | jq -e --arg role "$test_role" '.role == $role and .pane == "as-role"' >/dev/null 2>&1; then
      pass "test mode $test_role decides identically: $test_command"
    else
      fail "test mode $test_role decides identically: $test_command" "codex=$CODEX_TEST claude=$CLAUDE_TEST"
    fi
  done
done

echo "== schema 6 peer ownership =="
PEER_CONFIG="$PROJECT/.agent-workspace/peers.json"
cp "$ROOT_DIR/codex/plugins/session-workspace/scripts/fixtures/valid/peers-v6.json" "$PEER_CONFIG"
PEER_STATE="$PROJECT/.test-state"
mkdir -p "$PEER_STATE/session-workspace/sample"
cat > "$PEER_STATE/session-workspace/sample/instances.json" <<'JSON'
{"version":1,"orchestrators":[{"index":2}],"workers":[
  {"checkout":"web","role":"executor","label":"","owner":"sample-master-2","visible":false}]}
JSON
PEER_GUARDS="$(jq -cS '.harness.guards' "$PEER_CONFIG")"
peer_decision() {
  local pane="$1" scope
  shift
  scope="$(jq -cnS --arg name "$pane" '{environment:null,peer:$name}')"
  XDG_STATE_HOME="$PEER_STATE" SESSION_WORKSPACE_GUARDS_JSON="$PEER_GUARDS" SESSION_WORKSPACE_SCOPE_JSON="$scope" \
    compare_case "$1" master "$pane" "$PROJECT" "$PEER_CONFIG" enforce "$(payload_bash "$2")" "$3" "${4:-}"
}
peer_decision sample-master-2 "owner can show its worker" "workspace show sample-web-executor" allow
peer_decision sample-master "peer cannot show another owner's worker" "workspace show sample-web-executor" deny routing.owner
peer_decision sample-master "peer can start a checkout worker" "workspace start --checkout web --role reviewer" allow
peer_decision sample-master "only a user can start an orchestrator copy" "workspace start development-2" deny orchestrator.peer_lifecycle
peer_decision sample-master "peer can list tmux panes" "tmux list-panes" allow
peer_decision sample-master "peer cannot change the tmux layout directly" "tmux select-layout tiled" deny orchestrator.tmux

for policy in "$CODEX_POLICY" "$CLAUDE_POLICY"; do
  if python3 -B "$ROOT_DIR/scripts/test-peer-state-write.py" "$(dirname "$policy")"; then
    pass "peer state and ledger decisions for ${policy#"$ROOT_DIR/"}"
  else
    fail "peer state and ledger decisions for ${policy#"$ROOT_DIR/"}" "decision regression"
  fi
done

printf '\n-----------------------------------------------\n'
printf 'session-workspace policy parity: %d passed, %d failed\n' "$PASS" "$FAIL"
if [ "$FAIL" -gt 0 ]; then
  printf '\nFailures:\n'
  for item in "${FAILURES[@]}"; do printf '  - %s\n' "$item"; done
  exit 1
fi
