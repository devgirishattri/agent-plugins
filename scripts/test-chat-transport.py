#!/usr/bin/env python3
"""Both transports against an isolated terminal and deterministic frame changes."""
import argparse
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("--provider", choices=("claude", "codex"))
parser.add_argument("--root", type=Path, default=ROOT, help="Run against an extracted baseline")
parser.add_argument("--terminal", action="store_true", help="Also run a private tmux PTY")
args, test_args = parser.parse_known_args()
sources = {"claude": args.root / "plugins/session-chat/scripts",
           "codex": args.root / "codex/plugins/session-chat/scripts"}
if args.provider:
    sources = {args.provider: sources[args.provider]}

# No command in this emulator can reach a server. Cursor, visible rows, target
# identity and interpreted keys can vary independently of an acknowledged write.
TMUX = r'''#!/usr/bin/env bash
[ "$1" != -u ] || shift
state=$HOME/state
before= after= glyph=› cmd=codex width=40 y=2 height=6 active=1 pid=202
target="%2" origin="%1" sync=0 managed=::: mode=0 dead=0 zoom=0 focus=1
looks=$(cat "$HOME/looks" 2>/dev/null || echo 0)
if [ "$SCENARIO" = swapped ] && [ "$looks" -ge 3 ]; then : > "$HOME/swapped"; fi
if [ "$RUNTIME" = claude ] || [ -e "$HOME/swapped" ]; then glyph=❯; cmd=claude; height=8; fi
[ -f "$state" ] && after=$(cat "$state")
# The sender reserves the wake between its first two looks at the pane.
if [[ "$SCENARIO" = late-* ]] && compgen -G "$HOME/mail/deliveries/.wake-*" > /dev/null; then : > "$HOME/reserved"; fi
case "$SCENARIO" in
 draft) before="human draft" ;;
 starting|swapped) [ "$looks" -ge 3 ] || before="human draft" ;;
 trust) before="1. Trust plugins" ;;
 partial) before="[from:executor pane:%" ;;
 busy) busy="esc to interrupt" ;;
 stop) busy="esc to stop" ;;
 approval) busy="Approval needed" ;;
 healthy) busy="I updated the trust handling." ;;
 synchronized) sync=1 ;;
 no-sync-flag) sync=- ;;
 busy-gap) busy=$'Working \033[1mesc\033[0;2m to interrupt\033[0m'; y=3 ;;
 busy-wrap) busy=$'Working (12s · esc to\n  interrupt)'; y=3 ;;
 busy-word) busy=$'Working (12s · esc to inter\n  rupt)'; y=3 ;;
 busy-stop) busy=$'Working (12s · esc to st\nop)'; y=3 ;;
 busy-queue) busy=$'Working esc to interrupt\n\nQueued: next task'; y=4; height=8 ;;
 sync-after) [ -f "$state" ] && sync=1 ;;
 binary) cmd=codex-aarch64-a ;;
 agent-shell) cmd=codex-shell ;;
 node) cmd=node ;;
 managed-node) cmd=node; managed="$PEER:claude:claude:sample" ;;
 stale-node) cmd=node; managed="$PEER:claude:codex:sample" ;;
 managed-version) cmd=2.1.156; managed="$PEER:claude:claude:sample" ;;
 version) cmd=1.2.3 ;;
 plain-hint) before="Explain this codebase" ;;
 spaces|older-spaces) before="  " ;;
 active) [ -f "$HOME/transcript" ] && busy="esc to interrupt" ;;
 active-wrap) if [ -f "$HOME/transcript" ]; then busy=$'Working esc to inter\nrupt'; y=3; fi ;;
 active-staged) [ -f "$HOME/transcript" ] && busy="esc to interrupt" ;;

 setup) busy="Hook Settings"; before="1. Enable" ;;
 multiline) before="[Pasted text #1]" ;;
 hidden) active=0 ;;
 zoomed) focus=0; zoom=1 ;;
 copy) mode=1 ;;
 dead) dead=1 ;;
 resize) [ -n "$after" ] && width=36 ;;
 reconnect) [ -n "$after" ] && pid=303 ;;
 change) [ -e "$HOME/viewed" ] && before="human draft" ;;
 late-draft) [ ! -e "$HOME/reserved" ] || before="human draft" ;;
 late-busy) [ ! -e "$HOME/reserved" ] || busy="esc to interrupt" ;;
 late-reconnect) [ ! -e "$HOME/reserved" ] || pid=303 ;;
 split) if [ -n "$after" ] && [ ! -e "$HOME/viewed" ]; then after=${after:0:9}; fi ;;
 wrap) if [ -n "$after" ]; then after="${after:0:9}"$'\n'"${after:9}"; fi ;;
esac
text="$before$after"
x=$((2+${#text}))
if [ -f "$HOME/frame" ]; then
  width="$COLS"; height="${ROWS:-24}"; x="$X"; y="$Y"
  if [ -n "$after" ]; then
    x=$((2+${#after}))
    [ "$RUNTIME" != codex ] || y=$((y-1))
  fi
fi
case "$1" in
 list-panes)
  case "${!#}" in
   '#{pane_pid} #{pane_id}') echo "$DRIVER $origin";;
   $'#{pane_id}\t#{@name}') printf '%s\t%s\n' "$target" "$PEER";;
   *) printf '%s\t%s\t0\t%s\t/tmp\n' "$PEER" "$target" "$cmd";;
  esac;;
 display-message)
  case "${!#}" in
   $'#{pane_id}\t#{pane_dead}') printf '%s\t%s\n' "$target" "$dead";;
   '#{pane_id} #{pane_pid} #{pane_dead} #{pane_in_mode} #{cursor_x}'*)
     extra=""
     [[ "${!#}" != *'#{pane_synchronized}'* ]] || extra=" $width $height $zoom $focus $sync"
     echo "$target $pid $dead $mode $x $y$extra";;
   '#{pane_pid} #{@name}') echo "$DRIVER $SENDER";;
   '#{pane_current_command}') echo "$cmd";;
   '#{pane_tty} #{@session_chat_thread}') echo "/dev/sample ${THREAD:-}";;
   '#{pid} #{session_created} #{pane_id} #{pane_pid} #{@name}')
      if [ "$4" = "$origin" ]; then echo "99 1000 $origin $DRIVER $SENDER"
      else echo "99 1000 $target $pid $PEER"; fi;;
   '#{pid} #{session_created} #{pane_id} #{pane_pid} #{@name} '*)
     extra=""
     if [[ "${!#}" = *'#{pane_synchronized}'* ]]; then extra=" $sync $managed"; fi
     case "$SCENARIO" in
       wrong-cursor) x=8 ;;
       spaces|older-spaces|plain-hint) x=2 ;;
     esac
     echo "99 1000 $target $pid $PEER $cmd $width $height $x $y $mode $dead $active $zoom $focus$extra";;
   *) exit 1 ;;
  esac;;
 capture-pane)
  echo $((looks+1)) > "$HOME/looks"
  if [ -f "$HOME/frame" ]; then
    [[ " $* " = *' -N '* && " $* " = *' -e '* ]] || exit 1
    file=frame wake="$after"
    if [ -f "$HOME/transcript" ]; then file=echo; wake=$(cat "$HOME/transcript")
    elif [ -n "$after" ]; then file=staged
    elif [ "$SCENARIO" = repaint ] && [ -f "$HOME/viewed" ]; then file=changed; fi
    while IFS= read -r row; do printf '%s\n' "${row//@wake@/$wake}"; done < "$HOME/$file"
    touch "$HOME/viewed"
    exit 0
  fi
  if [[ "$SCENARIO" = older-* ]]; then
    [[ " $* " != *' -T '* && " $* " = *' -N '* ]] || exit 1
  fi
  if [[ "$SCENARIO" = repaint-* ]] && [ -f "$state" ] && [ ! -f "$HOME/transcript" ]; then
    # The first two captures verify the paste. Then one or every pair differs.
    shot=$(($(cat "$HOME/shots" 2>/dev/null || echo 0) + 1)); echo "$shot" > "$HOME/shots"
    if [ "$shot" = 4 ] || { [ "$SCENARIO" = repaint-always ] && [ "$shot" -gt 4 ]; }; then busy="Status $shot"; fi
  fi
  [ "$SCENARIO" = crop ] && [ -f "$state" ] && { echo "${text: -9}"; exit 0; }
  case "$SCENARIO" in
    lost|prompt|other-id|other-peer|receipt) [ -f "$HOME/transcript" ] && exit 1 ;;
  esac
  if [ -f "$HOME/transcript" ]; then printf '%s %s\n' "$glyph" "$(cat "$HOME/transcript")"
  else printf '%s\n' "${busy:-}"; fi
  if [ -z "$text" ]; then
    case "$SCENARIO" in
      dim|wrong-cursor)
        if [ "$RUNTIME" = codex ]; then text=$'\033[2mExplain this codebase\033[0m'
        else text=$'\033[2mTry "write a test"\033[0m'; fi ;;
      reverse) text=$'\033[7mE\033[0;2mxplain this codebase\033[0m' ;;
      dim-draft) text=$'\033[2mprivate draft\033[0m' ;;
      mixed) text=$'E\033[2mxplain this codebase\033[0m' ;;
    esac
  fi
  footer="? for shortcuts"
  if [ "$SCENARIO" = healthy ]; then
    if [ "$RUNTIME" = codex ]; then footer="gpt-5 high · 95% context left"
    else footer="95% context left"; fi
  fi
  if [ -f "$HOME/transcript" ]; then printf '%s\n' "${busy:-}"; else printf '\n'; fi
  if [ "$SCENARIO" = busy-gap ]; then printf '────\n'; fi
  if [ "$SCENARIO" = bold ] || [ "$SCENARIO" = bold-plain ]; then
    glyph=$'\033[1m'"$glyph"$'\033[0m'
    if [ "$SCENARIO" = bold ]; then text=$'\033[2mExplain this codebase\033[0m'
    else text="Explain this codebase"; fi
  fi
  printf '%s %s\n' "$glyph" "$text"
  case "$SCENARIO" in
    clipped) printf '────\n  ⏵⏵ accept edits on (shift+tab to cycle\n' ;;
    wrapped) printf '────\n  ⏵⏵ bypass permissions on (shift+tab to\n cycle)\n' ;;
    trimmed) printf '────\n  ⏵⏵ bypass permissions on (shift+tab to\ncycle)\n' ;;
    partial-footer) printf '────\n  ⏵⏵ accept edits on (shift+tab\n' ;;
    custom) printf '────\nrepo main\n  ⏵⏵ auto mode on (shift+tab to cycle)\n' ;;
    model) printf '\n  o3 high fast · ~/a project\n' ;;
    *) printf '\n  %s\n' "$footer" ;;
  esac
  if [ -n "$after" ]; then touch "$HOME/viewed"; fi;;
 send-keys)
  if [ "$4" = -l ]; then
    echo paste >> "$HOME/actions"
    printf %s "${!#}" >> "$state"
    [ "$SCENARIO" != failure ] || exit 1
  elif [ "$4" = Enter ]; then
    echo Enter >> "$HOME/actions"
    case "$SCENARIO" in
      swallow) exit 0 ;;
      enter) exit 1 ;;
      active-staged) printf '%s' "$text" > "$HOME/transcript" ;;
      prompt|other-id|other-peer|receipt)
        printf '%s' "$text" > "$HOME/transcript"
        id=${text:6:16}
        file="$SESSION_CHAT_TARGET_MESSAGES_DIR/deliveries/$id"
        case "$SCENARIO" in
          other-id) file="$file-other" ;;
          other-peer) sed 's/:%2:202/:%3:303/' "$file" > "$file.tmp"; mv "$file.tmp" "$file" ;;
          receipt) printf '1767225600000\treceived\t202\n' >> "$file"; exit 0 ;;
        esac
        printf '1767225600000\tsubmitted\tprompt\n' >> "$file" ;;
      *) printf '%s' "$text" > "$HOME/transcript"; : > "$state";;
    esac
  else echo edit >> "$HOME/actions"; fi;;
 *) exit 1;;
esac
exit 0
'''

