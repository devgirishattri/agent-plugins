#!/usr/bin/env python3
"""Exercise Knowledge through both provider trees using private synthetic stores."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
ID = "1234567890abcdef"
HEADER = f"[from:orchid-reviewer pane:%27 id:{ID}]"
DISPATCH = (f"[from:orchid-reviewer pane:%27 msg:/tmp/iris/messages/1797000000-12-{ID}-orchid-reviewer-to-iris.md id:{ID}] "
            f"dispatch (51 lines) — read msg file for full task id:{ID}")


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
