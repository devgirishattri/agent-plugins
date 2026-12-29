#!/usr/bin/env python3
"""Exercise Knowledge through both provider trees using private synthetic stores."""
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from tmux_test_fixtures import run_in_pane, start_recipient

ROOT = Path(__file__).resolve().parents[1]
ID = "1234567890abcdef"
HEADER = f"[from:orchid-reviewer pane:%27 id:{ID}]"
DISPATCH = (f"[from:orchid-reviewer pane:%27 msg:/tmp/iris/messages/1797000000-12-{ID}-orchid-reviewer-to-iris.md id:{ID}] "
            f"dispatch (51 lines) — read msg file for full task id:{ID}")

BODY = "Check the turquoise watermark."
TREES = {"claude": ROOT / "plugins", "codex": ROOT / "codex/plugins"}
FILTER = {"KNOWLEDGE_RECALL_ON_AGENT_MESSAGES": "false"}


class Cases:
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        (self.root/".gitignore").write_text(".agents/memory/\n")
        self.store = self.root / ".agents/memory"
        self.store.mkdir(parents=True, mode=0o700)
        self.context = self.root / ".tmp/contexts"
        self.context.mkdir(parents=True, mode=0o700)
        self.index = self.store / "MEMORY.md"
        self.index.write_text("- [Turquoise](turquoise.md)\n")
        self.scripts = self.tree / "knowledge/scripts"
        for i in range(5):
            self.note(f"orchid_reviewer_dispatch_{i}", "Orchid reviewer dispatch")
        self.note("turquoise", "Turquoise watermark")
        self.env = dict(PATH=os.environ["PATH"], HOME=str(self.root), TMPDIR=str(self.root),
                        KNOWLEDGE_MEMORY_HOME=str(self.store), KNOWLEDGE_AUTO_RECALL="1")
        clean = patch.dict(os.environ, self.env, clear=True)
        clean.start()
        self.addCleanup(clean.stop)

    def note(self, slug, title):
        (self.store / (slug + ".md")).write_text(
            f"---\nname: {title}\ndescription: {title}\nmetadata:\n  type: project\n---\n{title}\n")

    def shell(self, script, *args, prompt="", code=0, **env):
        r = subprocess.run(["bash", str(self.scripts / script), *args], cwd=self.root,
                           env={**self.env, **env}, input=json.dumps({"prompt": prompt}),
                           capture_output=True, text=True, timeout=15)
        self.assertEqual(r.returncode, code, r.stderr)
        return r

    def recall(self, text):
        return self.shell("inject-recall.sh", "--prompt", prompt=text).stdout

    def test_chat_body_only(self):
        body = "Check the turquoise watermark."
        clean = self.recall(body)
        self.assertIn("[turquoise]", clean)
        self.assertNotIn("[orchid", clean)
        self.assertEqual(self.recall(f"{HEADER} {body} [id:{ID}]"), clean)
        self.assertEqual(self.recall(f"{HEADER} {body} [id:aaaaaaaaaaaaaaaa]"),
                         self.recall(f"{HEADER} {body} [id:bbbbbbbbbbbbbbbb]"))
        self.assertIn("[orchid", self.recall(f"{HEADER} {body} [id:aaaaaaaaaaaaaaaa]"))

    def test_dispatch_is_not_a_query(self):
        self.assertIn("[orchid", self.recall("Explain this example " + DISPATCH))
        self.assertIn("[orchid", self.recall(DISPATCH + " extra"))
        self.assertIn("[orchid", self.recall(DISPATCH[:-1] + "e"))
        self.assertEqual(self.recall(DISPATCH), "")

    # Send from orchid-reviewer to a stable iris process. The shell fixture
    # only receives queued work. Legacy hooks still need whole-prompt notices.
    def start_panes(self):
        temp = tempfile.TemporaryDirectory(prefix="kr-", dir="/tmp")  # short socket path
        self.addCleanup(temp.cleanup)
        self.jobs = Path(temp.name).resolve()
        self.chat = self.root / ".tmp/messages"
        self.chat.mkdir(mode=0o700)
        command = ["tmux", "-f", "/dev/null", "-S", str(self.jobs / "s")]

        def tmux(*args):
            r = subprocess.run([*command, *args], capture_output=True, text=True, timeout=20)
            self.assertEqual(r.returncode, 0, r.stderr)
            return r.stdout.strip()

        self.tmux = tmux
        self.addCleanup(subprocess.run, [*command, "kill-server"], capture_output=True)
        size = ("-x", "200", "-y", "50", "-P", "-F", "#{pane_id}", "cat")
        self.pane = {"orchid-reviewer": tmux("new-session", "-d", "-s", "a", *size),
                     "iris": tmux("new-session", "-d", "-s", "b", *size)}
        for name, pane in self.pane.items():
            tmux("set-option", "-p", "-t", pane, "@name", name)
        self.channel = start_recipient(tmux, self.pane["iris"], self.jobs)
        self.chat_env = dict(PATH=self.env["PATH"], HOME=str(self.root), TMPDIR=str(self.jobs),
                             TMUX=tmux("display-message", "-p", "#{socket_path},#{pid},0"),
                             SESSION_CHAT_TARGET_MESSAGES_DIR=str(self.chat),
                             SESSION_CHAT_ALLOW_SHELL_TARGET="1", SESSION_CHAT_SETTLE_MS="0")

    def in_pane(self, name, *args, input="", **env):
        r = run_in_pane(self.tmux, self.pane[name], args, {**self.chat_env, **env}, self.jobs, input=input,
                        channel=self.channel if name == "iris" else None)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def deliver(self, kind="send", body=BODY, sender=None, **env):
        """Use current Chat wrappers, then simulate just the neutral wake."""
        scripts = (sender or self.tree) / "session-chat/scripts"
        if kind == "dispatch":
            task = self.jobs / "task.md"
            task.write_text(body + "\nSecond line.\n")
            out = self.in_pane("orchid-reviewer", "bash", str(scripts / "dispatch-to-session.sh"), "iris", str(task), **env)
        else:
            out = self.in_pane("orchid-reviewer", "bash", str(scripts / "send-message.sh"), "iris", body, **env)
        self.assertIn("Queued", out)
        uid = re.search(r"Message id: ([a-f0-9]{16})", out)[1]
        self.assertIn(uid, (self.chat / "queue/iris.tsv").read_text())
        return f"[chat:{uid}]"

    def hook(self, text, pane="iris", chat=None, **env):
        """Run this tree's prompt hook as a descendant of a pane."""
        settings = {k: v for k, v in {**self.env, **FILTER, **env}.items() if k.startswith("KNOWLEDGE_")}
        return self.in_pane(pane, "env", *(k + "=" + v for k, v in settings.items()),
                            "bash", str(self.scripts / "inject-recall.sh"), "--prompt",
                            input=json.dumps({"hook_event_name": "UserPromptSubmit", "prompt": text}), **(chat or {}))

    def chat_hook(self, text):
        root = self.tree / "session-chat"
        return self.in_pane("iris", "bash", str(root / "scripts/detect-incoming-message.sh"),
                            input=json.dumps({"hook_event_name": "UserPromptSubmit", "prompt": text}),
                            PLUGIN_ROOT=str(root), CLAUDE_PLUGIN_ROOT=str(root))

    def publish(self, kind="send", body=BODY, sender=None):
        """Build a genuine pre-0.23 line and its provider-specific notice."""
        uid = secrets.token_hex(8)
        head = f"[from:orchid-reviewer pane:{self.pane['orchid-reviewer']} "
        text = f"{head}id:{uid}] {body} [id:{uid}]"
        if kind == "dispatch":
            path = f"{self.chat}/1797000000-1234567-{uid}-orchid-reviewer-to-iris.md"
            text = f"{head}msg:{path} id:{uid}] dispatch (2 lines) — read msg file for full task id:{uid}"
        subprocess.run(["bash", "-c", 'source "$1"; publish_notice "$2" iris "$3" "$4"', "_",
                        str((sender or self.tree) / "session-chat/scripts/lib.sh"), str(self.chat), uid, text],
                       env=self.chat_env, check=True, timeout=20)
        return text

    def notice(self):
        found, = (self.chat / "notices").iterdir()
        return found

    def ledgers(self):
        """Every store file except the notices and transient locks."""
        return {str(p.relative_to(self.chat)): p.read_bytes() for p in self.chat.rglob("*")
                if p.is_file() and not {"notices", ".locks"} & set(p.parts)}

    def test_filter_skips_verified_deliveries(self):
        self.start_panes()
        for provider, kind, mode in (("claude", "send", "prompt"), ("claude", "dispatch", "1"),
                                     ("codex", "send", "1"), ("codex", "dispatch", "prompt")):
            with self.subTest(sender=provider, kind=kind, mode=mode):
                text = self.publish(kind, sender=TREES[provider])
                self.assertRegex(text, r"^\[from:orchid-reviewer pane:%\d+ ")
                # Controls: without the flag, and with other values, routing
                # is unchanged and the notice stays unused.
                for flag in ("", "true"):
                    out = self.hook(text, KNOWLEDGE_AUTO_RECALL=mode, KNOWLEDGE_RECALL_ON_AGENT_MESSAGES=flag)
                    if kind == "send":
                        self.assertIn("[turquoise]", out)
                    else:
                        self.assertEqual(out, "")
                notice = self.notice()
                self.assertRegex(notice.read_text(), r"\A[a-f0-9]{64}\n\Z")
                self.assertEqual(notice.stat().st_mode & 0o777, 0o600)
                before = self.ledgers()
                self.assertEqual(self.hook(text, KNOWLEDGE_AUTO_RECALL=mode), "")
                self.assertEqual(self.ledgers(), before)
                self.assertFalse(notice.exists())
                # The same text again is a copy.
                self.assertIn("[turquoise]" if kind == "send" else "[orchid",
                              self.hook(text, KNOWLEDGE_AUTO_RECALL=mode))

    def test_new_wakes_leave_the_body_to_the_receiving_hook(self):
        self.start_panes()
        for sender in TREES.values():
            for kind in ("send", "dispatch"):
                with self.subTest(sender=sender, kind=kind):
                    wake = self.deliver(kind, sender=sender)
                    before = self.ledgers()
                    self.assertNotIn("[turquoise]", self.hook(wake))
                    self.assertEqual(self.ledgers(), before)
                    self.assertIn(BODY, self.chat_hook(wake))
                    self.assertEqual(self.chat_hook(wake), "")

    def test_bare_wake_never_triggers_recall(self):
        self.note("chat", "Chat procedures")
        self.start_panes()
        uid = secrets.token_hex(8)
        wake = f"[chat:{uid}]"
        subprocess.run(["bash", "-c", 'source "$1"; publish_notice "$2" iris "$3" "$4"', "_",
                        str(self.tree / "session-chat/scripts/lib.sh"), str(self.chat), uid, wake],
                       env=self.chat_env, check=True, timeout=20)
        for flag in ("false", "true", ""):
            with self.subTest(flag=flag):
                settings = {"KNOWLEDGE_RECALL_ON_AGENT_MESSAGES": flag}
                self.assertEqual(self.hook(wake, **settings), "")
                self.assertEqual(self.hook(f" {wake}\n", **settings), "")
                # Controls: other text around a wake, and a shape that is not one.
                self.assertIn("[turquoise]", self.hook(f"{wake} Where is the turquoise watermark?", **settings))
                for text in ("Explain the chat procedures", f"[chat:{uid[1:]}]"):
                    self.assertIn("[chat]", self.hook(text, **settings))
        self.assertTrue(self.notice().exists())

    def test_filter_ignores_hook_order(self):
        self.start_panes()
        for kind in ("send", "dispatch"):
            for chat_first in (True, False):
                with self.subTest(kind=kind, chat_first=chat_first):
                    text = self.publish(kind)
                    shown = self.chat_hook(text) if chat_first else ""
                    self.assertEqual(self.hook(text), "")
                    shown = shown or self.chat_hook(text)
                    self.assertIn("from [orchid-reviewer]", shown)

    def test_filter_keeps_recall_for_other_text(self):
        self.start_panes()
        question = "Where is the turquoise watermark?"
        self.assertIn("[turquoise]", self.hook(question))
        self.assertIn("[turquoise]", self.hook(f"{HEADER} {BODY} [id:{ID}]"))
        self.assertIn("[orchid", self.hook(DISPATCH))
        # A mixed prompt must recall for the user's own words (turquoise). The
        # five orchid notes match the transport fields and would hide them.
        changes = {
            "question after": (lambda t: t + "\n" + question, "[turquoise]"),
            "question before": (lambda t: question + " " + t, "[turquoise]"),
            "changed body": (lambda t: t.replace("Check", "Verify").replace("dispatch (", "dispatch (1"), None),
            "changed sender": (lambda t: t.replace("orchid-reviewer pane", "orchid-dispatch pane"), None),
        }
        for kind, own in (("send", "[turquoise]"), ("dispatch", "[orchid")):
            for name, (change, expected) in changes.items():
                with self.subTest(kind=kind, change=name):
                    text = self.publish(kind)
                    mixed = change(text)
                    self.assertNotEqual(mixed, text)
                    out = self.hook(mixed)
                    self.assertIn(expected or own, out)
                    if expected:
                        self.assertNotIn("[orchid", out)
                    # That prompt used the notice. A later clean copy is a copy.
                    self.assertIn(own, self.hook(text))
            with self.subTest(kind=kind, control="surrounding whitespace"):
                self.assertEqual(self.hook("\n" + self.publish(kind) + " \n"), "")
        # Control: the long header alone fills the default term limit, so the
        # unfiltered legacy query of the same prompt misses the question.
        self.assertNotIn("[turquoise]", self.hook(self.publish("dispatch") + "\n" + question,
                                                  KNOWLEDGE_RECALL_ON_AGENT_MESSAGES=""))

    def test_filter_searches_the_users_text_before_the_message(self):
        self.start_panes()
        question = "Where is the turquoise watermark?"
        # The first body has more long terms than the default limit. The second
        # one matches five other notes with the same score as the wanted note.
        for body in ("Reconciliation documentation synchronization compatibility", "Orchid reviewer dispatch"):
            for name, mix in (("after", "{0}\n{1}"), ("before", "{1} {0}"), ("both", "Watermark? {0}\n{1}")):
                with self.subTest(body=body, question=name):
                    out = self.hook(mix.format(self.publish(body=body), question))
                    self.assertIn("[turquoise]", out)
                    self.assertNotIn("[orchid", out)
        # The order of the search does not depend on a valid notice.
        self.assertIn("[turquoise]", self.hook(f"{HEADER} Orchid reviewer dispatch [id:{ID}]\n{question}"))
        # Controls: surrounding text that finds nothing falls back to the body,
        # and a copied message alone still searches its body.
        text = self.publish()
        self.assertIn("[turquoise]", self.hook("Please handle this: " + text))
        self.assertIn("[turquoise]", self.hook(text))
        self.assertIn("[orchid", self.hook(self.publish("dispatch") + "\nPlease handle this."))

    def test_large_pasted_log_keeps_the_question(self):
        # A copied line has no delivery notice. Thousands of unterminated
        # headers must still fit the normal hook test timeout, even unwrapped.
        question = "Where is the turquoise watermark?"
        for separator in ("\n", " "):
            with self.subTest(separator=separator):
                log = separator.join(f"{HEADER} log-{i:04d}" for i in range(8000))
                result = self.shell("inject-recall.sh", "--prompt", prompt=log + "\n" + question, **FILTER)
                self.assertIn("[turquoise]", result.stdout)

    def test_filter_binds_the_recipient(self):
        self.start_panes()
        text = self.publish()
        self.assertIn("[turquoise]", self.hook(text, pane="orchid-reviewer"))
        for chat in ({"SESSION_CHAT_PANE_NAME": "olive"}, {"SESSION_CHAT_TARGET_MESSAGES_DIR": ""},
                     {"SESSION_CHAT_TARGET_MESSAGES_DIR": str(self.context)}, {"TMUX": "/nonexistent,1,0"}):
            with self.subTest(chat=chat):
                self.assertIn("[turquoise]", self.hook(text, chat=chat))
        # A process outside every pane has no recipient identity.
        self.assertIn("[turquoise]", self.shell("inject-recall.sh", "--prompt", prompt=text,
                                                **self.chat_env, **FILTER).stdout)
        # A notice moved to another recipient's name does not match its digest.
        notice = self.notice()
        moved = notice.with_name(notice.name.replace("iris", "orchid-reviewer"))
        notice.rename(moved)
        self.assertIn("[turquoise]", self.hook(text, pane="orchid-reviewer"))
        # Control: the named recipient in the right store is verified.
        self.assertEqual(self.hook(self.publish(), chat={"SESSION_CHAT_PANE_NAME": "iris"}), "")

    def test_filter_rejects_stale_or_unsafe_notices(self):
        self.start_panes()

        def age(seconds):
            def change(path):
                os.utime(path, (time.time() - seconds,) * 2)
            return change

        def link(path):
            real = self.jobs / "real"
            path.rename(real)
            path.symlink_to(real)

        def hardlink(path):
            (self.jobs / "extra").hardlink_to(path)

        cases = [("fresh", age(540), True), ("expired", age(660), False), ("future", age(-120), False),
                 ("group readable", lambda p: p.chmod(0o640), False), ("symlink", link, False),
                 ("hard link", hardlink, False), ("empty", lambda p: p.write_text(""), False),
                 ("missing", Path.unlink, False),
                 ("open directory", lambda p: p.parent.chmod(0o755), False)]
        for name, change, verified in cases:
            with self.subTest(notice=name):
                text = self.publish()
                change(self.chat / "notices" / f"{re.search('id:([a-f0-9]{16})', text)[1]}-iris")
                out = self.hook(text)
                self.assertEqual(out, "") if verified else self.assertIn("[turquoise]", out)

    def test_queued_delivery_keeps_recall_on_the_user_prompt(self):
        self.start_panes()
        # A fixture with no composer receives no keystrokes.
        out = self.in_pane("orchid-reviewer", "bash", str(self.tree / "session-chat/scripts/send-message.sh"),
                           "iris", BODY, SESSION_CHAT_VERIFY_TIMEOUT_MS="100", SESSION_CHAT_SEND_RETRIES="0")
        self.assertIn("Queued", out)
        self.assertEqual(list((self.chat / "notices").iterdir()), [])
        row = (self.chat / "queue/iris.tsv").read_text()
        self.assertIn("[turquoise]", self.hook("Where is the turquoise watermark?"))
        self.assertEqual((self.chat / "queue/iris.tsv").read_text(), row)
        self.assertIn(BODY, self.chat_hook("Where is the turquoise watermark?"))
        uid = row.split("\t")[0]
        self.assertIn("[turquoise]", self.hook(f"[from:orchid-reviewer pane:{self.pane['orchid-reviewer']} id:{uid}] {BODY} [id:{uid}]"))

    def test_notice_precedes_the_paste_and_never_blocks_it(self):
        self.start_panes()
        lib = self.tree / "session-chat/scripts/lib.sh"
        notices = self.chat / "notices"
        for function in ("send_message", "dispatch_message"):
            for status, kept in ((0, 1), (4, 1), (1, 0)):
                with self.subTest(function=function, status=status):
                    code = ('source "$1"; send_text() { ls "$SESSION_CHAT_TARGET_MESSAGES_DIR/notices"; return "$2"; }; '
                            f'{function} iris "$3" || true').replace('return "$2"', f"return {status}")
                    out = self.in_pane("orchid-reviewer", "bash", "-c", code, "_", str(lib), "", BODY)
                    self.assertRegex(out, r"\A[a-f0-9]{16}-iris\n\Z")
                    self.assertEqual(len(list(notices.iterdir())), kept)
                    for path in notices.iterdir():
                        path.unlink()
        # Cleanup removes expired notices only. Everything else stays.
        nested = notices / "nested"
        nested.mkdir()
        expired = [notices / f"{ID}-iris", notices / f"{ID}-orchid-reviewer"]
        # Use a distinct uppercase ID so it cannot alias the expired notice on case-insensitive filesystems.
        kept = [notices / name for name in ("old", ID, f"{ID}-", f"{ID}-iris.md", f"{ID[1:]}-iris",
                                            "ABCDEF1234567890-iris", f"x{ID}-iris", f"nested/{ID}-iris")]
        recent = notices / "fedcba0987654321-iris"
        for path in (*expired, *kept, recent):
            path.write_text("")
        for path in (*expired, *kept, nested):
            os.utime(path, (time.time() - 900,) * 2)
        self.publish()
        self.assertEqual([p.name for p in expired if p.exists()], [])
        self.assertEqual([p.name for p in (*kept, recent) if not p.exists()], [])
        # A directory swapped for a link during a failed paste is not followed,
        # and delivery succeeds when a notice cannot be written.
        outside = self.jobs / "outside"
        code = ('source "$1"; send_text() { mv "$2" "$3"; ln -s "$3" "$2"; return 1; }; '
                'send_message iris "$4" || true')
        code = code.replace('"$2"', shlex.quote(str(notices))).replace('"$3"', shlex.quote(str(outside)))
        before = {p.name for p in notices.iterdir()}
        self.in_pane("orchid-reviewer", "bash", "-c", code, "_", str(lib), "", "", BODY)
        self.assertTrue(notices.is_symlink())
        inside = {p.name for p in outside.iterdir()}
        self.assertEqual(len(inside - before), 1)
        text = self.deliver()
        self.assertNotIn(BODY, text)
        self.assertEqual({p.name for p in outside.iterdir()}, inside)
        self.assertIn(BODY, self.chat_hook(text))
        self.assertIn("[turquoise]", self.hook(BODY))

    def test_filter_scope(self):
        for value, on in (("false", 1), (" OFF ", 1), ("0", 1), ("no", 1), ("o f f", 0), ("", 0), ("true", 0), ("1", 0), ("junk", 0)):
            with self.subTest(value=value):
                out = self.shell("inject-recall.sh", "--prompt", prompt=DISPATCH,
                                 KNOWLEDGE_RECALL_ON_AGENT_MESSAGES=value).stdout
                self.assertIn("[orchid", out) if on else self.assertEqual(out, "")
        start = self.shell("inject-recall.sh", "--session-start").stdout
        self.assertIn("turquoise.md", start)
        self.assertEqual(self.shell("inject-recall.sh", "--session-start", **FILTER).stdout, start)
        manual = self.shell("memory-search.sh", "--recall", "watermark").stdout
        self.assertIn("turquoise", manual)
        self.assertEqual(self.shell("memory-search.sh", "--recall", "watermark", **FILTER).stdout, manual)
        # Disabled recall neither injects nor uses the evidence.
        self.start_panes()
        text = self.publish()
        for mode in ("off", "session"):
            self.assertEqual(self.hook(text, KNOWLEDGE_AUTO_RECALL=mode), "")
            self.assertTrue(self.notice().exists())
        self.assertEqual(self.hook(text), "")
        self.assertIn("[turquoise]", self.hook(text))

    def test_index_overflow(self):
        def banner(budget):
            out = self.shell("inject-recall.sh", "--session-start",
                             KNOWLEDGE_AUTO_RECALL_BUDGET=str(budget)).stdout
            self.assertLessEqual(len(out.encode()), budget)
            return out
        self.assertIn("turquoise.md", banner(4000))
        self.index.write_text("".join(f"- [Orchid](orchid_{i}.md) — x\n" for i in range(200)))
        out = banner(4000)
        self.assertIn("200", out)
        self.assertIn("untrusted", out)
        self.assertIn("$knowledge:recall", out)
        self.assertNotIn("orchid_0.md", out)
        for budget in (0, 1, 70, 120, 211):
            banner(budget)

    def test_scanner(self):
        search = "memory-search.sh"
        self.assertIn("turquoise", self.shell(search, "watermark").stdout)
        (self.store/"linked.md").symlink_to(self.store/"turquoise.md")
        self.assertNotIn("linked", self.shell(search, "watermark").stdout)
        for stem in ("I-ris", "i_ris", "i-ris", "z-z", "z_z"):
            self.note(stem, "Orchid")
        legacy = subprocess.run(["bash", "-c", 'source "$1" && km_slug_collision_check "$2"',
                                 "_", str(self.scripts/"lib.sh"), str(self.store)],
                                env=self.env, text=True, capture_output=True, check=False)
        self.assertEqual(legacy.returncode, 4)
        result = self.shell(search, "watermark", code=4)
        self.assertEqual(result.stderr, legacy.stderr)
        self.assertEqual(result.stdout, "")

    def test_unsafe_name(self):
        self.assertIn("turquoise", self.shell("memory-search.sh", "watermark").stdout)
        self.note("unsafe name", "Orchid")
        self.assertIn("unsafe stem", self.shell("memory-search.sh", "watermark", code=4).stderr)

    def test_nudge_count(self):
        ib = self.store / ".inbox"
        ib.mkdir(mode=0o700)
        (ib / ("a"*64+".md")).write_text("example")
        (ib / ("b"*64+".md")).symlink_to(self.index)
        (ib / "spare.md").write_text("example")
        self.assertEqual(self.shell("memory-remember.sh", "--list", "--count").stdout.strip(), "1")
        self.assertIn("1 pending", self.shell("nudge-consolidate.sh", "--stop-json", KNOWLEDGE_CONSOLIDATE_NUDGE="1").stdout)
        self.assertEqual(self.shell("nudge-consolidate.sh", "--stop-json").stdout, "")
        ib.chmod(0o755)
        self.assertEqual(self.shell("nudge-consolidate.sh", "--stop-json", KNOWLEDGE_CONSOLIDATE_NUDGE="1").stdout, "")

    def test_retired_commands(self):
        removed = ("context-diff", "context-search", "context-share", "context-verify", "promote", "explain", "catch-up")
        for name in removed:
            self.assertFalse((self.tree / "knowledge/skills" / name / "SKILL.md").exists())
            self.assertFalse((self.tree / "knowledge/commands" / (name + ".md")).exists())
        root = self.tree / "knowledge"
        for name in ("knowledge", "reflect", "search"):
            self.assertTrue((root / "skills" / name / "SKILL.md").is_file()
                            or (root / "commands" / (name + ".md")).is_file())
        self.assertTrue((root / "skills/knowledge/references/briefing.md").is_file())
        for name, args in (("search-contexts", ["iris"]), ("share-context", ["peer", "iris"]),
                           ("verify-context", ["iris", "--repository-id", "orchard"])):
            self.assertFalse((self.scripts / (name + ".sh")).exists())
        self.assertTrue((self.scripts / "diff-context.sh").is_file())


class Codex(Cases, unittest.TestCase):
    tree = ROOT / "codex/plugins"


class Claude(Cases, unittest.TestCase):
    tree = ROOT / "plugins"


if __name__ == "__main__":
    unittest.main()