# One ANSI composer on a real, isolated 40x6 PTY. Keep the cursor on its
# input line and draw the submitted turn above the next empty composer.
COMPOSER = r'''
stty raw -echo
buf= transcript=
render() {
  hint="$buf"
  if [ -z "$buf" ]; then hint=$'\033[2mExplain this codebase\033[0m'; fi
  printf '\033[H\033[2J%s\r\n%s\r\n\033[1m›\033[0m %s\r\n\r\n  ? for shortcuts\033[3;%dH' \
    "$transcript" "${transcript:+esc to interrupt}" "$hint" "$((3+${#buf}))"
}
render
while IFS= read -r -n1 -d '' ch; do
  case "$ch" in
    $'\r'|$'\n') echo "$buf" >> "$1"; transcript="› $buf"; buf="" ;;
    *) buf+="$ch" ;;
  esac
  render
done
'''


def write_script(path, text):
    path.write_text(text)
    path.chmod(0o700)


WAKE = "[chat:0123456789abcdef]"


def enclosed(runtime, width, body, history=(), footer=None):
    """Synthetic cells with the rule, reset, padding and gutter of each TUI."""
    if runtime == "codex":
        rule = "\033[38;2;128;128;128m" + "─" * width
        prompt = "\033[1m\033[39m›\033[0m "
    else:
        rule = "\033[38;5;244m" + "─" * width
        prompt = "\033[39m❯\u00a0"
    if footer is None:
        # At narrow widths a user-defined status occupies several rows.
        footer = ["\033[39m  \033[38;2;88;130;42m~/sample ·",
                  "  feature branch", "  6% used", "  custom text",
                  "  ← for agents    ⚠ 1" if runtime == "codex" else "  ⏵⏵ auto mode on"]
    return "\n".join([*history, rule, prompt + body, "\033[0m" + rule, *footer, ""])


