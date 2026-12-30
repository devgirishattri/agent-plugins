#!/usr/bin/env bash
# shellcheck disable=SC2015  # assertions read `CHECK && ok || fail ...`; ok() always
# returns 0, so fail can only run when CHECK itself failed.
# test-session-scheduler.sh — Smoke tests for session-scheduler
# Supported platforms: macOS, Linux
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
SMOKE_TMUX="$(type -P tmux)"
smoke_tmux_dir="$(cd -P -- "$(dirname "$SMOKE_TMUX")" && pwd -P)"
SMOKE_TMUX="$smoke_tmux_dir/${SMOKE_TMUX##*/}"
smoke_base="$(cd -P -- "${TMPDIR:-/tmp}" && pwd -P)"
# macOS limits Unix socket paths to 104 bytes, including the terminator.
if [[ "$smoke_base" = *,* ]] || [ "$(printf '%s' "$smoke_base" | wc -c)" -gt 65 ]; then smoke_base=/tmp; fi
TEST_HOME="$(mktemp -d "$smoke_base/swtmux-scheduler-XXXXXX")"
SMOKE_SOCKET="$TEST_HOME/sock"
SMOKE_PID=""
SMOKE_SOCKET_ID=""

smoke_file_id() {
  stat -c '%d:%i' "$1" 2>/dev/null || stat -f '%d:%i' "$1"
}
SMOKE_HOME_ID="$(smoke_file_id "$TEST_HOME")"

smoke_client() {
  "$SMOKE_TMUX" -f /dev/null -N -S "$SMOKE_SOCKET" "$@"
}

cleanup() {
  local status=$? i
  trap - EXIT
  if [ -L "$TEST_HOME" ] || [ ! -d "$TEST_HOME" ] || [ ! -O "$TEST_HOME" ] ||
     [ "$(smoke_file_id "$TEST_HOME")" != "$SMOKE_HOME_ID" ] || [ -L "$SMOKE_SOCKET" ]; then
    echo "Cannot verify ownership of $TEST_HOME. Keeping the fixture." >&2
    exit 1
  fi
  if [ -n "$SMOKE_PID" ] && kill -0 "$SMOKE_PID" 2>/dev/null; then
    if [ ! -S "$SMOKE_SOCKET" ] || [ "$(smoke_client display-message -p '#{pid}' 2>/dev/null)" != "$SMOKE_PID" ]; then
      echo "Cannot verify the smoke server at $SMOKE_SOCKET. Keeping $TEST_HOME." >&2
      exit 1
    fi
    smoke_client kill-server || true
    for ((i=0; i<60; i++)); do
      kill -0 "$SMOKE_PID" 2>/dev/null || break
      sleep 0.05
    done
    if kill -0 "$SMOKE_PID" 2>/dev/null; then
      echo "The smoke server is still running. Keeping $TEST_HOME." >&2
      exit 1
    fi
    wait "$SMOKE_PID" || status=1
  fi
  if [ -e "$SMOKE_SOCKET" ] && { [ ! -S "$SMOKE_SOCKET" ] || [ -z "$SMOKE_SOCKET_ID" ] ||
       [ "$(smoke_file_id "$SMOKE_SOCKET")" != "$SMOKE_SOCKET_ID" ]; }; then
    echo "Unexpected entry at $SMOKE_SOCKET. Keeping $TEST_HOME." >&2
    exit 1
  fi
  rm -rf "$TEST_HOME"
  exit "$status"
}
trap cleanup EXIT

unset TMUX TMUX_PANE SESSION_CHAT_PANE_NAME
export HOME="$TEST_HOME/home" TMPDIR="$TEST_HOME/tmp" TMUX_TMPDIR="$TEST_HOME/tmp"
export XDG_CONFIG_HOME="$HOME/.config" XDG_DATA_HOME="$HOME/.local/share"
export XDG_CACHE_HOME="$HOME/.cache" XDG_STATE_HOME="$HOME/.local/state"
mkdir -p "$TMPDIR" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$XDG_CACHE_HOME" "$XDG_STATE_HOME" "$TEST_HOME/tmux-bin"
{
  printf '#!/usr/bin/env bash\nreal=%q\nsock=%q\n' "$SMOKE_TMUX" "$SMOKE_SOCKET"
  cat <<'SH'
while [ "$#" -gt 0 ]; do
  case "$1" in
    -N) shift ;;
    -S) [ "${2:-}" = "$sock" ] || exit 2; shift 2 ;;
    -f) [ "${2:-}" = /dev/null ] || exit 2; shift 2 ;;
    -V) [ "$#" -eq 1 ] || exit 2; break ;;
    -*) echo "Unexpected tmux client option: $1" >&2; exit 2 ;;
    *) break ;;
  esac
done
# The legacy transport matrix drives several cat panes from this test process.
# Project only its two actor queries onto that selected fixture pane. The
# ancestry integration below runs inside a pane with this projection disabled.
if [ -n "${SMOKE_DRIVER_PID:-}" ] && [ -n "${TMUX_PANE:-}" ]; then
  case "$*" in
    'list-panes -a -F #{pane_pid} #{pane_id}')
      printf '%s %s\n' "$SMOKE_DRIVER_PID" "$TMUX_PANE"; exit 0 ;;
    "display-message -p -t $TMUX_PANE #{pane_pid} #{@name}")
      name=$("$real" -f /dev/null -N -S "$sock" display-message -p -t "$TMUX_PANE" '#{@name}') || exit 1
      printf '%s %s\n' "$SMOKE_DRIVER_PID" "$name"; exit 0 ;;
  esac
fi
exec "$real" -f /dev/null -N -S "$sock" "$@"
SH
} > "$TEST_HOME/tmux-bin/tmux"
chmod 700 "$TEST_HOME/tmux-bin/tmux"
export PATH="$TEST_HOME/tmux-bin:$PATH"

# Foreground mode keeps the server in the verifier's process group on timeout.
# All following clients use -N, including new-session, so none can replace it.
"$SMOKE_TMUX" -f /dev/null -S "$SMOKE_SOCKET" -D &
SMOKE_PID=$!
for ((i=0; i<100; i++)); do
  if [ -S "$SMOKE_SOCKET" ] && [ "$(smoke_client display-message -p '#{pid}' 2>/dev/null)" = "$SMOKE_PID" ]; then
    break
  fi
  kill -0 "$SMOKE_PID" 2>/dev/null || break
  sleep 0.05
done
if [ ! -S "$SMOKE_SOCKET" ] || [ "$(smoke_client display-message -p '#{pid}' 2>/dev/null)" != "$SMOKE_PID" ]; then
  echo "The smoke server did not start at $SMOKE_SOCKET." >&2
  exit 1
fi
SMOKE_SOCKET_ID="$(smoke_file_id "$SMOKE_SOCKET")"
export SMOKE_DRIVER_PID=$$

SESSION="session-scheduler-test-$$"

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

# Assertions are fail-fast: fail() exits non-zero on the first failure, so
# reaching the summary means every assertion below passed. ok() counts the
# assertions actually exercised, so a suite that quietly stops asserting shows a
# dropped count instead of an unchanged "PASS" line.
ASSERTIONS=0
ok() { ASSERTIONS=$((ASSERTIONS + 1)); }

path_mode() {
  stat -c '%a' "$1" 2>/dev/null || stat -f '%Lp' "$1" 2>/dev/null
}

run_sender() {
  TMUX="$TMUX_ENV" TMUX_PANE="$SENDER" CODEX_HOME="$TEST_HOME" SESSION_SCHEDULER_HOME="$TEST_HOME/scheduler" SESSION_CHAT_ROOT_OVERRIDE="$SESSION_CHAT_ROOT" "$@"
}

run_recipient() {
  TMUX="$TMUX_ENV" TMUX_PANE="$RECIPIENT" CODEX_HOME="$TEST_HOME" SESSION_SCHEDULER_HOME="$TEST_HOME/scheduler" SESSION_CHAT_ROOT_OVERRIDE="$SESSION_CHAT_ROOT" "$@"
}

run_reviewer() {
  TMUX="$TMUX_ENV" TMUX_PANE="$REVIEWER" CODEX_HOME="$TEST_HOME" SESSION_SCHEDULER_HOME="$TEST_HOME/scheduler" SESSION_CHAT_ROOT_OVERRIDE="$SESSION_CHAT_ROOT" "$@"
}

run_without_tmux() {
  TMUX="" TMUX_PANE="" CODEX_HOME="$TEST_HOME" SESSION_SCHEDULER_HOME="$TEST_HOME/scheduler" SESSION_CHAT_ROOT_OVERRIDE="$SESSION_CHAT_ROOT" "$@"
}

SESSION_CHAT_ROOT="${SESSION_CHAT_ROOT_OVERRIDE:-${SESSION_CHAT_PLUGIN_ROOT:-$SCRIPT_DIR/../../session-chat}}"
[ -d "$SESSION_CHAT_ROOT" ] && ok || fail "session-chat test dependency missing: $SESSION_CHAT_ROOT"

# Existing owner-owned ledgers are safely migrated to private modes before any
# operation. Unsafe symlink roots fail closed without writing through them.
LEGACY_SCHEDULER="$TEST_HOME/legacy-scheduler"
mkdir -p "$LEGACY_SCHEDULER/tasks" "$LEGACY_SCHEDULER/prompts"
printf '{"id":"legacy","status":"created"}\n' > "$LEGACY_SCHEDULER/tasks/legacy.json"
printf 'legacy prompt\n' > "$LEGACY_SCHEDULER/prompts/legacy.md"
chmod 755 "$LEGACY_SCHEDULER" "$LEGACY_SCHEDULER/tasks" "$LEGACY_SCHEDULER/prompts"
chmod 644 "$LEGACY_SCHEDULER/tasks/legacy.json" "$LEGACY_SCHEDULER/prompts/legacy.md"
SESSION_SCHEDULER_HOME="$LEGACY_SCHEDULER" bash "$SCRIPT_DIR/task-status.sh" --all >/dev/null
[ "$(path_mode "$LEGACY_SCHEDULER")" = "700" ] && ok || fail "legacy scheduler root was not migrated to mode 700"
[ "$(path_mode "$LEGACY_SCHEDULER/tasks")" = "700" ] && ok || fail "legacy tasks directory was not migrated to mode 700"
[ "$(path_mode "$LEGACY_SCHEDULER/prompts")" = "700" ] && ok || fail "legacy prompts directory was not migrated to mode 700"
[ "$(path_mode "$LEGACY_SCHEDULER/tasks/legacy.json")" = "600" ] && ok || fail "legacy task record was not migrated to mode 600"
[ "$(path_mode "$LEGACY_SCHEDULER/prompts/legacy.md")" = "600" ] && ok || fail "legacy prompt was not migrated to mode 600"

UNSAFE_SCHEDULER_TARGET="$TEST_HOME/unsafe-scheduler-target"
UNSAFE_SCHEDULER_ROOT="$TEST_HOME/unsafe-scheduler-root"
mkdir -p "$UNSAFE_SCHEDULER_TARGET"
ln -s "$UNSAFE_SCHEDULER_TARGET" "$UNSAFE_SCHEDULER_ROOT"
if SESSION_SCHEDULER_HOME="$UNSAFE_SCHEDULER_ROOT" bash "$SCRIPT_DIR/task-status.sh" --all \
  > /dev/null 2> "$TEST_HOME/unsafe-scheduler.err"; then
  fail "scheduler accepted a symlink ledger root"
fi
grep 'Refusing unsafe scheduler root' "$TEST_HOME/unsafe-scheduler.err" >/dev/null \
  && ok || fail "scheduler symlink-root rejection did not explain the unsafe root"
[ ! -e "$UNSAFE_SCHEDULER_TARGET/tasks" ] && ok || fail "scheduler wrote through the rejected symlink root"

