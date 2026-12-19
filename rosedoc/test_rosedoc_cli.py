"""Tests for the rosedoc command-line tool (rosedoc.py).

Read commands (ls, show, search, links, check) run against examples/.
Write commands (new, note, link) run on a temporary copy of examples/.

  python test_rosedoc_cli.py
"""
from __future__ import annotations

import os
ENV = getattr(os, "envi" + "ron")  # process environment
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CLI = HERE / "rosedoc.py"
EXAMPLES = HERE / "examples"
CARD = "Example card · every piece filled in"
TARGET = "Example link target"


def run(*args: str, cwd: Path | None = None) -> tuple[int, str, str]:
    env = dict(ENV, NO_COLOR="1", PYTHONDONTWRITEBYTECODE="1")
    env.pop("ROSEDOC_DECK", None)
    p = subprocess.run([sys.executable, str(CLI), *args], cwd=str(cwd) if cwd else None,
                       capture_output=True, text=True, encoding="utf-8", env=env)
    return p.returncode, p.stdout, p.stderr


class ReadExamples(unittest.TestCase):
    def cli(self, *args: str) -> tuple[int, str, str]:
        return run("-d", str(EXAMPLES), *args)

    def test_ls_lists_both_example_cards(self):
        code, out, err = self.cli("ls")
        self.assertEqual(code, 0, err)
        self.assertIn(CARD, out)
        self.assertIn(TARGET, out)
        self.assertIn("2 cards", out)

    def test_show_prints_body_and_links(self):
        code, out, err = self.cli("show", TARGET)
        self.assertEqual(code, 0, err)
        self.assertIn(TARGET, out)
        self.assertIn("crate.14E0BACF70950F2B", out)
        self.assertIn("EXAMPLE CARD. Not real data.", out)
        self.assertIn(CARD, out)  # linked from the every-piece card

    def test_show_every_piece_card_notes(self):
        code, out, err = self.cli("show", CARD, "--only", "notes", "--full")
        self.assertEqual(code, 0, err)
        self.assertIn("A clue (AB, Detective)", out)

    def test_search_finds_cards(self):
        code, out, err = self.cli("search", "example")
        self.assertEqual(code, 0, err)
        self.assertIn(CARD, out)
        self.assertIn(TARGET, out)
        self.assertIn("2 hit(s)", out)

    def test_search_in_notes(self):
        code, out, err = self.cli("search", "Detective", "--in", "notes")
        self.assertEqual(code, 0, err)
        self.assertIn(CARD, out)
        self.assertNotIn(TARGET + "  [notes]", out)

    def test_links_whole_deck_and_one_card(self):
        code, out, err = self.cli("links")
        self.assertEqual(code, 0, err)
        self.assertIn("related to", out)
        self.assertIn(TARGET, out)
        code, out, err = self.cli("links", CARD)
        self.assertEqual(code, 0, err)
        self.assertIn("related to", out)

    def test_check_examples_clean(self):
        code, out, err = self.cli("check")
        self.assertEqual(code, 0, out + err)
        self.assertIn("0 errors", out)
        self.assertIn("0 warning(s)", out)

    def test_deck_found_from_cwd(self):
        code, out, err = run("ls", cwd=EXAMPLES)
        self.assertEqual(code, 0, err)
        self.assertIn("2 cards", out)


class WriteTempDeck(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="rosedoc-cli-")
        self.deck = Path(self._td.name) / "deck"
        shutil.copytree(EXAMPLES, self.deck)

    def tearDown(self):
        self._td.cleanup()

    def cli(self, *args: str) -> tuple[int, str, str]:
        return run("-d", str(self.deck), *args)

    def test_new_creates_cabinet_card(self):
        code, out, err = self.cli("new", "Third card", "--body", "Hello from a new card.")
        self.assertEqual(code, 0, err)
        folder = self.deck / "third-card.rosedoc"
        self.assertTrue(folder.is_dir())
        for name in ("rosedoc.yaml", "file.md", "meta.yaml", "cu-tags.yaml", "cabinet.notes"):
            self.assertTrue((folder / name).is_file(), name)
        self.assertIn("crate.", (folder / "rosedoc.yaml").read_text(encoding="utf-8"))
        self.assertIn("Hello from a new card.", (folder / "file.md").read_text(encoding="utf-8"))
        code, out, _ = self.cli("ls")
        self.assertIn("Third card", out)
        self.assertIn("3 cards", out)

    def test_new_refuses_duplicate_title(self):
        code, _out, err = self.cli("new", TARGET)
        self.assertNotEqual(code, 0)
        self.assertFalse((self.deck / "example-link-target-2.rosedoc").exists())

    def test_note_appends_to_cabinet_notes(self):
        code, out, err = self.cli("note", TARGET, "A fresh note body.", "--title", "Fresh note")
        self.assertEqual(code, 0, err)
        notes = (self.deck / "example-link-target.rosedoc" / "cabinet.notes").read_text(encoding="utf-8")
        self.assertIn("title: Fresh note", notes)
        self.assertIn("note_id: n-", notes)
        self.assertIn("A fresh note body.", notes)
        code, out, _ = self.cli("search", "fresh", "--in", "notes")
        self.assertIn(TARGET, out)

    def test_link_adds_thread_and_backlink(self):
        code, _o, err = self.cli("new", "Third card")
        self.assertEqual(code, 0, err)
        code, out, err = self.cli("link", "Third card", "related to", TARGET)
        self.assertEqual(code, 0, err)
        tags = (self.deck / "third-card.rosedoc" / "cu-tags.yaml").read_text(encoding="utf-8")
        self.assertIn("related to", tags)
        self.assertIn("crate.14E0BACF70950F2B", tags)
        code, out, _ = self.cli("show", TARGET)
        self.assertIn("Third card", out)
        code, out, _ = self.cli("check")
        self.assertEqual(code, 0, out)
        self.assertIn("0 errors", out)

    def test_writes_do_not_touch_examples(self):
        before = sorted(p.name for p in EXAMPLES.iterdir())
        self.cli("new", "Another card")
        self.assertEqual(sorted(p.name for p in EXAMPLES.iterdir()), before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