def shaded(width, *body, history=()):
    """Codex shades the input when it knows the terminal color."""
    pad = " " * width
    shade = "\033[38;2;0;0;0m\033[48;2;244;244;244m"
    rows = [row + " " * (width - len(re.sub(r"\033\[[0-9;]*m", "", row)) - 2) for row in body]
    return "\n".join([*history, shade + pad, "\033[1m›\033[0m" + shade + " " + rows[0],
                      *("  " + row for row in rows[1:]), pad,
                      "\033[39m\033[49m  ~/sample · custom text", "  ← for agents    ⚠ 1", ""])


def suggestion(width):
    hint = "Try this new command"
    return "\033[2m" + hint + "\033[0m" + " " * (width - len(hint) - 2)


class Transport(unittest.TestCase):
    def fixture(self, scenario, provider, sender="executor", peer="reviewer"):
        temp = tempfile.TemporaryDirectory(dir="/tmp", prefix="wake-")
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        write_script(home / "tmux", TMUX)
        # Only the wait for a new Codex sleeps a whole second. Make it quick.
        write_script(home / "sleep", '''#!/bin/sh
[ "$1" = 1 ] || exec /bin/sleep "$@"
find "$HOME/mail" -name '*.wake' >> "$HOME/locked"
exec /bin/sleep 0.01
''')
        # One Codex runs in the foreground of the pane. Two others are stopped,
        # one of them in the same process group.
        write_script(home / "ps", '''#!/bin/sh
[ "$1" = -t ] || exec /bin/ps "$@"
[ "$RUNTIME" = codex ] && [ ! -e "$HOME/swapped" ] || exit 1
echo " 4343  4343  4240 T    codex"
echo " 4444  4240  4240 T+   codex"
echo " 4242  4240  4240 Sl+  /sample apps/codex"
''')
        write_script(home / "date", '#!/bin/sh\ncase "$1" in +%s) echo 1767225600 ;; *) exec /bin/date "$@" ;; esac\n')
        # By default the session is known and Codex refuses the queued wake.
        write_script(home / "codex", "#!/bin/sh\nexit 1\n")
        env = dict(PATH=str(home) + os.pathsep + os.environ["PATH"], HOME=str(home), TMPDIR=str(home),
                   THREAD="99:1000:%2:202:4242 01234567-89ab-7def-8123-456789abcdef",
                   TMUX_TMPDIR=str(home), TMUX="fake", TMUX_PANE="%1", SENDER=sender, PEER=peer,
                   SESSION_CHAT_TARGET_MESSAGES_DIR=str(home / "mail"), SESSION_CHAT_VERIFY_TIMEOUT_MS="100",
                   SESSION_CHAT_SUBMIT_VERIFY_MS="50", SESSION_CHAT_SETTLE_MS="0",
                   SESSION_CHAT_SUBMIT_RETRY_DELAY_MS="1", SESSION_CHAT_RETRY_BACKOFF_MS="1",
                   RUNTIME="codex" if provider == "claude" else "claude",
                   SCENARIO=scenario, DRIVER=str(os.getpid()))
        return home, env

    def send(self, scripts, env, dispatch=False):
        home = Path(env["HOME"])
        if dispatch:
            path = home / "task.md"
            path.write_text("private-probe\nsecond line")
            command = ["bash", str(scripts / "dispatch-to-session.sh"), env["PEER"], str(path)]
        else:
            command = ["bash", str(scripts / "send-message.sh"), env["PEER"], "private-probe"]
        return subprocess.run(command, env=env, capture_output=True, text=True, timeout=30)

    @staticmethod
    def actions(home):
        path = home / "actions"
        return path.read_text().splitlines() if path.exists() else []

    def assert_durable(self, home, env, result, status):
        self.assertEqual(result.returncode, status, result)
        match = re.search(r"^Message id: ([a-f0-9]{16})$", result.stdout, re.M)
        self.assertIsNotNone(match, result)
        uid = match[1]
        store = home / "mail"
        rows = (store / "queue" / (env["PEER"] + ".tsv")).read_text().splitlines()
        self.assertEqual(sum(row.startswith(uid + "\t") for row in rows), 1)
        for path in [store / "deliveries" / uid, store / "sent-log.tsv", *(store / "archive").glob("*.tsv")]:
            self.assertNotIn("private-probe", path.read_text())
        self.assertNotIn("private-probe", result.stdout + result.stderr)
        return uid

    def test_control(self):
        # Reproducible before and after. No comparison relies only on strings
        # introduced by the fix.
        for provider, scripts in sources.items():
            home, env = self.fixture("healthy", provider)
            result = self.send(scripts, env)
            self.assertEqual(result.returncode, 0, result)
            self.assertEqual(self.actions(home), ["paste", "Enter"])

    def test_classifier_copies(self):
        # The two plugins install independently. Keep both copies identical.
        for scripts in sources.values():
            workspace = scripts.parents[1] / "session-workspace/scripts"
            self.assertEqual((scripts / "composer.py").read_bytes(), (workspace / "composer.py").read_bytes())

    def test_enclosed_submit(self):
        for provider, scripts in sources.items():
            home, env = self.fixture("hidden", provider)
            runtime = env["RUNTIME"]
            codex = runtime == "codex"
            width = 80 if codex else 30
            env.update(COLS=str(width), X="2", Y="3")
            prefix = "› " if codex else "❯\u00a0"
            history = [prefix + "Review hooks", ""]
            (home / "frame").write_text(enclosed(runtime, width, suggestion(width), history))
            # Typing the first character in Codex can add a footer line
            # and move the entire composer up without resizing the pane.
            staged = enclosed(runtime, width, "@wake@   ", history[:1] if codex else history)
            (home / "staged").write_text(staged + ("  status\n" if codex else ""))
            echoed = [prefix + "@wake@   ", "Working · esc to interrupt"]
            (home / "echo").write_text(enclosed(runtime, width, suggestion(width), echoed))
            result = self.send(scripts, env)
            uid = self.assert_durable(home, env, result, 0)
            self.assertEqual(self.actions(home), ["paste", "Enter"], result)
            self.assertEqual((home / "transcript").read_text(), f"[chat:{uid}]")
            self.assertIn("Submitted", result.stdout)

    def check_frame(self, scripts, home, env, chat, workspace, check_ready=False):
        (home / "viewed").unlink(missing_ok=True)
        frame = subprocess.run(
            ["bash", "-cu", 'source "$1"; wake_frame %2 reviewer 99:1000:%2:202 "$2"; '
             'echo "$FRAME_STATE $FRAME_EMPTY $FRAME_TRANSCRIPT"', "_", str(scripts / "lib.sh"), WAKE],
            env=env, capture_output=True, text=True, check=True, timeout=10)
        self.assertEqual(frame.stdout.strip(), chat)
        agent = scripts.parents[1] / "session-workspace/scripts/agent-pane.py"
        for verb in (("status", "ready") if check_ready else ("status",)):
            (home / "viewed").unlink(missing_ok=True)
            command = ["python3", "-B", str(agent), verb, "--pane-id", "%2"]
            if verb == "ready":
                command.extend(["--timeout", "0"])
            result = subprocess.run(command, env=dict(env, SESSION_WORKSPACE_AGENT_READY_SETTLE_MS="0"),
                                    text=True, capture_output=True, timeout=10)
            self.assertNotIn("fixture-probe", result.stdout + result.stderr)
            expected = 0
            if verb == "ready" and workspace != "ready":
                expected = 2 if env["SCENARIO"] == "dead" else 1
            self.assertEqual(result.returncode, expected, result)
            if verb == "status":
                self.assertEqual(result.stdout.strip(), workspace)
        self.assertEqual(self.actions(home), [])

    def test_enclosed_frames(self):
        for provider, scripts in sources.items():
            home, env = self.fixture("healthy", provider)
            runtime = env["RUNTIME"]
            env.update(COLS="40", X="2", Y="1")
            for body, x, chat, workspace in (
                    ("", 2, "EMPTY 1 0", "ready"),
                    (WAKE + "   ", 25, "EXACT 0 0", "draft"),
                    (WAKE + "x", 25, "UNSUBMITTED 0 0", "draft"),
                    ("\033[2m[Pasted text #1]", 2, "PLACEHOLDER 0 0", "draft"),
                    ("fixture-probe", 2, "DRAFT 0 0", "draft"),
                    (" " * 23, 2, "EMPTY 1 0", "ready"),  # painted blanks after submission
                    (" " * 23, 5, "DRAFT 0 0", "draft"),
                    ("\n  fixture-probe", 2, "DRAFT 0 0", "draft"),
                    ("\033[38;2;2;2;2mfixture-probe", 2, "DRAFT 0 0", "draft"),
                    ("\033[38;5;2mfixture-probe", 2, "DRAFT 0 0", "draft"),
                    ("f\033[2mixture-probe", 2, "DRAFT 0 0", "draft"),
                    (suggestion(40), 3, "DRAFT 0 0", "draft")):
                with self.subTest(provider=provider, body=body, x=x):
                    env.update(X=str(x))
                    (home / "frame").write_text(enclosed(runtime, 40, body))
                    self.check_frame(scripts, home, env, chat, workspace)

    def test_clipped_progress(self):
        # In six rows the interrupt key, or even part of the elapsed
        # time, can be clipped. Older transcript words are not UI.
        for provider, scripts in sources.items():
            home, env = self.fixture("healthy", provider)
            env.update(RUNTIME="codex", COLS="40", X="2", Y="3", ROWS="6")
            progress = "• \033[2mChecking the latest work "
            for history, busy in (
                    (["", progress + "(8m 32s • \033[0;1me\033[0m…"], True),
                    (["", progress + "(11m 1…"], True),
                    (["", "• Checked the latest work"], False),
                    (["Hook settings · esc to interrupt", "• Done"], False)):
                with self.subTest(provider=provider, history=history):
                    (home / "frame").write_text(enclosed("codex", 40, suggestion(40), history, ["  ? for shortcuts"]))
                    self.check_frame(scripts, home, env, "BUSY 1 0" if busy else "EMPTY 1 0",
                                     "busy" if busy else "ready", check_ready=True)

    def test_completed_codex_output(self):
        summary = "• All checks passed (12s • 3 skipped)"
        done = "▸ Worked for 15s"
        for provider, scripts in sources.items():
            home, env = self.fixture("healthy", provider)
            env.update(RUNTIME="codex", COLS="80", X="2")
            for history, body, chat, workspace in (
                    ([summary, done], suggestion(80), "EMPTY 1 0", "ready"),
                    (["• All checks passed (12s • 3 tests skipped)", done], "", "EMPTY 1 0", "ready"),
                    (["• All checks passed (12s • 3 skipped, 0 failed)", done], "", "EMPTY 1 0", "ready"),
                    ([summary, "• Done.", done], "", "EMPTY 1 0", "ready"),
                    ([summary, done], "fixture-probe", "DRAFT 0 0", "draft"),
                    ([summary, done], "\n  fixture-probe", "DRAFT 0 0", "draft"),
                    ([summary, "  " + done], "", "BUSY 1 0", "busy"),
                    ([summary, "▸ Worked for 1…"], "", "BUSY 1 0", "busy"),
                    ([summary, "  └ Tip: try a command"], "", "BUSY 1 0", "busy"),
                    ([summary, done, "• Queued follow-up inputs", "  ↳ Next"], "", "BUSY 1 0", "busy"),
                    ([summary, "• Messages to be submitted after next tool call", done], "", "BUSY 1 0", "busy"),
                    (["• Working (12s • 3 skipped", done], "", "BUSY 1 0", "busy"),
                    (["• Working (12s • 3  )", done], "", "BUSY 1 0", "busy"),
                    (["• Working (12s • esc to interrupt)", done], "", "BUSY 1 0", "busy"),
                    (["• Working (12s • esc to inter", "  rupt)", done], "", "BUSY 1 0", "busy"),
                    (["• Working (12s • esc to…", done], "", "BUSY 1 0", "busy"),
                    ([summary, "• Working (12s • esc to stop)", done], "", "BUSY 1 0", "busy"),
                    ([summary, "• Working (esc to inter", "  rupt)", done], "", "BUSY 1 0", "busy"),
                    ([summary, "• Reading".ljust(79, ".") + "…", done], "", "BUSY 1 0", "busy"),
                    ([summary, done, "◦ Checking (11m 1…", "  └ Tip: try a command"], "", "BUSY 1 0", "busy")):
                with self.subTest(provider=provider, history=history, body=body):
                    env.update(Y=str(len(history) + 1))
                    (home / "frame").write_text(enclosed("codex", 80, body, history))
                    self.check_frame(scripts, home, env, chat, workspace, check_ready=True)

    def test_gray_hint(self):
        # The light themes of Claude draw the hint in gray, without faint.
        gray = "\033[38;5;240m"
        for provider, scripts in sources.items():
            home, env = self.fixture("healthy", provider)
            for runtime, body, x, empty in (
                    ("claude", gray + 'Try "edit sample.py"\033[39m', 2, True),
                    ("claude", '\033[90mTry "edit sample.py"\033[39m', 2, True),
                    ("claude", gray + "run the checks again\033[39m", 2, True),
                    ("claude", 'Try "edit sample.py"', 2, False),  # typed, cursor at Home
                    ("claude", gray + 'Try "edit\033[39m sample.py"', 2, False),
                    ("claude", 'T' + gray + 'ry "edit sample.py"\033[39m', 2, False),
                    ("claude", gray + 'Try "edit sample.py"\033[39m', 8, False),
                    ("claude", "\033[38;5;63m/compact\033[39m", 2, False),
                    ("claude", "\033[48;5;240mfixture-probe\033[49m", 2, False),
                    ("codex", gray + "Ask Codex to do anything\033[39m", 2, False)):
                with self.subTest(provider=provider, runtime=runtime, body=body, x=x):
                    env.update(RUNTIME=runtime, COLS="40", X=str(x), Y="1")
                    (home / "frame").write_text(enclosed(runtime, 40, body))
                    self.check_frame(scripts, home, env, "EMPTY 1 0" if empty else "DRAFT 0 0",
                                     "ready" if empty else "draft")

    def test_shaded_input(self):
        hint = "\033[2mAsk Codex to do anything\033[0m\033[38;2;0;0;0m\033[48;2;244;244;244m"
        for provider, scripts in sources.items():
            home, env = self.fixture("healthy", provider)
            env.update(RUNTIME="codex", COLS="40", X="2", Y="1")
            for rows, x, chat, workspace in (
                    ([hint], 2, "EMPTY 1 0", "ready"),
                    ([""], 2, "EMPTY 1 0", "ready"),
                    ([WAKE], 25, "EXACT 0 0", "draft"),
                    (["fixture-probe"], 2, "DRAFT 0 0", "draft"),
                    # A draft can start with blank lines. The cursor is on the first.
                    (["", "fixture-probe"], 2, "DRAFT 0 0", "draft"),
                    (["", "", "fixture-probe"], 2, "DRAFT 0 0", "draft"),
                    (["", ""], 2, "DRAFT 0 0", "draft")):
                with self.subTest(provider=provider, rows=rows):
                    env.update(X=str(x))
                    (home / "frame").write_text(shaded(40, *rows))
                    self.check_frame(scripts, home, env, chat, workspace)
            env.update(X="2", Y="2")
            (home / "frame").write_text(shaded(40, hint, history=["• Working (8s • esc to interrupt)"]))
            self.check_frame(scripts, home, env, "BUSY 1 0", "busy")

    def test_busy_status_children(self):
        def clipped(row):
            return row.ljust(79, ".") + "…"
        for provider, scripts in sources.items():
            home, env = self.fixture("healthy", provider)
            for runtime, history, busy in (
                    ("codex", ["• Working (8s • esc to interrupt)", "  Reading files"], True),
                    ("codex", ["• Working (11m 1…", "  Reading files"], True),
                    ("codex", ["• Working (8s • esc to interrupt)", "• Queued follow-up inputs",
                               "  ↳ Then run the checks", "    shift+← edit last queued message"], True),
                    ("codex", [clipped("• Reading the plan"), "  └ Tip: try a command"], True),
                    ("codex", [clipped("• Reading the plan"), "• Messages to be submitted after next tool call",
                               "  ↳ Then run the checks"], True),
                    # Codex clips finished rows too. Its status comes after them.
                    ("codex", [clipped("• Ran git status"), "• Working (8s • esc to interrupt)"], True),
                    ("codex", [clipped("• Ran git status"), "  └ (no output)", "• Done"], False),
                    ("codex", [clipped("• Exited (status 1) git diff"), "", "▸ Worked for 8s"], False),
                    ("codex", [clipped("• Open the sample page"), "", "■ Conversation interrupted"], False),
                    ("codex", ["• Ran python3 -c 'print(1, 2, …", "• All pass (12 tests • 3 skipped)"], False),
                    ("codex", ["• Open the More (…) menu, then page (2…).", "• Done"], False),
                    # Transcript prose is indented, so quoted UI text is not live.
                    ("codex", ["• The pane showed this text:", "  • Working (8s • esc to interrupt)",
                               "  Review hooks", "  Worked for 8s"], False),
                    ("claude", ["● The pane showed this text:", "  ✻ Thinking… (2m 0s)",
                                "  Trust this folder?", "✻ Baked for 8s"], False),
                    ("claude", ["✻ Thinking… (2m 0s)", "  Tip: try a", "  command"], True),
                    ("claude", ["✳ Thinking… (esc to interrupt)", "  ☐ Run checks"], True),
                    ("claude", ["✻ Thought for 2m 0s", "  Tip: try a command"], False)):
                with self.subTest(provider=provider, history=history):
                    env.update(RUNTIME=runtime, COLS="80", X="2", Y=str(len(history) + 1))
                    (home / "frame").write_text(enclosed(runtime, 80, suggestion(80), history))
                    self.check_frame(scripts, home, env, "BUSY 1 0" if busy else "EMPTY 1 0",
                                     "busy" if busy else "ready")

    def test_busy_animation(self):
        for provider, scripts in sources.items():
            home, env = self.fixture("repaint", provider)
            env.update(RUNTIME="codex", COLS="80", X="2", Y="3")
            for name, seconds in (("frame", 8), ("changed", 9)):
                history = ["› " + WAKE, f"• Working ({seconds}s • esc to interrupt)"]
                (home / name).write_text(enclosed("codex", 80, suggestion(80), history))
            self.check_frame(scripts, home, env, "BUSY 1 1", "busy")
            # Claude also turns its prompt mark gray until the turn ends.
            env.update(RUNTIME="claude")
            for name, seconds in (("frame", 8), ("changed", 9)):
                history = ["❯\u00a0" + WAKE, f"✻ Thinking… ({seconds}s)"]
                (home / name).write_text(enclosed("claude", 80, "", history).replace(
                    "\033[39m❯\u00a0", "\033[38;5;248m❯\u00a0\033[39m"))
            self.check_frame(scripts, home, env, "BUSY 1 1", "busy")

    def test_parser_unavailable(self):
        for provider, scripts in sources.items():
            home, env = self.fixture("healthy", provider)
            write_script(home / "python3", "#!/bin/sh\nexit 127\n")
            result = self.send(scripts, env)
            self.assert_durable(home, env, result, 0)
            self.assertIn("blocked: UNKNOWN", result.stdout)
            self.assertEqual(self.actions(home), [])

    def test_enclosed_blockers(self):
        for provider, scripts in sources.items():
            home, env = self.fixture("healthy", provider)
            runtime = env["RUNTIME"]
            env.update(COLS="40", X="2", Y="3")
            for case, title, state, workspace in (
                    ("healthy", "Transcript", "EMPTY 1 0", "ready"),
                    ("healthy", "Working · esc to interrupt", "BUSY 1 0", "busy"),
                    ("healthy", "Trust this project?", "TRUST 0 0", "trust"),
                    ("repaint", "", "MOVING 0 0", "draft"),
                    ("copy", "", "HIDDEN 0 0", "unknown"),
                    ("synchronized", "", "SYNCHRONIZED 0 0", "unknown")):
                with self.subTest(provider=provider, case=case, title=title):
                    env.update(SCENARIO=case)
                    (home / "frame").write_text(enclosed(runtime, 40, suggestion(40), ["", title]))
                    (home / "changed").write_text(enclosed(runtime, 40, "fixture-probe", ["", title]))
                    self.check_frame(scripts, home, env, state, workspace, check_ready=True)

    def test_role_directions(self):
        roles = ("orchestrator", "executor", "reviewer")
        for provider, scripts in sources.items():
            for index, sender in enumerate(roles):
                for dispatch in (False, True):
                    peer = roles[(index + (1 if dispatch else -1)) % len(roles)]
                    with self.subTest(provider=provider, sender=sender, peer=peer):
                        home, env = self.fixture("healthy", provider, sender, peer)
                        result = self.send(scripts, env, dispatch)
                        self.assertEqual(self.actions(home), ["paste", "Enter"])
                        uid = self.assert_durable(home, env, result, 0)
                        self.assertEqual((home / "transcript").read_text(), f"[chat:{uid}]")
                        self.assertIn("Submitted", result.stdout)

    def test_never_type_into_ambiguous_input(self):
        for provider, scripts in sources.items():
            for i, case in enumerate(("draft", "partial", "multiline", "trust", "setup", "busy",
                                      "zoomed", "copy", "dead", "stop", "approval")):
                with self.subTest(provider=provider, case=case):
                    home, env = self.fixture(case, provider)
                    env["SESSION_CHAT_SKIP_VERIFY"] = "1"
                    result = self.send(scripts, env, i % 2)
                    self.assertEqual(self.actions(home), [])
                    self.assert_durable(home, env, result, 0)
                    self.assertIn("blocked", result.stdout)
                    health = subprocess.run(["bash", str(scripts / "pane-health.sh"), env["PEER"]],
                                            env=env, text=True, capture_output=True, check=True, timeout=15)
                    self.assertNotIn("\tok", health.stdout)
                    self.assertNotIn("human draft", health.stdout)

    def test_new_codex_finishes_its_start_animation(self):
        bound = "99:1000:%2:202:4242 01234567-89ab-7def-8123-456789abcdef"
        for provider, scripts in sources.items():
            for case, runtime, thread, keys in (
                    ("starting", "codex", "", ["paste", "Enter"]), ("draft", "codex", "", []),
                    ("starting", "codex", bound, []), ("starting", "claude", "", []),
                    # Another program takes over the pane during the wait.
                    ("swapped", "codex", "", [])):
                with self.subTest(provider=provider, case=case, runtime=runtime, thread=thread):
                    home, env = self.fixture(case, provider)
                    write_script(home / "codex", '#!/bin/sh\ntouch "$HOME/queued"\n')
                    result = self.send(scripts, dict(env, RUNTIME=runtime, THREAD=thread))
                    self.assert_durable(home, env, result, 0)
                    self.assertEqual(self.actions(home), keys)
                    self.assertEqual((home / "queued").exists(), bool(thread))
                    # Other senders can use the wake lock during the wait.
                    waited = home / "locked"
                    self.assertEqual(waited.read_text() if waited.exists() else None,
                                     "" if runtime == "codex" and not thread else None)

    def test_repaint_before_enter(self):
        for provider, scripts in sources.items():
            for case, keys, status in (("repaint-once", ["paste", "Enter"], 0), ("repaint-always", ["paste"], 4)):
                with self.subTest(provider=provider, case=case):
                    home, env = self.fixture(case, provider)
                    result = self.send(scripts, env)
                    self.assertEqual(self.actions(home), keys, result)
                    self.assert_durable(home, env, result, status)

    def test_codex_queue_when_the_wake_cannot_be_typed(self):
        session = "01234567-89ab-7def-8123-456789abcdef"
        bound = f"99:1000:%2:202:4242 {session} /sample/codex home"
        for provider, scripts in sources.items():
            for case, runtime, thread, queued in (
                    ("draft", "codex", bound, True), ("copy", "codex", bound, True), ("synchronized", "codex", bound, True),
                    ("busy", "codex", bound, False), ("healthy", "codex", bound, False), ("draft", "claude", bound, False),
                    # An npm install runs Codex below node.
                    ("node", "codex", bound, True),
                    # Another Codex took over the surviving shell.
                    ("draft", "codex", bound.replace(":4242", ":4343"), False),
                    ("draft", "codex", bound.replace(":4242", ":4444"), False),
                    # The last look before typing finds another state.
                    ("late-draft", "codex", bound, True), ("late-busy", "codex", bound, False),
                    ("late-reconnect", "codex", bound, False)):
                with self.subTest(provider=provider, case=case, runtime=runtime, thread=thread):
                    home, env = self.fixture(case, provider)
                    write_script(home / "codex", '#!/bin/sh\nprintf "%s|" "$CODEX_HOME" "$@" >> "$HOME/queued"\n')
                    result = self.send(scripts, dict(env, RUNTIME=runtime, THREAD=thread))
                    uid = self.assert_durable(home, env, result, 0)
                    self.assertEqual(self.actions(home), ["paste", "Enter"] if case == "healthy" else [])
                    log = home / "queued"
                    wanted = f"/sample/codex home|queue|--thread|{session}|--message|[chat:{uid}]|"
                    self.assertEqual(log.read_text() if log.exists() else "", wanted if queued else "")

    def test_uncertain(self):
        for provider, scripts in sources.items():
            for i, case in enumerate(("crop", "failure", "resize", "reconnect", "change", "wrap",
                                      "swallow", "enter", "lost", "split")):
                with self.subTest(provider=provider, case=case):
                    home, env = self.fixture(case, provider)
                    result = self.send(scripts, env, i % 2)
                    wanted = ["paste", "Enter"] if case in ("swallow", "enter", "lost", "split") else ["paste"]
                    self.assertEqual(self.actions(home), wanted)
                    uid = self.assert_durable(home, env, result, 0 if case == "split" else 4)
                    if case == "split":
                        self.assertEqual((home / "transcript").read_text(), f"[chat:{uid}]")
                    if case in ("lost", "swallow"):
                        # A now-blank frame or a fresh sender process cannot
                        # dismiss an unresolved wake from the previous send.
                        (home / "state").write_text("")
                        second = self.send(scripts, dict(env, SCENARIO="healthy"), True)
                        self.assertEqual(self.actions(home), wanted)
                        self.assertIn(uid, second.stdout)
                        self.assert_durable(home, env, second, 0)

    def test_screen_guards(self):
        # A screen classification exercises the actual foreground, glyph,
        # cursor, footer, and visibility checks without sending any keys.
        cases = {
            "codex": ("dim", "bold", "reverse", "model", "binary", "older-idle"),
            "claude": ("dim", "clipped", "wrapped", "trimmed", "custom", "managed-node", "managed-version"),
        }
        blocked = {
            "codex": ("dim-draft", "mixed", "wrong-cursor", "plain-hint", "spaces",
                      "bold-plain", "busy-gap", "busy-word", "busy-queue", "older-spaces",
                      "managed-node", "agent-shell", "synchronized", "no-sync-flag"),
            "claude": ("node", "stale-node", "version", "partial-footer", "spaces", "busy-wrap", "busy-stop"),
        }
        for provider, scripts in sources.items():
            for runtime, allowed in cases.items():
                for case in (*allowed, *blocked[runtime]):
                    with self.subTest(provider=provider, case=case, runtime=runtime):
                        home, env = self.fixture(case, provider)
                        env["RUNTIME"] = runtime
                        frame = subprocess.run(
                            ["bash", "-cu", 'source "$1"; wake_frame %2 reviewer 99:1000:%2:202; '
                             'echo "$FRAME_STATE $FRAME_EMPTY"',
                             "_", str(scripts / "lib.sh")], check=True, env=env, capture_output=True, text=True)
                        self.assertEqual(frame.stdout.strip().startswith("EMPTY "), case in allowed, frame)
                        if case.startswith("busy-"):
                            self.assertEqual(frame.stdout.strip(), "BUSY 1", frame)
                        if case == "older-spaces":
                            self.assertEqual(frame.stdout.strip(), "DRAFT 0", frame)
                        self.assertEqual(self.actions(home), [])

    def test_submission_evidence(self):
        for provider, scripts in sources.items():
            for case in ("active", "active-wrap", "prompt", "other-id", "other-peer", "receipt", "active-staged", "sync-after"):
                with self.subTest(provider=provider, case=case):
                    home, env = self.fixture(case, provider)
                    result = self.send(scripts, env)
                    wanted = ["paste"] if case == "sync-after" else ["paste", "Enter"]
                    self.assertEqual(self.actions(home), wanted)
                    submitted = case in ("active", "active-wrap", "prompt")
                    self.assert_durable(home, env, result, 0 if submitted else 4)
                    self.assertEqual("Submitted" in result.stdout, submitted, result)

    @unittest.skipUnless(args.terminal, "pass --terminal for private tmux")
    def test_terminal(self):
        for provider, scripts in sources.items():
            home, env = self.fixture("healthy", provider)
            socket = str(home / "s")
            clean = dict(PATH=os.environ["PATH"], HOME=str(home), TMUX_TMPDIR=str(home), TMPDIR=str(home))
            cmd = ["tmux", "-S", socket, "-u", "-f", "/dev/null"]
            self.addCleanup(subprocess.run, cmd + ["kill-server"], env=clean, capture_output=True)
            pane = subprocess.check_output(cmd + ["new-session", "-d", "-x", "40", "-y", "6",
                                                 "-P", "-F", "#{pane_id}", "/bin/bash", "-c",
                                                 COMPOSER, "_", str(home / "typed")], env=clean, text=True).strip()
            subprocess.run(cmd + ["set-option", "-p", "-t", pane, "@name", "reviewer"], env=clean, check=True)
            # The test driver is the projected sender. Route ALL other calls
            # through the private socket, projecting only the foreground label.
            shim = r'''#!/usr/bin/env bash
case "$1|${!#}" in
 'list-panes|#{pane_pid} #{pane_id}') echo "$DRIVER %99"; exit 0 ;;
 'display-message|#{pane_pid} #{@name}') echo "$DRIVER executor"; exit 0 ;;
 'display-message|#{pid} #{session_created} #{pane_id} #{pane_pid} #{@name}')
   if [ "$4" = %99 ]; then echo "99 1000 %99 $DRIVER executor"; exit 0; fi ;;
esac
if [ "$1" = display-message ]; then
  fmt="${!#}"
  set -- "$1" "$2" "$3" "$4" "${fmt//'#{pane_current_command}'/codex}"
fi
exec '''
            write_script(home / "tmux", shim + shlex.join([shutil.which("tmux"), "-S", socket, "-u"]) + ' "$@"\n')
            env.update(TMUX=socket + ",1,0", TMUX_PANE="%99", SESSION_CHAT_VERIFY_TIMEOUT_MS="2000",
                       SESSION_CHAT_SUBMIT_VERIFY_MS="1500")
            deadline = time.monotonic() + 5
            while b"shortcuts" not in subprocess.check_output(cmd + ["capture-pane", "-t", pane, "-p"], env=clean):
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.05)
            # A different window stays selected throughout the send.
            subprocess.run(cmd + ["new-window", "-n", "foreground", "cat"], env=clean, check=True)
            active = cmd + ["display-message", "-p", "-t", pane, "#{window_active}"]
            self.assertEqual(subprocess.check_output(active, env=clean).strip(), b"0")
            result = self.send(scripts, env, True)
            self.assertEqual(subprocess.check_output(active, env=clean).strip(), b"0")
            uid = self.assert_durable(home, env, result, 0)
            screen = subprocess.check_output(cmd + ["capture-pane", "-p", "-t", pane, "-N", "-T"], env=clean)
            self.assertIn("Submitted", result.stdout, (result, screen))
            self.assertEqual((home / "typed").read_text(), f"[chat:{uid}]\n")

            # A real synchronized window would copy even a targeted tmux
            # literal and Enter to a sibling. Use a second disposable sink.
            subprocess.run(cmd + ["resize-window", "-t", pane, "-x", "81"], env=clean, check=True)
            sibling = subprocess.check_output(cmd + ["split-window", "-h", "-d", "-t", pane,
                                                      "-P", "-F", "#{pane_id}", "cat"], env=clean, text=True).strip()
            subprocess.run(cmd + ["set-window-option", "-t", pane, "synchronize-panes", "on"],
                           env=clean, check=True)
            second = self.send(scripts, env)
            self.assert_durable(home, env, second, 0)
            self.assertIn("SYNCHRONIZED", second.stdout)
            self.assertEqual((home / "typed").read_text(), f"[chat:{uid}]\n")
            self.assertFalse(subprocess.check_output(cmd + ["capture-pane", "-p", "-t", sibling], env=clean).strip())


if __name__ == "__main__":
    unittest.main(argv=["transport", *test_args], verbosity=2)