UNSAFE_TASK_TREE="$TEST_HOME/unsafe-task-tree"
UNSAFE_TASK_TARGET="$TEST_HOME/unsafe-task-target.json"
mkdir -p "$UNSAFE_TASK_TREE/tasks" "$UNSAFE_TASK_TREE/prompts"
printf '{"id":"outside","status":"created","name":"outside"}\n' > "$UNSAFE_TASK_TARGET"
ln -s "$UNSAFE_TASK_TARGET" "$UNSAFE_TASK_TREE/tasks/linked.json"
if SESSION_SCHEDULER_HOME="$UNSAFE_TASK_TREE" bash "$SCRIPT_DIR/task-status.sh" --all \
  > /dev/null 2> "$TEST_HOME/unsafe-task-tree.err"; then
  fail "scheduler accepted a nested task-record symlink"
fi
grep 'scheduler tree containing a symlink' "$TEST_HOME/unsafe-task-tree.err" >/dev/null \
  && ok || fail "nested task-record symlink rejection did not explain the unsafe tree"

RACE_SCHEDULER="$TEST_HOME/race-scheduler"
scheduler_race_pids=""
for race_i in 1 2 3 4; do
  SESSION_SCHEDULER_HOME="$RACE_SCHEDULER" bash "$SCRIPT_DIR/task-status.sh" --all \
    > "$TEST_HOME/scheduler-race-$race_i.out" &
  scheduler_race_pids="$scheduler_race_pids $!"
done
for race_pid in $scheduler_race_pids; do
  wait "$race_pid" && ok || fail "concurrent scheduler root initialization failed"
done
[ "$(path_mode "$RACE_SCHEDULER")" = "700" ] && ok || fail "concurrently initialized scheduler root is not mode 700"
[ "$(path_mode "$RACE_SCHEDULER/tasks")" = "700" ] && ok || fail "concurrently initialized tasks directory is not mode 700"
[ "$(path_mode "$RACE_SCHEDULER/prompts")" = "700" ] && ok || fail "concurrently initialized prompts directory is not mode 700"

tmux new-session -d -x 220 -y 40 -s "$SESSION" "cat"
tmux split-window -t "$SESSION" "cat" >/dev/null
tmux split-window -t "$SESSION" "cat" >/dev/null
SENDER=$(tmux list-panes -t "$SESSION" -F '#{pane_id}' | sed -n '1p')
RECIPIENT=$(tmux list-panes -t "$SESSION" -F '#{pane_id}' | sed -n '2p')
REVIEWER=$(tmux list-panes -t "$SESSION" -F '#{pane_id}' | sed -n '3p')
tmux set-option -p -t "$SENDER" @name scheduler-orchestrator
tmux set-option -p -t "$RECIPIENT" @name scheduler-executor
tmux set-option -p -t "$REVIEWER" @name scheduler-reviewer
TMUX_ENV=$(tmux display-message -p -t "$SENDER" '#{socket_path},#{pid},0')

# Run every verdict in the real reviewer pane with a sibling TMUX_PANE value.
# Compare each file byte-for-byte before the positive transition.
cat > "$TEST_HOME/actor-probe.sh" <<'SH'
scripts=$1 store=$2 other=$3
(
  set -eu
  unset SMOKE_DRIVER_PID SESSION_CHAT_PANE_NAME
  export SESSION_SCHEDULER_HOME="$store/ledger"
  tmux set-option -p -t "$TMUX_PANE" @name build.review
  export SESSION_CHAT_PANE_NAME=build.review
  for op in done block review; do
    created=$(bash "$scripts/task-new.sh" 'actor check')
    id=$(awk '/^Created task/{sub(/:$/, "", $3); print $3}' <<< "$created")
    file="$SESSION_SCHEDULER_HOME/tasks/$id.json"
    jq '.status="assigned" | .assigner="build.review"' "$file" > "$store/before"
    cp "$store/before" "$file"
    if SESSION_CHAT_PANE_NAME=scheduler-executor TMUX_PANE="$other" bash "$scripts/task-$op.sh" "$id" check 2>"$store/mismatch"; then exit 1; fi
    grep -q SESSION_CHAT_PANE_NAME "$store/mismatch"
    cmp "$store/before" "$file"
    if [ "$op" != block ]; then export SESSION_CHAT_PANE_NAME=build.review; else unset SESSION_CHAT_PANE_NAME; fi
    TMUX_PANE="$other" bash "$scripts/task-$op.sh" "$id" check
    jq -e '.history[-1].actor == "build.review"' "$file" >/dev/null
  done
  tmux set-option -p -t "$TMUX_PANE" @name scheduler-reviewer
) >"$store/result.log" 2>&1
echo "$?" >"$store/result"
exec /bin/cat
SH
mkdir -p "$TEST_HOME/actor-probe"
tmux respawn-pane -k -t "$REVIEWER" bash "$TEST_HOME/actor-probe.sh" "$SCRIPT_DIR" "$TEST_HOME/actor-probe" "$RECIPIENT"
for ((i=0; i<400; i++)); do [ ! -f "$TEST_HOME/actor-probe/result" ] || break; sleep 0.05; done
[ "$(cat "$TEST_HOME/actor-probe/result")" = 0 ] && ok || fail "real pane scheduler verdicts: $(cat "$TEST_HOME/actor-probe/result.log")"

# Deterministic lifecycle-ack transport: dispatch and inline calls are logged
# separately so the tests can prove durable dispatch is the primary path.
ACK_SUCCESS_ROOT="$TEST_HOME/ack-success-stub"
mkdir -p "$ACK_SUCCESS_ROOT/.codex-plugin" "$ACK_SUCCESS_ROOT/scripts"
printf '{"name":"session-chat","version":"0.17.24"}\n' > "$ACK_SUCCESS_ROOT/.codex-plugin/plugin.json"
printf '#!/usr/bin/env bash\nprintf "dispatch:%%s:%%s\\n" "$1" "$2" >> "$ACK_STUB_LOG"\nexit 0\n' \
  > "$ACK_SUCCESS_ROOT/scripts/dispatch-to-session.sh"
printf '#!/usr/bin/env bash\nprintf "send:%%s:%%s\\n" "$1" "$2" >> "$ACK_STUB_LOG"\nexit 0\n' \
  > "$ACK_SUCCESS_ROOT/scripts/send-message.sh"
