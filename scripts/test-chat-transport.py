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
state=$HOME/state
before= after= glyph=› cmd=codex width=40 y=2 height=6 active=1 pid=202
target="%2" origin="%1" sync=0 managed=:::
if [ "$RUNTIME" = claude ]; then glyph=❯; cmd=claude; height=8; fi
[ -f "$state" ] && after=$(cat "$state")
case "$SCENARIO" in
 draft) before="human draft" ;;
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
 resize) [ -n "$after" ] && width=36 ;;
 reconnect) [ -n "$after" ] && pid=303 ;;
 change) [ -e "$HOME/viewed" ] && before="human draft" ;;
 split) if [ -n "$after" ] && [ ! -e "$HOME/viewed" ]; then after=${after:0:9}; fi ;;
 wrap) if [ -n "$after" ]; then after="${after:0:9}"$'\n'"${after:9}"; fi ;;
esac
text="$before$after"
case "$1" in
 list-panes)
  case "${!#}" in
   '#{pane_pid} #{pane_id}') echo "$DRIVER $origin";;
   $'#{pane_id}\t#{@name}') printf '%s\t%s\n' "$target" "$PEER";;
   *) printf '%s\t%s\t0\t%s\t/tmp\n' "$PEER" "$target" "$cmd";;
  esac;;
 display-message)
  case "${!#}" in
   '#{pane_pid} #{@name}') echo "$DRIVER $SENDER";;
   '#{pane_current_command}') echo "$cmd";;
   '#{pid} #{session_created} #{pane_id} #{pane_pid} #{@name}')
      if [ "$4" = "$origin" ]; then echo "99 1000 $origin $DRIVER $SENDER"
      else echo "99 1000 $target $pid $PEER"; fi;;
   '#{pid} #{session_created} #{pane_id} #{pane_pid} #{@name} '*)
     extra=""
     if [[ "${!#}" = *'#{pane_synchronized}'* ]]; then extra=" $sync $managed"; fi
     x=$((2+${#text}))
     case "$SCENARIO" in
       wrong-cursor) x=8 ;;
       spaces|older-spaces|plain-hint) x=2 ;;
     esac
     echo "99 1000 $target $pid $PEER $cmd $width $height $x $y 0 0 $active 0 1$extra";;
   *) exit 1 ;;
  esac;;
 capture-pane)
  if [[ "$SCENARIO" = older-* ]]; then
    [[ " $* " != *' -T '* && " $* " = *' -N '* ]] || exit 1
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


class Transport(unittest.TestCase):
    def fixture(self, scenario, provider, sender="executor", peer="reviewer"):
        temp = tempfile.TemporaryDirectory(dir="/tmp", prefix="wake-")
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        write_script(home / "tmux", TMUX)
        write_script(home / "date", '#!/bin/sh\ncase "$1" in +%s) echo 1767225600 ;; *) exec /bin/date "$@" ;; esac\n')
        env = dict(PATH=str(home) + os.pathsep + os.environ["PATH"], HOME=str(home), TMPDIR=str(home),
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
            for i, case in enumerate(("draft", "partial", "multiline", "trust", "setup", "busy", "hidden", "stop", "approval")):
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
            result = self.send(scripts, env, True)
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