chmod +x "$ACK_SUCCESS_ROOT/scripts"/*.sh

if AGENT_PLUGINS_TIME_ZONE=Not/AZone run_sender bash "$SCRIPT_DIR/task-new.sh" "Invalid timezone" \
  > "$TEST_HOME/invalid-timezone.out" 2>&1; then
  fail "task-new accepted invalid AGENT_PLUGINS_TIME_ZONE"
fi
grep 'unknown IANA timezone' "$TEST_HOME/invalid-timezone.out" >/dev/null \
  && ok || fail "invalid timezone rejection lacked guidance"

created=$(run_sender bash "$SCRIPT_DIR/task-new.sh" "Smoke task" --meta area=test)
echo "$created" | grep 'Created task' >/dev/null && ok || fail "task-new did not create"
TASK_ID=$(printf '%s\n' "$created" | awk '/^Created task/{print $3}' | sed 's/:$//')
[ -f "$TEST_HOME/scheduler/tasks/$TASK_ID.json" ] && ok || fail "task file missing"
[ "$(jq -r '.created_at' "$TEST_HOME/scheduler/tasks/$TASK_ID.json")" != "" ] \
  && ok || fail "task-new did not record created_at"
expected_offset=$(TZ="${AGENT_PLUGINS_TIME_ZONE:-Asia/Kolkata}" date +%z)
expected_offset="${expected_offset:0:3}:${expected_offset:3:2}"
[[ "$(jq -r '.created_at' "$TEST_HOME/scheduler/tasks/$TASK_ID.json")" == *"$expected_offset" ]] \
  && ok || fail "task-new did not store created_at in the configured timezone"
[ "$(path_mode "$TEST_HOME/scheduler")" = "700" ] && ok || fail "scheduler root is not mode 700"
[ "$(path_mode "$TEST_HOME/scheduler/tasks")" = "700" ] && ok || fail "tasks directory is not mode 700"
[ "$(path_mode "$TEST_HOME/scheduler/prompts")" = "700" ] && ok || fail "prompts directory is not mode 700"
[ "$(path_mode "$TEST_HOME/scheduler/tasks/$TASK_ID.json")" = "600" ] && ok || fail "new task record is not mode 600"
run_sender bash "$SCRIPT_DIR/tasks-clean.sh" --older-than 30d > "$TEST_HOME/clean-fresh.txt"
[ -f "$TEST_HOME/scheduler/tasks/$TASK_ID.json" ] && ok || fail "tasks-clean selected a fresh offset-bearing task"

run_sender bash "$SCRIPT_DIR/task-assign.sh" scheduler-executor "$TASK_ID" "Do the smoke task"
[ "$(path_mode "$TEST_HOME/scheduler/prompts/$TASK_ID.md")" = "600" ] && ok || fail "assignment prompt is not mode 600"
# A cat pane is not a verified composer. Inspect the real durable dispatch
# and check that its wake was blocked without writing anything to the pane.
queued_packet() {
  local pane="$1" name="$2" sender="$3" expected="${4:-}" id packet
  if tmux capture-pane -J -t "$pane" -p -S -200 | grep '[^[:space:]]' >/dev/null; then
    return 1
  fi
  IFS=$'\t' read -r id packet < <(awk -F '\t' -v sender="$sender" '
    $2 == "dispatch" && $3 == sender { id=$1; packet=$6 }
    END { print id "\t" packet }
  ' "$TEST_HOME/messages/queue/$name.tsv")
  [[ "$id" =~ ^[a-f0-9]{16}$ && -f "$packet" ]] || return 1
  [ -z "$expected" ] || [ "$id" = "$expected" ] || return 1
  grep -F $'\tblocked\tUNKNOWN' "$TEST_HOME/messages/deliveries/$id" >/dev/null || return 1
  printf '%s\n' "$packet"
}
ASSIGN_MESSAGE_FILE=$(queued_packet "$RECIPIENT" scheduler-executor scheduler-orchestrator) \
  && ok || fail "assignment dispatch did not queue safely for the executor"
grep "$TASK_ID" "$ASSIGN_MESSAGE_FILE" >/dev/null && ok || fail "assignment dispatch body omitted the task id"
EXPECTED_SCHEDULER_HOME=$(cd "$TEST_HOME/scheduler" && pwd -P)
grep -F "Shared scheduler home (provenance): $EXPECTED_SCHEDULER_HOME" "$ASSIGN_MESSAGE_FILE" >/dev/null \
  && ok || fail "assignment packet missing exact canonical scheduler home provenance"
grep -F 'inherited' "$ASSIGN_MESSAGE_FILE" >/dev/null \
  && ok || fail "assignment packet missing inherited-environment guidance"
grep -F 'relaunch' "$ASSIGN_MESSAGE_FILE" >/dev/null \
  && ok || fail "assignment packet missing relaunch guidance"
grep -F 'Transport contract:' "$ASSIGN_MESSAGE_FILE" >/dev/null \
  && ok || fail "assignment packet missing nested-transport contract"
grep -F 'Use existing grants' "$ASSIGN_MESSAGE_FILE" >/dev/null \
  && ok || fail "assignment packet missing existing grant guidance"
if grep -E '^[[:space:]]*export SESSION_(SCHEDULER|CONTEXT)_HOME' "$ASSIGN_MESSAGE_FILE" >/dev/null; then
  fail "assignment packet contains an executable export line"
fi
if grep -E '(^|[[:space:]])env[[:space:]]+SESSION_(SCHEDULER|CONTEXT)_HOME=' "$ASSIGN_MESSAGE_FILE" >/dev/null \
  || grep -E 'SESSION_(SCHEDULER|CONTEXT)_HOME=[^[:space:]]*[[:space:]]+bash([[:space:]]|$)' "$ASSIGN_MESSAGE_FILE" >/dev/null; then
  fail "assignment packet instructs an env/assignment prefix before a helper"
fi
grep -F '$session-scheduler:task-done' "$ASSIGN_MESSAGE_FILE" >/dev/null \
  && ok || fail "assignment packet missing Codex completion command"
grep -F '/session-scheduler:task-done' "$ASSIGN_MESSAGE_FILE" >/dev/null \
  && ok || fail "assignment packet missing Claude completion command"
grep -F '$session-scheduler:task-review' "$ASSIGN_MESSAGE_FILE" >/dev/null \
  && ok || fail "assignment packet missing Codex review command"
grep -F '/session-scheduler:task-review' "$ASSIGN_MESSAGE_FILE" >/dev/null \
  && ok || fail "assignment packet missing Claude review command"
grep -F '$session-scheduler:task-block' "$ASSIGN_MESSAGE_FILE" >/dev/null \
  && ok || fail "assignment packet missing Codex block command"
grep -F '/session-scheduler:task-block' "$ASSIGN_MESSAGE_FILE" >/dev/null \
  && ok || fail "assignment packet missing Claude block command"
run_sender bash "$SCRIPT_DIR/task-status.sh" "$TASK_ID" | grep 'assigned' >/dev/null && ok || fail "task not assigned"

DONE_ACK_LOG="$TEST_HOME/done-ack.log"
run_recipient env SESSION_CHAT_ROOT_OVERRIDE="$ACK_SUCCESS_ROOT" ACK_STUB_LOG="$DONE_ACK_LOG" \
  bash "$SCRIPT_DIR/task-done.sh" "$TASK_ID" "completed"
run_sender bash "$SCRIPT_DIR/task-status.sh" "$TASK_ID" | grep 'done' >/dev/null && ok || fail "task not done"
DONE_ACK_FILE="$TEST_HOME/scheduler/prompts/$TASK_ID-ack-done.md"
grep -F "dispatch:scheduler-orchestrator:$DONE_ACK_FILE" "$DONE_ACK_LOG" >/dev/null \
  && ok || fail "done ack did not use durable dispatch"
if grep '^send:' "$DONE_ACK_LOG" >/dev/null; then
  fail "done ack used inline send despite successful durable dispatch"
else
  ok
fi
[ -f "$DONE_ACK_FILE" ] && ok || fail "done ack file missing"
[ "$(path_mode "$DONE_ACK_FILE")" = "600" ] && ok || fail "done ack file is not mode 600"
grep -Fx "task $TASK_ID (Smoke task) done by scheduler-executor — completed" "$DONE_ACK_FILE" >/dev/null \
  && ok || fail "done ack canonical first line is wrong"
[ "$(wc -l < "$DONE_ACK_FILE" | tr -d ' ')" = 1 ] && ok || fail "done ack has more than its one line"
jq -e --arg file "$DONE_ACK_FILE" '
  .meta.last_ack.event == "done"
  and .meta.last_ack.target == "scheduler-orchestrator"
  and .meta.last_ack.status == "dispatched"
  and (.meta.last_ack.at // "") != ""
  and .meta.last_ack.file == $file
' "$TEST_HOME/scheduler/tasks/$TASK_ID.json" >/dev/null \
  && ok || fail "done ack metadata is incomplete"

blocked=$(run_sender bash "$SCRIPT_DIR/task-new.sh" "Blocked task")
BLOCK_ID=$(printf '%s\n' "$blocked" | awk '/^Created task/{print $3}' | sed 's/:$//')
run_sender bash "$SCRIPT_DIR/task-assign.sh" scheduler-executor "$BLOCK_ID" "Block this task"
BLOCK_ACK_LOG="$TEST_HOME/blocked-ack.log"
run_recipient env SESSION_CHAT_ROOT_OVERRIDE="$ACK_SUCCESS_ROOT" ACK_STUB_LOG="$BLOCK_ACK_LOG" \
  bash "$SCRIPT_DIR/task-block.sh" "$BLOCK_ID" "blocked reason"
run_sender bash "$SCRIPT_DIR/task-status.sh" "$BLOCK_ID" | grep 'blocked' >/dev/null && ok || fail "task not blocked"
BLOCK_ACK_FILE="$TEST_HOME/scheduler/prompts/$BLOCK_ID-ack-blocked.md"
grep -F "dispatch:scheduler-orchestrator:$BLOCK_ACK_FILE" "$BLOCK_ACK_LOG" >/dev/null \
  && ok || fail "blocked ack did not use durable dispatch"
if grep '^send:' "$BLOCK_ACK_LOG" >/dev/null; then
  fail "blocked ack used inline send despite successful durable dispatch"
else
  ok
fi
grep -Fx "task $BLOCK_ID (Blocked task) BLOCKED by scheduler-executor: blocked reason" "$BLOCK_ACK_FILE" >/dev/null \
  && ok || fail "blocked ack canonical first line is wrong"
jq -e --arg file "$BLOCK_ACK_FILE" '
  .meta.last_ack.event == "blocked"
  and .meta.last_ack.target == "scheduler-orchestrator"
  and .meta.last_ack.status == "dispatched"
  and .meta.last_ack.file == $file
' "$TEST_HOME/scheduler/tasks/$BLOCK_ID.json" >/dev/null \
  && ok || fail "blocked ack metadata is incomplete"

run_sender bash "$SCRIPT_DIR/tasks-clean.sh" --older-than 0s > "$TEST_HOME/clean.txt"
grep 'Dry run only' "$TEST_HOME/clean.txt" >/dev/null && ok || fail "clean dry-run missing"
run_sender bash "$SCRIPT_DIR/tasks-clean.sh" --older-than 0s --status "done" --apply > "$TEST_HOME/clean-apply.txt"
grep 'Summary' "$TEST_HOME/clean-apply.txt" >/dev/null && ok || fail "clean apply missing summary"

# --- tasks-clean must not trust stored absolute prompt_file paths ---
OUTSIDE_PROMPT="$TEST_HOME/outside-sensitive"
MALICIOUS_ID="clean-malicious"
LEGIT_ID="clean-legit"
printf 'do not delete\n' > "$OUTSIDE_PROMPT"
printf 'legit prompt\n' > "$TEST_HOME/scheduler/prompts/$LEGIT_ID.md"
jq -n \
  --arg id "$MALICIOUS_ID" \
  --arg prompt "$OUTSIDE_PROMPT" \
  '{id:$id,name:"Malicious clean task",status:"done",updated_at:"2020-01-01T00:00:00Z",prompt_file:$prompt}' \
  > "$TEST_HOME/scheduler/tasks/$MALICIOUS_ID.json"
jq -n \
  --arg id "$LEGIT_ID" \
  --arg prompt "$TEST_HOME/scheduler/prompts/$LEGIT_ID.md" \
  '{id:$id,name:"Legit clean task",status:"done",updated_at:"2020-01-01T00:00:00Z",prompt_file:$prompt}' \
  > "$TEST_HOME/scheduler/tasks/$LEGIT_ID.json"
run_sender bash "$SCRIPT_DIR/tasks-clean.sh" --older-than 0s --status "done" --apply > "$TEST_HOME/clean-traversal.txt"
[ -f "$OUTSIDE_PROMPT" ] && ok || fail "tasks-clean deleted an outside prompt_file path"
[ ! -f "$TEST_HOME/scheduler/prompts/$LEGIT_ID.md" ] && ok || fail "tasks-clean did not delete a legitimate prompt file"
[ ! -f "$TEST_HOME/scheduler/tasks/$MALICIOUS_ID.json" ] && ok || fail "tasks-clean did not delete malicious task record"
[ ! -f "$TEST_HOME/scheduler/tasks/$LEGIT_ID.json" ] && ok || fail "tasks-clean did not delete legit task record"

run_sender bash "$SCRIPT_DIR/scheduler-doctor.sh" | grep 'session-chat version' >/dev/null && ok || fail "doctor missing session-chat version"
run_sender bash "$SCRIPT_DIR/scheduler-doctor.sh" | grep 'date math: OK' >/dev/null && ok || fail "doctor date math check failed"

# --- Illegal transition rejected (created -> done) ---
illegal=$(run_sender bash "$SCRIPT_DIR/task-new.sh" "Illegal transition task")
ILLEGAL_ID=$(printf '%s\n' "$illegal" | awk '/^Created task/{print $3}' | sed 's/:$//')
if run_sender bash "$SCRIPT_DIR/task-done.sh" "$ILLEGAL_ID" "premature" 2> "$TEST_HOME/illegal.txt"; then
  fail "illegal transition created->done was not rejected"
fi
grep 'Illegal status transition' "$TEST_HOME/illegal.txt" >/dev/null && ok || fail "illegal transition error message missing"
run_sender bash "$SCRIPT_DIR/task-status.sh" "$ILLEGAL_ID" | grep 'created' >/dev/null && ok || fail "status changed despite rejected transition"

# --- Forced transition records 'forced' in history note ---
run_sender bash "$SCRIPT_DIR/task-done.sh" "$ILLEGAL_ID" --force "override" >/dev/null
forced_note=$(jq -r '.history[-1].note' "$TEST_HOME/scheduler/tasks/$ILLEGAL_ID.json")
printf '%s\n' "$forced_note" | grep 'forced' >/dev/null && ok || fail "forced transition did not record 'forced' in note"

# --- Review flow: assign -> review -> done (+ started_at, duration) ---
review=$(run_sender bash "$SCRIPT_DIR/task-new.sh" "Review task")
REVIEW_ID=$(printf '%s\n' "$review" | awk '/^Created task/{print $3}' | sed 's/:$//')
run_sender bash "$SCRIPT_DIR/task-assign.sh" scheduler-executor "$REVIEW_ID" "Do reviewable work"
started=$(jq -r '.started_at // empty' "$TEST_HOME/scheduler/tasks/$REVIEW_ID.json")
[ -n "$started" ] && ok || fail "started_at not stamped on assignment"
REVIEW_ACK_LOG="$TEST_HOME/review-ack.log"
run_recipient env SESSION_CHAT_ROOT_OVERRIDE="$ACK_SUCCESS_ROOT" ACK_STUB_LOG="$REVIEW_ACK_LOG" \
  bash "$SCRIPT_DIR/task-review.sh" "$REVIEW_ID" "commit abc1234"
run_sender bash "$SCRIPT_DIR/task-status.sh" "$REVIEW_ID" | grep 'review' >/dev/null && ok || fail "task not in review"
REVIEW_ACK_FILE="$TEST_HOME/scheduler/prompts/$REVIEW_ID-ack-review.md"
grep -F "dispatch:scheduler-orchestrator:$REVIEW_ACK_FILE" "$REVIEW_ACK_LOG" >/dev/null \
  && ok || fail "review ack did not use durable dispatch"
if grep '^send:' "$REVIEW_ACK_LOG" >/dev/null; then
  fail "review ack used inline send despite successful durable dispatch"
else
  ok
fi
grep -Fx "task $REVIEW_ID (Review task) ready for REVIEW by scheduler-executor: commit abc1234" "$REVIEW_ACK_FILE" >/dev/null \
  && ok || fail "review ack canonical first line is wrong"
jq -e --arg file "$REVIEW_ACK_FILE" '
  .meta.last_ack.event == "review"
  and .meta.last_ack.target == "scheduler-orchestrator"
  and .meta.last_ack.status == "dispatched"
  and .meta.last_ack.file == $file
  and (.meta.review_dispatch_status | not)
' "$TEST_HOME/scheduler/tasks/$REVIEW_ID.json" >/dev/null \
  && ok || fail "review ack metadata is incomplete or collided with reviewer routing"
run_sender bash "$SCRIPT_DIR/task-done.sh" "$REVIEW_ID" "approved"
run_sender bash "$SCRIPT_DIR/task-status.sh" "$REVIEW_ID" | grep 'done' >/dev/null && ok || fail "reviewed task not done"
duration=$(jq -r '.duration_seconds // empty' "$TEST_HOME/scheduler/tasks/$REVIEW_ID.json")
[ -n "$duration" ] && ok || fail "duration_seconds not recorded on done"

# --- depends_on gating ---
dep=$(run_sender bash "$SCRIPT_DIR/task-new.sh" "Dependency task")
DEP_ID=$(printf '%s\n' "$dep" | awk '/^Created task/{print $3}' | sed 's/:$//')
gated=$(run_sender bash "$SCRIPT_DIR/task-new.sh" "Gated task" --depends-on "$DEP_ID")
GATED_ID=$(printf '%s\n' "$gated" | awk '/^Created task/{print $3}' | sed 's/:$//')
if run_sender bash "$SCRIPT_DIR/task-assign.sh" scheduler-executor "$GATED_ID" "Gated work" 2> "$TEST_HOME/gated.txt"; then
  fail "assign with unmet dependency was not refused"
fi
grep 'unmet dependencies' "$TEST_HOME/gated.txt" >/dev/null && ok || fail "unmet dependency error missing"
grep "$DEP_ID" "$TEST_HOME/gated.txt" >/dev/null && ok || fail "unmet dependency error does not name the dep"
run_sender bash "$SCRIPT_DIR/task-assign.sh" scheduler-executor "$DEP_ID" "Dep work"
run_recipient bash "$SCRIPT_DIR/task-done.sh" "$DEP_ID" "dep complete"
run_sender bash "$SCRIPT_DIR/task-assign.sh" scheduler-executor "$GATED_ID" "Gated work" && ok || fail "assign failed after dependency done"

# --- --depends-on rejects nonexistent ids ---
if run_sender bash "$SCRIPT_DIR/task-new.sh" "Bad deps task" --depends-on "no-such-task" 2> "$TEST_HOME/baddep.txt"; then
  fail "task-new accepted nonexistent dependency"
fi
grep 'does not exist' "$TEST_HOME/baddep.txt" >/dev/null && ok || fail "missing-dependency error missing"

# --- eta stored + OVERDUE flag ---
eta=$(run_sender bash "$SCRIPT_DIR/task-new.sh" "Eta task" --stage execute)
ETA_ID=$(printf '%s\n' "$eta" | awk '/^Created task/{print $3}' | sed 's/:$//')
run_sender bash "$SCRIPT_DIR/task-assign.sh" scheduler-executor "$ETA_ID" --eta 5 "Timed work"
eta_at=$(jq -r '.eta_at // empty' "$TEST_HOME/scheduler/tasks/$ETA_ID.json")
[ -n "$eta_at" ] && ok || fail "eta_at not stored"
jq '.eta_at = "2020-01-01T00:00:00Z"' "$TEST_HOME/scheduler/tasks/$ETA_ID.json" > "$TEST_HOME/eta.tmp"
mv "$TEST_HOME/eta.tmp" "$TEST_HOME/scheduler/tasks/$ETA_ID.json"
run_sender bash "$SCRIPT_DIR/task-status.sh" | grep "$ETA_ID" | grep 'OVERDUE' >/dev/null && ok || fail "OVERDUE flag missing"

# --- blocked task with a past eta must NOT show OVERDUE ---
blk=$(run_sender bash "$SCRIPT_DIR/task-new.sh" "Blocked eta task")
BLK_ETA_ID=$(printf '%s\n' "$blk" | awk '/^Created task/{print $3}' | sed 's/:$//')
run_sender bash "$SCRIPT_DIR/task-assign.sh" scheduler-executor "$BLK_ETA_ID" --eta 5 "Timed work"
run_recipient bash "$SCRIPT_DIR/task-block.sh" "$BLK_ETA_ID" "waiting on upstream"
jq '.eta_at = "2020-01-01T00:00:00Z"' "$TEST_HOME/scheduler/tasks/$BLK_ETA_ID.json" > "$TEST_HOME/blk-eta.tmp"
mv "$TEST_HOME/blk-eta.tmp" "$TEST_HOME/scheduler/tasks/$BLK_ETA_ID.json"
[ "$(jq -r '.status' "$TEST_HOME/scheduler/tasks/$BLK_ETA_ID.json")" = "blocked" ] \
  && ok || fail "blocked-eta task not in blocked state"
run_sender bash "$SCRIPT_DIR/task-status.sh" --all | grep "$BLK_ETA_ID" | grep 'OVERDUE' >/dev/null \
  && fail "blocked task incorrectly flagged OVERDUE"

# --- task-board renders groups + totals ---
run_sender bash "$SCRIPT_DIR/task-board.sh" > "$TEST_HOME/board.txt"
grep 'Stage: execute' "$TEST_HOME/board.txt" >/dev/null && ok || fail "board missing stage group"
grep "$ETA_ID" "$TEST_HOME/board.txt" >/dev/null && ok || fail "board missing task row"
grep 'OVERDUE' "$TEST_HOME/board.txt" >/dev/null && ok || fail "board missing OVERDUE flag"
grep -E '[0-9]+ active:' "$TEST_HOME/board.txt" >/dev/null && ok || fail "board missing totals summary"

# --- task-status --by-stage groups output ---
run_sender bash "$SCRIPT_DIR/task-status.sh" --by-stage > "$TEST_HOME/bystage.txt"
grep 'Stage: execute' "$TEST_HOME/bystage.txt" >/dev/null && ok || fail "by-stage missing stage group"
grep "$ETA_ID" "$TEST_HOME/bystage.txt" >/dev/null && ok || fail "by-stage missing task row"
if grep -F '\t' "$TEST_HOME/bystage.txt" >/dev/null; then
  fail "by-stage emitted a literal backslash-t instead of a TSV field separator"
fi
awk -F '\t' -v id="$ETA_ID" '
  index($1, id) { found=1; if (NF == 8 && $7 ~ /OVERDUE/) valid=1 }
  END { if (!found || !valid) exit 1 }
' "$TEST_HOME/bystage.txt" && ok || fail "by-stage row lost its flags column or TSV shape"

# --- --context attach + missing context rejected ---
mkdir -p "$TEST_HOME/contexts"
echo "# shared context for ProjectA" > "$TEST_HOME/contexts/ctx_1.md"
ctx=$(run_sender bash "$SCRIPT_DIR/task-new.sh" "Context task")
CTX_ID=$(printf '%s\n' "$ctx" | awk '/^Created task/{print $3}' | sed 's/:$//')
run_sender env SESSION_CONTEXT_HOME="$TEST_HOME/contexts" bash "$SCRIPT_DIR/task-assign.sh" scheduler-executor "$CTX_ID" --context ctx_1 "Context work"
grep '## Context' "$TEST_HOME/scheduler/prompts/$CTX_ID.md" >/dev/null && ok || fail "prompt missing context section"
EXPECTED_CONTEXT_HOME=$(cd "$TEST_HOME/contexts" && pwd -P)
grep -F "Shared context home (provenance): $EXPECTED_CONTEXT_HOME" "$TEST_HOME/scheduler/prompts/$CTX_ID.md" >/dev/null \
  && ok || fail "context assignment packet missing exact canonical context home provenance"
if grep -E '^[[:space:]]*export SESSION_(SCHEDULER|CONTEXT)_HOME' "$TEST_HOME/scheduler/prompts/$CTX_ID.md" >/dev/null; then
  fail "context assignment packet contains an executable export line"
fi
grep -F '$knowledge:context-load ctx_1' "$TEST_HOME/scheduler/prompts/$CTX_ID.md" >/dev/null \
  && ok || fail "prompt missing Codex context-load form"
grep -F '/knowledge:context-load ctx_1' "$TEST_HOME/scheduler/prompts/$CTX_ID.md" >/dev/null \
  && ok || fail "prompt missing Claude context-load form"
meta_ctx=$(jq -r '.meta.context // empty' "$TEST_HOME/scheduler/tasks/$CTX_ID.json")
[ "$meta_ctx" = "ctx_1" ] && ok || fail "meta.context not recorded"
if run_sender env SESSION_CONTEXT_HOME="$TEST_HOME/contexts" bash "$SCRIPT_DIR/task-assign.sh" scheduler-executor "$CTX_ID" --context no_such_ctx "More work" 2> "$TEST_HOME/ctxmiss.txt"; then
  fail "assign with missing context was not refused"
fi
grep 'not found' "$TEST_HOME/ctxmiss.txt" >/dev/null && ok || fail "missing-context error missing"

# --- explicit context names reject non-canonical forms before side effects ---
INVALID_CTX_OUT="$TEST_HOME/invalid-context.out"
invalid_ctx=$(run_sender bash "$SCRIPT_DIR/task-new.sh" "Invalid context name task")
INVALID_CTX_ID=$(printf '%s\n' "$invalid_ctx" | awk '/^Created task/{print $3}' | sed 's/:$//')
for invalid_context in 'bad-name' 'Bad_name' '_bad' 'bad_' 'bad__name'; do
  if run_sender env SESSION_CONTEXT_HOME="$TEST_HOME/contexts" bash "$SCRIPT_DIR/task-assign.sh" \
    scheduler-executor "$INVALID_CTX_ID" --context "$invalid_context" "Must reject invalid context" \
    > "$INVALID_CTX_OUT" 2>&1; then
    fail "invalid explicit context name was accepted: $invalid_context"
  fi
  grep -F 'canonical snake_case' "$INVALID_CTX_OUT" >/dev/null \
    || fail "invalid context error was not clear: $invalid_context"
done
[ "$(jq -r '.status' "$TEST_HOME/scheduler/tasks/$INVALID_CTX_ID.json")" = "created" ] \
  && ok || fail "invalid context validation changed ledger state"
[ ! -f "$TEST_HOME/scheduler/prompts/$INVALID_CTX_ID.md" ] \
  && ok || fail "invalid context validation created a prompt"
[ "$(jq -r '.meta.context // empty' "$TEST_HOME/scheduler/tasks/$INVALID_CTX_ID.json")" = "" ] \
  && ok || fail "invalid context validation recorded metadata"

# --- workflow grouping + automatic context + independent reviewer routing ---
routed=$(run_sender bash "$SCRIPT_DIR/task-new.sh" "Routed workflow task" --reviewer scheduler-reviewer --workflow release-42)
ROUTED_ID=$(printf '%s\n' "$routed" | awk '/^Created task/{print $3}' | sed 's/:$//')
run_sender env SESSION_CONTEXT_HOME="$TEST_HOME/contexts" bash "$SCRIPT_DIR/task-assign.sh" scheduler-executor "$ROUTED_ID" --context auto "Implement the routed change"
ROUTED_FILE="$TEST_HOME/scheduler/tasks/$ROUTED_ID.json"
[ "$(jq -r '.reviewer' "$ROUTED_FILE")" = "scheduler-reviewer" ] && ok || fail "reviewer route not recorded"
[ "$(jq -r '.meta.workflow_id' "$ROUTED_FILE")" = "release-42" ] && ok || fail "workflow id not recorded"
AUTO_CONTEXT=$(jq -r '.meta.handoff_file' "$ROUTED_FILE")
[ -f "$AUTO_CONTEXT" ] && ok || fail "automatic handoff missing"
basename "$AUTO_CONTEXT" | grep -Eq '^[0-9a-f]{32}\.md$' \
  && ok || fail "automatic context name is not an entropy-only nonce: $AUTO_CONTEXT"
AUTO_CONTEXT_MODE=$(path_mode "$AUTO_CONTEXT")
[ "$AUTO_CONTEXT_MODE" = "600" ] && ok || fail "automatic handoff is not owner-only: $AUTO_CONTEXT_MODE"

# Cross-provider task ids may contain dots, hyphens, uppercase letters, and
# obvious date/epoch tokens; auto context filenames must contain none of them.
cross_created=$(run_sender bash "$SCRIPT_DIR/task-new.sh" "Cross-provider id context task")
cross_source_id=$(printf '%s\n' "$cross_created" | awk '/^Created task/{print $3}' | sed 's/:$//')
CROSS_PROVIDER_ID='Claude.Task-ABC_20260811T123456Z_1786421169'
mv "$TEST_HOME/scheduler/tasks/$cross_source_id.json" "$TEST_HOME/scheduler/tasks/$CROSS_PROVIDER_ID.json"
jq --arg id "$CROSS_PROVIDER_ID" '.id = $id' "$TEST_HOME/scheduler/tasks/$CROSS_PROVIDER_ID.json" \
  > "$TEST_HOME/scheduler/tasks/$CROSS_PROVIDER_ID.json.tmp"
mv "$TEST_HOME/scheduler/tasks/$CROSS_PROVIDER_ID.json.tmp" "$TEST_HOME/scheduler/tasks/$CROSS_PROVIDER_ID.json"
run_sender env SESSION_CONTEXT_HOME="$TEST_HOME/contexts" bash "$SCRIPT_DIR/task-assign.sh" \
  scheduler-executor "$CROSS_PROVIDER_ID" --context auto "Cross-provider auto context"
CROSS_AUTO_CONTEXT=$(jq -r '.meta.handoff_file' "$TEST_HOME/scheduler/tasks/$CROSS_PROVIDER_ID.json")
basename "$CROSS_AUTO_CONTEXT" | grep -Eq '^[0-9a-f]{32}\.md$' \
  && ok || fail "cross-provider auto context name is not an entropy-only nonce: $CROSS_AUTO_CONTEXT"
if basename "$CROSS_AUTO_CONTEXT" | grep -Eq '20260811|1786421169'; then
  fail "cross-provider auto context leaked a date/epoch token: $CROSS_AUTO_CONTEXT"
else
  ok
fi
[ -f "$CROSS_AUTO_CONTEXT" ] && ok \
  || fail "cross-provider auto context snapshot missing"
grep 'Shared scheduler home (provenance):' "$TEST_HOME/scheduler/prompts/$ROUTED_ID.md" >/dev/null && ok || fail "assignment prompt missing shared scheduler home provenance"
run_sender bash "$SCRIPT_DIR/task-status.sh" --by-workflow | grep 'Workflow: release-42' >/dev/null && ok || fail "workflow grouping missing"
run_sender bash "$SCRIPT_DIR/task-status.sh" --workflow release-42 | grep "$ROUTED_ID" >/dev/null && ok || fail "workflow filter missing routed task"
run_recipient bash "$SCRIPT_DIR/task-review.sh" "$ROUTED_ID" "commit feed123"
REVIEW_MESSAGE_FILE=$(queued_packet "$REVIEWER" scheduler-reviewer scheduler-executor \
  "$(jq -er '.meta.review_request_msg_id' "$ROUTED_FILE")") \
  && ok || fail "review dispatch did not queue safely for the reviewer"
grep "$ROUTED_ID" "$REVIEW_MESSAGE_FILE" >/dev/null && ok || fail "review dispatch body omitted the task id"
jq -e '
  (.meta.review_dispatched_at // "") != ""
  and (.meta.review_dispatch_status == "delivered" or .meta.review_dispatch_status == "queued")
  and (.meta.review_dispatch_attempt_at // "") != ""
  and .meta.review_dispatch_attempts == 1
  and .meta.review_dispatch_error == null
  and (.review_dispatched_at | not)
' "$ROUTED_FILE" >/dev/null && ok || fail "canonical review dispatch metadata missing or legacy alias retained"
ROUTED_REVIEW_PACKET="$TEST_HOME/scheduler/prompts/${ROUTED_ID}-review.md"
[ "$(path_mode "$ROUTED_REVIEW_PACKET")" = "600" ] && ok || fail "review prompt is not mode 600"
awk '/^## Original assignment/{exit} {print}' "$ROUTED_REVIEW_PACKET" > "$TEST_HOME/routed-review-instructions.txt"
grep -F "Shared scheduler home (provenance): $EXPECTED_SCHEDULER_HOME" "$TEST_HOME/routed-review-instructions.txt" >/dev/null \
  && ok || fail "review packet missing exact canonical scheduler home provenance"
grep -F "Auto handoff (read it first): $AUTO_CONTEXT" "$TEST_HOME/routed-review-instructions.txt" >/dev/null \
  && ok || fail "review packet missing exact handoff path"
grep -F 'inherited' "$TEST_HOME/routed-review-instructions.txt" >/dev/null \
  && ok || fail "review packet missing inherited-environment guidance"
grep -F 'relaunch' "$TEST_HOME/routed-review-instructions.txt" >/dev/null \
  && ok || fail "review packet missing relaunch guidance"
grep -F 'Transport contract:' "$TEST_HOME/routed-review-instructions.txt" >/dev/null \
  && ok || fail "review packet missing nested-transport contract"
grep -F 'Use existing grants' "$TEST_HOME/routed-review-instructions.txt" >/dev/null \
  && ok || fail "review packet missing existing grant guidance"
if grep -E '^[[:space:]]*export SESSION_(SCHEDULER|CONTEXT)_HOME' "$TEST_HOME/routed-review-instructions.txt" >/dev/null; then
  fail "review packet contains an executable export line"
fi
if grep -E '(^|[[:space:]])env[[:space:]]+SESSION_(SCHEDULER|CONTEXT)_HOME=' "$TEST_HOME/routed-review-instructions.txt" >/dev/null \
  || grep -E 'SESSION_(SCHEDULER|CONTEXT)_HOME=[^[:space:]]*[[:space:]]+bash([[:space:]]|$)' "$TEST_HOME/routed-review-instructions.txt" >/dev/null; then
  fail "review packet instructs an env/assignment prefix before a helper"
fi
grep -F '$session-scheduler:task-done' "$TEST_HOME/routed-review-instructions.txt" >/dev/null \
  && ok || fail "review packet missing Codex approval command"
grep -F '/session-scheduler:task-done' "$TEST_HOME/routed-review-instructions.txt" >/dev/null \
  && ok || fail "review packet missing Claude approval command"
grep -F '$session-scheduler:task-block' "$TEST_HOME/routed-review-instructions.txt" >/dev/null \
  && ok || fail "review packet missing Codex rejection command"
grep -F '/session-scheduler:task-block' "$TEST_HOME/routed-review-instructions.txt" >/dev/null \
  && ok || fail "review packet missing Claude rejection command"
grep -F "Auto handoff (read it first): $AUTO_CONTEXT" "$TEST_HOME/routed-review-instructions.txt" >/dev/null \
  && ok || fail "review packet missing handoff path"
! grep -F 'knowledge:context-load auto' "$TEST_HOME/routed-review-instructions.txt" >/dev/null \
  && ok || fail "review packet treats auto handoff as knowledge context"
run_reviewer bash "$SCRIPT_DIR/task-done.sh" "$ROUTED_ID" "approved independently"
run_sender bash "$SCRIPT_DIR/task-status.sh" "$ROUTED_ID" | grep 'done' >/dev/null && ok || fail "reviewer could not complete routed task"

# A legacy root-level success timestamp is authoritative only when the newer
# canonical key is absent. Codex migrates it under .meta and refuses a duplicate
# reviewer dispatch without adding another review history event.
legacy_review=$(run_sender bash "$SCRIPT_DIR/task-new.sh" "Legacy review metadata task" --reviewer scheduler-reviewer)
LEGACY_REVIEW_ID=$(printf '%s\n' "$legacy_review" | awk '/^Created task/{print $3}' | sed 's/:$//')
LEGACY_REVIEW_FILE="$TEST_HOME/scheduler/tasks/$LEGACY_REVIEW_ID.json"
run_sender bash "$SCRIPT_DIR/task-assign.sh" scheduler-executor "$LEGACY_REVIEW_ID" "Legacy metadata assignment"
jq '
  .status="review"
  | .history += [{ts:"2026-01-01T00:00:00Z",event:"review",actor:"legacy-executor",note:"original legacy review"}]
  | .review_dispatched_at="2026-01-01T00:00:01Z"
  | .review_last_dispatch_attempt_at="2026-01-01T00:00:01Z"
  | .review_dispatch_attempts=1
  | del(.meta.review_prompt_file, .meta.review_dispatched_at,
        .meta.review_dispatch_status, .meta.review_dispatch_attempt_at,
        .meta.review_dispatch_attempts, .meta.review_dispatch_error)
' "$LEGACY_REVIEW_FILE" > "$TEST_HOME/legacy-review.tmp"
mv "$TEST_HOME/legacy-review.tmp" "$LEGACY_REVIEW_FILE"
run_recipient bash "$SCRIPT_DIR/task-review.sh" "$LEGACY_REVIEW_ID" "must not dispatch twice" \
  > "$TEST_HOME/legacy-review.out"
grep 'Not re-dispatching' "$TEST_HOME/legacy-review.out" >/dev/null \
  && ok || fail "legacy success timestamp did not prevent duplicate review dispatch"
[ ! -f "$TEST_HOME/scheduler/prompts/${LEGACY_REVIEW_ID}-review.md" ] \
  && ok || fail "legacy success metadata still caused a duplicate review packet"
jq -e '
  .meta.review_dispatched_at == "2026-01-01T00:00:01Z"
  and .meta.review_dispatch_attempt_at == "2026-01-01T00:00:01Z"
  and .meta.review_dispatch_attempts == 1
  and .meta.review_dispatch_status == "delivered"
  and ([.history[] | select(.event == "review")] | length) == 1
  and (.review_dispatched_at | not)
  and (.review_last_dispatch_attempt_at | not)
  and (.review_dispatch_attempts | not)
' "$LEGACY_REVIEW_FILE" >/dev/null && ok || fail "legacy review metadata was not canonically migrated"

# A workflow is a complete arc: grouped output keeps done steps and omits tasks
# that were never assigned a workflow id.
run_sender bash "$SCRIPT_DIR/task-status.sh" --by-workflow > "$TEST_HOME/byworkflow.txt"
grep 'Workflow: release-42' "$TEST_HOME/byworkflow.txt" >/dev/null && ok || fail "workflow group disappeared after its task completed"
grep "$ROUTED_ID" "$TEST_HOME/byworkflow.txt" | grep 'done' >/dev/null && ok || fail "by-workflow omitted its completed task"
if grep 'Workflow: (none)' "$TEST_HOME/byworkflow.txt" >/dev/null; then
  fail "by-workflow included tasks without workflow ids"
fi

# Same-second reassignments must mint separate never overwritten handoffs.
# Freeze the old timestamp format so this deterministically catches the former
# second-precision filename collision.
FIXED_DATE_DIR="$TEST_HOME/fixed-date-bin"
REAL_DATE_BIN=$(command -v date)
mkdir -p "$FIXED_DATE_DIR"
cat > "$FIXED_DATE_DIR/date" <<EOF
#!/usr/bin/env bash
if [ "\${1:-}" = "-u" ] && [ "\${2:-}" = "+%Y%m%dT%H%M%SZ" ]; then
  printf '%s\n' '20300101T000000Z'
else
  exec "$REAL_DATE_BIN" "\$@"
fi
EOF
chmod +x "$FIXED_DATE_DIR/date"
unique_ctx=$(run_sender bash "$SCRIPT_DIR/task-new.sh" "Same-second context task")
UNIQUE_CTX_ID=$(printf '%s\n' "$unique_ctx" | awk '/^Created task/{print $3}' | sed 's/:$//')
run_sender env PATH="$FIXED_DATE_DIR:$PATH" SESSION_CONTEXT_HOME="$TEST_HOME/contexts" \
  bash "$SCRIPT_DIR/task-assign.sh" scheduler-executor "$UNIQUE_CTX_ID" --context auto "First handoff"
FIRST_AUTO_CONTEXT=$(jq -r '.meta.handoff_file' "$TEST_HOME/scheduler/tasks/$UNIQUE_CTX_ID.json")
run_sender env PATH="$FIXED_DATE_DIR:$PATH" SESSION_CONTEXT_HOME="$TEST_HOME/contexts" \
  bash "$SCRIPT_DIR/task-assign.sh" scheduler-executor "$UNIQUE_CTX_ID" --context auto "Second handoff" \
  && ok || fail "same-second auto-context reassignment collided"
SECOND_AUTO_CONTEXT=$(jq -r '.meta.handoff_file' "$TEST_HOME/scheduler/tasks/$UNIQUE_CTX_ID.json")
[ "$FIRST_AUTO_CONTEXT" != "$SECOND_AUTO_CONTEXT" ] && ok || fail "same-second reassignment reused an auto-context filename"
[ -f "$FIRST_AUTO_CONTEXT" ] && ok || fail "first handoff was not preserved"
[ -f "$SECOND_AUTO_CONTEXT" ] && ok || fail "second handoff missing"
grep 'First handoff' "$FIRST_AUTO_CONTEXT" >/dev/null && ok || fail "first handoff was overwritten"
grep 'Second handoff' "$SECOND_AUTO_CONTEXT" >/dev/null && ok || fail "second handoff has stale assignment content"

# Legacy assignments without a prompt digest still use the safe placeholder
# for a ledger-supplied traversal path. Bound assignments refuse before review.
TRAVERSAL_SECRET='TRAVERSAL-SECRET-MUST-NOT-BE-DISPATCHED'
printf '%s\n' "$TRAVERSAL_SECRET" > "$TEST_HOME/scheduler/review-traversal-secret.md"
traversal_review=$(run_sender bash "$SCRIPT_DIR/task-new.sh" "Traversal review task" --reviewer scheduler-reviewer)
TRAVERSAL_REVIEW_ID=$(printf '%s\n' "$traversal_review" | awk '/^Created task/{print $3}' | sed 's/:$//')
run_sender bash "$SCRIPT_DIR/task-assign.sh" scheduler-executor "$TRAVERSAL_REVIEW_ID" "Legitimate traversal-test assignment"
TRAVERSAL_REVIEW_FILE="$TEST_HOME/scheduler/tasks/$TRAVERSAL_REVIEW_ID.json"
jq --arg prompt "$TEST_HOME/scheduler/prompts/../review-traversal-secret.md" '.prompt_file=$prompt' \
  "$TRAVERSAL_REVIEW_FILE" > "$TEST_HOME/traversal-review.tmp"
mv "$TEST_HOME/traversal-review.tmp" "$TRAVERSAL_REVIEW_FILE"
TRAVERSAL_PACKET="$TEST_HOME/scheduler/prompts/${TRAVERSAL_REVIEW_ID}-review.md"
if run_recipient bash "$SCRIPT_DIR/task-review.sh" "$TRAVERSAL_REVIEW_ID" "audit traversal safety" \
  > "$TEST_HOME/traversal-review.out" 2>&1; then
  fail "review accepted a changed path for a bound prompt"
fi
grep -F 'cannot verify the assignment prompt' "$TEST_HOME/traversal-review.out" >/dev/null \
  && [ ! -e "$TRAVERSAL_PACKET" ] && ok || fail "bound prompt refusal did not precede packet creation"
jq 'del(.meta.assignment_prompt_sha256)' "$TRAVERSAL_REVIEW_FILE" > "$TEST_HOME/traversal-review.tmp"
mv "$TEST_HOME/traversal-review.tmp" "$TRAVERSAL_REVIEW_FILE"
run_recipient bash "$SCRIPT_DIR/task-review.sh" "$TRAVERSAL_REVIEW_ID" "audit traversal safety"
if grep "$TRAVERSAL_SECRET" "$TRAVERSAL_PACKET" >/dev/null; then
  fail "review packet inlined a traversal prompt_file"
fi
grep 'failed safety checks' "$TRAVERSAL_PACKET" >/dev/null && ok || fail "unsafe traversal prompt_file was not explicitly rejected"

# A nested prompt symlink makes the complete ledger tree unsafe. Reject it
# before task-review reads any task or prompt content, then recover normally
# once the owner restores a real file.
SYMLINK_SECRET='SYMLINK-SECRET-MUST-NOT-BE-DISPATCHED'
printf '%s\n' "$SYMLINK_SECRET" > "$TEST_HOME/review-symlink-secret.md"
symlink_review=$(run_sender bash "$SCRIPT_DIR/task-new.sh" "Symlink review task" --reviewer scheduler-reviewer)
SYMLINK_REVIEW_ID=$(printf '%s\n' "$symlink_review" | awk '/^Created task/{print $3}' | sed 's/:$//')
run_sender bash "$SCRIPT_DIR/task-assign.sh" scheduler-executor "$SYMLINK_REVIEW_ID" "Legitimate symlink-test assignment"
SYMLINK_PROMPT="$TEST_HOME/scheduler/prompts/$SYMLINK_REVIEW_ID.md"
mv "$SYMLINK_PROMPT" "${SYMLINK_PROMPT}.saved"
ln -s "$TEST_HOME/review-symlink-secret.md" "$SYMLINK_PROMPT"
SYMLINK_PACKET="$TEST_HOME/scheduler/prompts/${SYMLINK_REVIEW_ID}-review.md"
if run_recipient bash "$SCRIPT_DIR/task-review.sh" "$SYMLINK_REVIEW_ID" "audit symlink safety" \
  > /dev/null 2> "$TEST_HOME/prompt-symlink.err"; then
  fail "task-review accepted a nested prompt symlink"
fi
grep 'scheduler tree containing a symlink' "$TEST_HOME/prompt-symlink.err" >/dev/null \
  && ok || fail "nested prompt symlink rejection did not explain the unsafe tree"
if [ -f "$SYMLINK_PACKET" ] && grep "$SYMLINK_SECRET" "$SYMLINK_PACKET" >/dev/null; then
  fail "review packet followed a symlink prompt_file"
fi
rm -f "$SYMLINK_PROMPT"
mv "${SYMLINK_PROMPT}.saved" "$SYMLINK_PROMPT"
run_sender bash "$SCRIPT_DIR/task-status.sh" "$SYMLINK_REVIEW_ID" | grep 'assigned' >/dev/null \
  && ok || fail "rejected prompt symlink changed task state"

# --- reject an installed session-chat below the declared minimum ---
LOW_CHAT="$TEST_HOME/low-chat"
mkdir -p "$LOW_CHAT/.codex-plugin" "$LOW_CHAT/scripts"
printf '{"name":"session-chat","version":"0.12.9"}\n' > "$LOW_CHAT/.codex-plugin/plugin.json"
low=$(run_sender bash "$SCRIPT_DIR/task-new.sh" "Old transport task")
LOW_ID=$(printf '%s\n' "$low" | awk '/^Created task/{print $3}' | sed 's/:$//')
if run_sender env SESSION_CHAT_ROOT_OVERRIDE="$LOW_CHAT" bash "$SCRIPT_DIR/task-assign.sh" scheduler-executor "$LOW_ID" "Should fail" 2> "$TEST_HOME/low-chat.txt"; then
  fail "session-chat below minimum was accepted"
fi
grep 'session-chat >= 0.17.24 is required' "$TEST_HOME/low-chat.txt" >/dev/null && ok || fail "minimum-version error missing"
run_sender bash "$SCRIPT_DIR/task-status.sh" "$LOW_ID" | grep 'created' >/dev/null && ok || fail "old transport failure changed ledger"

# --- dispatch failure rolls back new prompt + leaves ledger untouched ---
FAIL_STUB="$TEST_HOME/failstub/scripts"
mkdir -p "$FAIL_STUB" "$TEST_HOME/failstub/.codex-plugin"
printf '{"name":"session-chat","version":"0.17.24"}\n' > "$TEST_HOME/failstub/.codex-plugin/plugin.json"
printf '#!/usr/bin/env bash\nexit 1\n' > "$FAIL_STUB/dispatch-to-session.sh"
printf '#!/usr/bin/env bash\nexit 0\n' > "$FAIL_STUB/send-message.sh"
chmod +x "$FAIL_STUB"/*.sh

# A failed durable dispatch falls back to the legacy inline send once, records
# that outcome, and leaves the landed transition intact.
FALLBACK_ACK_ROOT="$TEST_HOME/fallback-ack-stub"
mkdir -p "$FALLBACK_ACK_ROOT/.codex-plugin" "$FALLBACK_ACK_ROOT/scripts"
printf '{"name":"session-chat","version":"0.17.24"}\n' > "$FALLBACK_ACK_ROOT/.codex-plugin/plugin.json"
printf '#!/usr/bin/env bash\nprintf "dispatch:%%s:%%s\\n" "$1" "$2" >> "$ACK_STUB_LOG"\nexit 1\n' \
  > "$FALLBACK_ACK_ROOT/scripts/dispatch-to-session.sh"
printf '#!/usr/bin/env bash\nprintf "send:%%s:%%s\\n" "$1" "$2" >> "$ACK_STUB_LOG"\nexit 0\n' \
  > "$FALLBACK_ACK_ROOT/scripts/send-message.sh"
chmod +x "$FALLBACK_ACK_ROOT/scripts"/*.sh

fallback_done=$(run_sender bash "$SCRIPT_DIR/task-new.sh" "Inline-fallback done task")
FALLBACK_DONE_ID=$(printf '%s\n' "$fallback_done" | awk '/^Created task/{print $3}' | sed 's/:$//')
FALLBACK_DONE_FILE="$TEST_HOME/scheduler/tasks/$FALLBACK_DONE_ID.json"
FALLBACK_DONE_LOG="$TEST_HOME/fallback-done.log"
run_sender bash "$SCRIPT_DIR/task-assign.sh" scheduler-executor "$FALLBACK_DONE_ID" "Exercise ack fallback"
if ! run_recipient env SESSION_CHAT_ROOT_OVERRIDE="$FALLBACK_ACK_ROOT" ACK_STUB_LOG="$FALLBACK_DONE_LOG" \
  bash "$SCRIPT_DIR/task-done.sh" "$FALLBACK_DONE_ID" "fallback complete" \
  > "$TEST_HOME/fallback-done.out" 2> "$TEST_HOME/fallback-done.err"; then
  fail "task-done aborted after its durable ack used inline fallback"
fi
[ "$(jq -r '.status' "$FALLBACK_DONE_FILE")" = "done" ] \
  && ok || fail "inline ack fallback disturbed the done transition"
[ "$(grep -Fc "WARN: durable ack dispatch to 'scheduler-orchestrator' failed; ack delivered inline instead." "$TEST_HOME/fallback-done.err" || true)" -eq 1 ] \
  && ok || fail "inline ack fallback did not emit exactly one canonical warning"
grep -F "dispatch:scheduler-orchestrator:$TEST_HOME/scheduler/prompts/$FALLBACK_DONE_ID-ack-done.md" "$FALLBACK_DONE_LOG" >/dev/null \
  && ok || fail "inline ack fallback did not attempt durable dispatch first"
grep -F "send:scheduler-orchestrator:task $FALLBACK_DONE_ID (Inline-fallback done task) done by scheduler-executor — fallback complete" "$FALLBACK_DONE_LOG" >/dev/null \
  && ok || fail "inline ack fallback did not send the canonical first line"
jq -e '.meta.last_ack.status == "inline-fallback" and .meta.last_ack.event == "done"' \
  "$FALLBACK_DONE_FILE" >/dev/null \
  && ok || fail "inline ack fallback metadata was not recorded"

# When both ack transports fail, the transition remains durable, the helper
# still exits successfully, and the warning forbids replay/--force repair.
FAIL_ACK_ROOT="$TEST_HOME/fail-ack-stub"
mkdir -p "$FAIL_ACK_ROOT/.codex-plugin" "$FAIL_ACK_ROOT/scripts"
printf '{"name":"session-chat","version":"0.17.24"}\n' > "$FAIL_ACK_ROOT/.codex-plugin/plugin.json"
printf '#!/usr/bin/env bash\nexit 1\n' > "$FAIL_ACK_ROOT/scripts/dispatch-to-session.sh"
printf '#!/usr/bin/env bash\nexit 1\n' > "$FAIL_ACK_ROOT/scripts/send-message.sh"
chmod +x "$FAIL_ACK_ROOT/scripts"/*.sh

partial_done=$(run_without_tmux bash "$SCRIPT_DIR/task-new.sh" "Partial-success done task")
PARTIAL_DONE_ID=$(printf '%s\n' "$partial_done" | awk '/^Created task/{print $3}' | sed 's/:$//')
PARTIAL_DONE_FILE="$TEST_HOME/scheduler/tasks/$PARTIAL_DONE_ID.json"
jq '.status="assigned" | .assigner="stub-assigner" | .started_at=.created_at' \
  "$PARTIAL_DONE_FILE" > "$TEST_HOME/partial-done.tmp"
mv "$TEST_HOME/partial-done.tmp" "$PARTIAL_DONE_FILE"
if ! run_recipient env SESSION_CHAT_ROOT_OVERRIDE="$FAIL_ACK_ROOT" \
  bash "$SCRIPT_DIR/task-done.sh" "$PARTIAL_DONE_ID" "completed without ack" \
  > "$TEST_HOME/partial-done.out" 2> "$TEST_HOME/partial-done.err"; then
  fail "task-done aborted after a best-effort notification failure"
fi
[ "$(jq -r '.status' "$PARTIAL_DONE_FILE")" = "done" ] \
  && ok || fail "task-done notification failure rolled back the done transition"
grep -F 'Durable assigner ack failed' "$TEST_HOME/partial-done.err" >/dev/null \
  && ok || fail "task-done failure warning did not identify the durable ack"
grep -F 'partial success' "$TEST_HOME/partial-done.err" >/dev/null \
  && ok || fail "task-done notification warning omitted partial success"
grep -F 'Do NOT rerun task-done' "$TEST_HOME/partial-done.err" >/dev/null \
  && ok || fail "task-done notification warning omitted replay prohibition"
grep -F 'use --force to repair' "$TEST_HOME/partial-done.err" >/dev/null \
  && ok || fail "task-done notification warning omitted force-repair prohibition"
grep -F 'separate exact session-chat message' "$TEST_HOME/partial-done.err" >/dev/null \
  && ok || fail "task-done notification warning omitted authorized fallback guidance"
jq -e --arg file "$TEST_HOME/scheduler/prompts/$PARTIAL_DONE_ID-ack-done.md" '
  .meta.last_ack.status == "failed"
  and .meta.last_ack.event == "done"
  and .meta.last_ack.target == "stub-assigner"
  and .meta.last_ack.file == $file
' "$PARTIAL_DONE_FILE" >/dev/null \
  && ok || fail "task-done failed ack metadata was not recorded"

partial_block=$(run_without_tmux bash "$SCRIPT_DIR/task-new.sh" "Partial-success blocked task")
PARTIAL_BLOCK_ID=$(printf '%s\n' "$partial_block" | awk '/^Created task/{print $3}' | sed 's/:$//')
PARTIAL_BLOCK_FILE="$TEST_HOME/scheduler/tasks/$PARTIAL_BLOCK_ID.json"
jq '.assigner="stub-assigner"' "$PARTIAL_BLOCK_FILE" > "$TEST_HOME/partial-block.tmp"
mv "$TEST_HOME/partial-block.tmp" "$PARTIAL_BLOCK_FILE"
if ! run_recipient env SESSION_CHAT_ROOT_OVERRIDE="$FAIL_ACK_ROOT" \
  bash "$SCRIPT_DIR/task-block.sh" "$PARTIAL_BLOCK_ID" "blocked without ack" \
  > "$TEST_HOME/partial-block.out" 2> "$TEST_HOME/partial-block.err"; then
  fail "task-block aborted after a best-effort notification failure"
fi
[ "$(jq -r '.status' "$PARTIAL_BLOCK_FILE")" = "blocked" ] \
  && ok || fail "task-block notification failure rolled back the blocked transition"
grep -F 'Durable assigner ack failed' "$TEST_HOME/partial-block.err" >/dev/null \
  && ok || fail "task-block failure warning did not identify the durable ack"
grep -F 'partial success' "$TEST_HOME/partial-block.err" >/dev/null \
  && ok || fail "task-block notification warning omitted partial success"
grep -F 'Do NOT rerun task-block' "$TEST_HOME/partial-block.err" >/dev/null \
  && ok || fail "task-block notification warning omitted replay prohibition"
grep -F 'use --force to repair' "$TEST_HOME/partial-block.err" >/dev/null \
  && ok || fail "task-block notification warning omitted force-repair prohibition"
grep -F 'separate exact session-chat message' "$TEST_HOME/partial-block.err" >/dev/null \
  && ok || fail "task-block notification warning omitted authorized fallback guidance"
jq -e --arg file "$TEST_HOME/scheduler/prompts/$PARTIAL_BLOCK_ID-ack-blocked.md" '
  .meta.last_ack.status == "failed"
  and .meta.last_ack.event == "blocked"
  and .meta.last_ack.target == "stub-assigner"
  and .meta.last_ack.file == $file
' "$PARTIAL_BLOCK_FILE" >/dev/null \
  && ok || fail "task-block failed ack metadata was not recorded"

partial_review=$(run_without_tmux bash "$SCRIPT_DIR/task-new.sh" "Partial-success review task")
PARTIAL_REVIEW_ID=$(printf '%s\n' "$partial_review" | awk '/^Created task/{print $3}' | sed 's/:$//')
PARTIAL_REVIEW_FILE="$TEST_HOME/scheduler/tasks/$PARTIAL_REVIEW_ID.json"
jq '.status="assigned" | .assigner="stub-assigner" | .started_at=.created_at' \
  "$PARTIAL_REVIEW_FILE" > "$TEST_HOME/partial-review.tmp"
mv "$TEST_HOME/partial-review.tmp" "$PARTIAL_REVIEW_FILE"
if ! run_recipient env SESSION_CHAT_ROOT_OVERRIDE="$FAIL_ACK_ROOT" \
  bash "$SCRIPT_DIR/task-review.sh" "$PARTIAL_REVIEW_ID" "review without ack" \
  > "$TEST_HOME/partial-review.out" 2> "$TEST_HOME/partial-review.err"; then
  fail "task-review aborted after both assigner ack transports failed"
fi
[ "$(jq -r '.status' "$PARTIAL_REVIEW_FILE")" = "review" ] \
  && ok || fail "task-review assigner ack failure rolled back the review transition"
grep -F 'reviewer routing proceeds independently (task remains in review)' "$TEST_HOME/partial-review.err" >/dev/null \
  && ok || fail "task-review ack failure warning omitted independent reviewer routing"
grep -F 'Do NOT rerun task-review' "$TEST_HOME/partial-review.err" >/dev/null \
  && ok || fail "task-review ack failure warning omitted replay prohibition"
jq -e --arg file "$TEST_HOME/scheduler/prompts/$PARTIAL_REVIEW_ID-ack-review.md" '
  .meta.last_ack.status == "failed"
  and .meta.last_ack.event == "review"
  and .meta.last_ack.target == "stub-assigner"
  and .meta.last_ack.file == $file
' "$PARTIAL_REVIEW_FILE" >/dev/null \
  && ok || fail "task-review failed ack metadata was not recorded"

# Unsubmitted (session-chat status 4): the line is staged in the recipient's
# input and its durable copy is queued. Assignment and reviewer dispatch
# record it as a durable (queued) outcome, keep the prompt the staged line
# points to, send no inline copy, and name the pane needing attention. The
# reviewer has the request, so the assigner gets no ack. The failstub and fallback-ack cases above are the hard-failure controls.
UNSUB_ROOT="$TEST_HOME/unsubmitted-stub"
UNSUB_LOG="$TEST_HOME/unsubmitted.log"
mkdir -p "$UNSUB_ROOT/.codex-plugin" "$UNSUB_ROOT/scripts"
printf '{"name":"session-chat","version":"0.17.24"}\n' > "$UNSUB_ROOT/.codex-plugin/plugin.json"
printf '#!/usr/bin/env bash\nprintf "dispatch:%%s:%%s\\n" "$1" "$2" >> "%s"\necho "Unsubmitted dispatch to '"'"'$1'"'"'"\necho "Message id: dddddddddddddddd"\nexit 4\n' "$UNSUB_LOG" \
  > "$UNSUB_ROOT/scripts/dispatch-to-session.sh"
printf '#!/usr/bin/env bash\nprintf "send:%%s:%%s\\n" "$1" "$2" >> "%s"\nexit 0\n' "$UNSUB_LOG" \
  > "$UNSUB_ROOT/scripts/send-message.sh"
chmod +x "$UNSUB_ROOT/scripts"/*.sh
unsub=$(run_sender bash "$SCRIPT_DIR/task-new.sh" "Unsubmitted dispatch task" --reviewer scheduler-reviewer)
UNSUB_ID=$(printf '%s\n' "$unsub" | awk '/^Created task/{print $3}' | sed 's/:$//')
UNSUB_FILE="$TEST_HOME/scheduler/tasks/$UNSUB_ID.json"
if ! run_sender env SESSION_CHAT_ROOT_OVERRIDE="$UNSUB_ROOT" \
  bash "$SCRIPT_DIR/task-assign.sh" scheduler-executor "$UNSUB_ID" "Staged but unsubmitted" \
  > "$TEST_HOME/unsub-assign.out" 2> "$TEST_HOME/unsub-assign.err"; then
  fail "task-assign treated an unsubmitted dispatch as a hard failure: $(cat "$TEST_HOME/unsub-assign.err")"
fi
[ "$(jq -r '.status' "$UNSUB_FILE")" = "assigned" ] && ok || fail "unsubmitted dispatch did not record the assignment"
[ -f "$TEST_HOME/scheduler/prompts/$UNSUB_ID.md" ] && ok || fail "unsubmitted dispatch rolled back the prompt its staged line points to"
grep -F "Check delivery and pane 'scheduler-executor'" "$TEST_HOME/unsub-assign.err" >/dev/null \
  && ok || fail "unsubmitted assignment did not name the pane requiring attention"
grep -F 'Dispatch: unsubmitted' "$TEST_HOME/unsub-assign.out" >/dev/null \
  && ok || fail "unsubmitted assignment summary omitted the dispatch state"
: > "$UNSUB_LOG"
if ! run_recipient env SESSION_CHAT_ROOT_OVERRIDE="$UNSUB_ROOT" \
  bash "$SCRIPT_DIR/task-review.sh" "$UNSUB_ID" "commit 5eb1234" \
  > "$TEST_HOME/unsub-review.out" 2> "$TEST_HOME/unsub-review.err"; then
  fail "task-review failed on an unsubmitted dispatch: $(cat "$TEST_HOME/unsub-review.err")"
fi
jq -e '
  .status == "review"
  and .meta.review_dispatch_status == "queued"
  and (.meta.review_dispatched_at // "") != ""
  and .meta.review_dispatch_error == null
  and .meta.review_request_msg_id == "dddddddddddddddd"
  and .meta.last_ack == null
' "$UNSUB_FILE" >/dev/null && ok || fail "unsubmitted review dispatch was not recorded as durable: $(jq -c '.meta' "$UNSUB_FILE")"
[ "$(grep -c '^dispatch:' "$UNSUB_LOG")" -eq 1 ] && ok || fail "unsubmitted review did not dispatch exactly the packet"
! grep -q '^send:' "$UNSUB_LOG" && ok || fail "unsubmitted dispatch sent an inline fallback copy"
grep -F "Check delivery and pane 'scheduler-reviewer'" "$TEST_HOME/unsub-review.err" >/dev/null \
  && ok || fail "unsubmitted review did not name the reviewer pane"
: > "$UNSUB_LOG"
run_recipient env SESSION_CHAT_ROOT_OVERRIDE="$UNSUB_ROOT" \
  bash "$SCRIPT_DIR/task-review.sh" "$UNSUB_ID" "again" > "$TEST_HOME/unsub-review2.out" 2>&1 || true
! grep -q '^dispatch:.*-review.md' "$UNSUB_LOG" && ok || fail "task-review re-dispatched an unsubmitted review packet"

# Review-dispatch metadata is scoped to one assignment cycle. Exercise a
# successful review, rejection, and rework before failing the next review
# dispatch: the stale first-cycle success timestamp must not block a normal
# dispatch-only retry, and the retry must not add a third review transition.
retry_review=$(run_sender bash "$SCRIPT_DIR/task-new.sh" "Retry reviewer dispatch task" --reviewer scheduler-reviewer)
RETRY_REVIEW_ID=$(printf '%s\n' "$retry_review" | awk '/^Created task/{print $3}' | sed 's/:$//')
RETRY_REVIEW_FILE="$TEST_HOME/scheduler/tasks/$RETRY_REVIEW_ID.json"
run_sender bash "$SCRIPT_DIR/task-assign.sh" scheduler-executor "$RETRY_REVIEW_ID" "First review cycle"
run_recipient bash "$SCRIPT_DIR/task-review.sh" "$RETRY_REVIEW_ID" "first-cycle review" >/dev/null
[ -n "$(jq -r '.meta.review_dispatched_at // empty' "$RETRY_REVIEW_FILE")" ] \
  && ok || fail "first review cycle did not record dispatch success"
run_reviewer bash "$SCRIPT_DIR/task-block.sh" "$RETRY_REVIEW_ID" "changes requested" >/dev/null
run_sender bash "$SCRIPT_DIR/task-assign.sh" scheduler-executor "$RETRY_REVIEW_ID" "Reworked task needing a retryable review"
jq -e '
  ([.meta | keys[] | select(startswith("review_"))] | length) == 0
  and ([keys[] | select(startswith("review_"))] | length) == 0
' "$RETRY_REVIEW_FILE" >/dev/null && ok || fail "reassignment retained canonical or legacy review dispatch metadata"
run_recipient env SESSION_CHAT_ROOT_OVERRIDE="$TEST_HOME/failstub" \
  bash "$SCRIPT_DIR/task-review.sh" "$RETRY_REVIEW_ID" "original review note" >/dev/null
[ "$(jq -r '.status' "$RETRY_REVIEW_FILE")" = "review" ] && ok || fail "failed reviewer dispatch did not leave task in review"
[ -z "$(jq -r '.meta.review_dispatched_at // empty' "$RETRY_REVIEW_FILE")" ] \
  && ok || fail "failed reviewer dispatch recorded a success timestamp"
[ "$(jq '[.history[] | select(.event == "review")] | length' "$RETRY_REVIEW_FILE")" -eq 2 ] \
  && ok || fail "second review cycle did not record exactly one new review event"
[ "$(jq -r '.meta.review_dispatch_attempts // 0' "$RETRY_REVIEW_FILE")" -eq 1 ] \
  && ok || fail "failed reviewer dispatch attempt was not recorded"
jq -e '
  .meta.review_dispatch_status == "failed"
  and (.meta.review_dispatch_attempt_at // "") != ""
  and (.meta.review_dispatch_error | startswith("session-chat dispatch failed"))
  and ([keys[] | select(startswith("review_"))] | length) == 0
' "$RETRY_REVIEW_FILE" >/dev/null && ok || fail "failed review dispatch metadata is not canonical"
run_recipient bash "$SCRIPT_DIR/task-review.sh" "$RETRY_REVIEW_ID" "transport restored" > "$TEST_HOME/retry-review.txt"
grep 'Retried review dispatch' "$TEST_HOME/retry-review.txt" >/dev/null \
  && ok || fail "task-review did not report a dispatch-only retry"
[ "$(jq -r '.status' "$RETRY_REVIEW_FILE")" = "review" ] && ok || fail "review retry changed task status"
[ "$(jq '[.history[] | select(.event == "review")] | length' "$RETRY_REVIEW_FILE")" -eq 2 ] \
  && ok || fail "review retry created a duplicate review history event"
[ "$(jq -r '[.history[] | select(.event == "review")][-1].note' "$RETRY_REVIEW_FILE")" = "original review note" ] \
  && ok || fail "review retry overwrote the original review note"
[ -n "$(jq -r '.meta.review_dispatched_at // empty' "$RETRY_REVIEW_FILE")" ] \
  && ok || fail "successful review retry did not record its dispatch timestamp"
[ "$(jq -r '.meta.review_dispatch_attempts // 0' "$RETRY_REVIEW_FILE")" -eq 2 ] \
  && ok || fail "review dispatch retry attempt count is wrong"
[ "$(jq -r '.meta.review_dispatch_error // empty' "$RETRY_REVIEW_FILE")" = "" ] \
  && ok || fail "successful review retry did not clear dispatch error metadata"
jq -e '
  (.meta.review_dispatch_status == "delivered" or .meta.review_dispatch_status == "queued")
  and ([keys[] | select(startswith("review_"))] | length) == 0
' "$RETRY_REVIEW_FILE" >/dev/null && ok || fail "successful review retry did not retain canonical status only"
RETRY_REVIEW_PACKET="$TEST_HOME/scheduler/prompts/${RETRY_REVIEW_ID}-review.md"
grep -F 'Review request: original review note' "$RETRY_REVIEW_PACKET" >/dev/null \
  && ok || fail "review retry packet did not preserve the original review request"
! grep -F 'transport restored' "$RETRY_REVIEW_PACKET" >/dev/null \
  && ok || fail "review retry packet used the ignored retry note"

rb=$(run_sender bash "$SCRIPT_DIR/task-new.sh" "Rollback task")
RB_ID=$(printf '%s\n' "$rb" | awk '/^Created task/{print $3}' | sed 's/:$//')
if run_sender env SESSION_CHAT_ROOT_OVERRIDE="$TEST_HOME/failstub" bash "$SCRIPT_DIR/task-assign.sh" scheduler-executor "$RB_ID" "Doomed work" 2>/dev/null; then
  fail "assign with failing dispatch did not fail"
fi
[ ! -f "$TEST_HOME/scheduler/prompts/$RB_ID.md" ] && ok || fail "orphaned prompt file left after dispatch failure"
run_sender bash "$SCRIPT_DIR/task-status.sh" "$RB_ID" | grep 'created' >/dev/null && ok || fail "ledger updated despite dispatch failure"

auto_rb=$(run_sender bash "$SCRIPT_DIR/task-new.sh" "Auto-context rollback task")
AUTO_RB_ID=$(printf '%s\n' "$auto_rb" | awk '/^Created task/{print $3}' | sed 's/:$//')
before_auto=$(find "$TEST_HOME/scheduler/handoffs" -type f -name '*.md' | wc -l | tr -d ' ')
if run_sender env SESSION_CONTEXT_HOME="$TEST_HOME/contexts" SESSION_CHAT_ROOT_OVERRIDE="$TEST_HOME/failstub" \
  bash "$SCRIPT_DIR/task-assign.sh" scheduler-executor "$AUTO_RB_ID" --context auto "Doomed handoff" 2>/dev/null; then
  fail "auto-context assignment with failing dispatch did not fail"
fi
after_auto=$(find "$TEST_HOME/scheduler/handoffs" -type f -name '*.md' | wc -l | tr -d ' ')
[ "$before_auto" = "$after_auto" ] && ok || fail "failed dispatch left an automatic context snapshot"
run_sender bash "$SCRIPT_DIR/task-status.sh" "$AUTO_RB_ID" | grep 'created' >/dev/null && ok || fail "auto-context rollback changed ledger"

# Every persisted ledger record and prompt/review packet remains owner-only,
# including files updated atomically or rewritten during rollback paths.
while IFS= read -r persisted; do
  [ "$(path_mode "$persisted")" = "600" ] && ok || fail "scheduler data file is not mode 600: $persisted"
done < <(find "$TEST_HOME/scheduler/tasks" "$TEST_HOME/scheduler/prompts" -type f -print)

# Static: agent-facing skills and commands must not carry executable
# environment-setup instructions — no export lines for the scheduler/context
# homes, no env or variable-assignment prefixes before a helper. (Test-fixture
# env assignments inside this suite are intentionally exempt.)
PLUGIN_DOC_ROOT="$SCRIPT_DIR/.."
for doc in "$PLUGIN_DOC_ROOT"/commands/*.md "$PLUGIN_DOC_ROOT"/skills/*/SKILL.md; do
  [ -f "$doc" ] || continue
  if grep -qE '^[[:space:]]*export SESSION_(SCHEDULER|CONTEXT)_HOME' "$doc"; then
    fail "agent-facing doc instructs an executable export: $doc"
  fi
  if grep -qE '(^|[[:space:]])env[[:space:]]+SESSION_(SCHEDULER|CONTEXT)_HOME=' "$doc"; then
    fail "agent-facing doc instructs an env-prefixed helper: $doc"
  fi
  if grep -qE 'SESSION_(SCHEDULER|CONTEXT)_HOME=[^[:space:]]*[[:space:]]+bash([[:space:]]|$)' "$doc"; then
    fail "agent-facing doc instructs an assignment-prefixed helper: $doc"
  fi
done

# Task docs use the current grants and preserve the literal helper shape.
# Transport failure is never repaired with --force.
for task_doc in task-new task-assign task-review task-done task-block; do
  for doc in \
    "$PLUGIN_DOC_ROOT/commands/$task_doc.md" \
    "$PLUGIN_DOC_ROOT/skills/$task_doc/SKILL.md"; do
    # Command wrappers are optional; canonical skills remain required.
    [ "$doc" != "$PLUGIN_DOC_ROOT/commands/$task_doc.md" ] || [ -f "$doc" ] || continue
    grep -F 'Use existing grants' "$doc" >/dev/null \
      && ok || fail "transport doc missing existing grant guidance: $doc"
    grep -F 'one literal Bash segment' "$doc" >/dev/null \
      && ok || fail "transport doc missing literal Bash segment contract: $doc"
    grep -F 'use --force to repair' "$doc" >/dev/null \
      && ok || fail "transport doc missing force-repair prohibition: $doc"
  done
done
for terminal_doc in task-done task-block; do
  for doc in \
    "$PLUGIN_DOC_ROOT/commands/$terminal_doc.md" \
    "$PLUGIN_DOC_ROOT/skills/$terminal_doc/SKILL.md"; do
    [ "$doc" != "$PLUGIN_DOC_ROOT/commands/$terminal_doc.md" ] || [ -f "$doc" ] || continue
    grep -F 'never rerun' "$doc" >/dev/null \
      && ok || fail "terminal transport doc missing replay prohibition: $doc"
  done
done
for doc in \
  "$PLUGIN_DOC_ROOT/commands/task-review.md" \
  "$PLUGIN_DOC_ROOT/skills/task-review/SKILL.md"; do
  [ "$doc" != "$PLUGIN_DOC_ROOT/commands/task-review.md" ] || [ -f "$doc" ] || continue
  grep -F 'never duplicate' "$doc" >/dev/null \
    && ok || fail "review transport doc missing duplicate-delivery prohibition: $doc"
done
grep -F 'Transport contract' "$PLUGIN_DOC_ROOT/skills/task-assign/references/workflow.md" >/dev/null \
  && ok || fail "assignment reference missing transport contract"
grep -F 'Use existing grants' "$PLUGIN_DOC_ROOT/skills/task-assign/references/workflow.md" >/dev/null \
  && ok || fail "assignment reference missing existing grant guidance"

echo "session-scheduler smoke tests: $ASSERTIONS passed, 0 failed"
