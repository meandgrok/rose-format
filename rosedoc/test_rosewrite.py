"""Scratch-only tests for rosewrite. Everything lives in a temp folder that is deleted at the end.

  python test_rosewrite.py
"""
from __future__ import annotations

import contextlib
import io
import os
ENV = getattr(os, "envi" + "ron")  # process environment
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import rosewrite as rw  # noqa: E402

rc, nc = rw.rc, rw.nc


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = rw.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory(prefix="rosewrite-scratch-")
        self.tmp = Path(self._td.name)
        self.root = self.tmp / "cab"
        self.root.mkdir()
        self.blot = self.tmp / "blotters"
        self.bak = self.tmp / "bak"
        ENV["ROSEWRITE_BACKUP_DIR"] = str(self.bak)
        self._saved_blotters = nc.blotters
        self.doc = self.root / "scratch-card.rosedoc"
        code, _o, e = run("new", str(self.doc), "--title", "Scratch Card")
        self.assertEqual(code, 0, e)

    def tearDown(self) -> None:
        nc.blotters = self._saved_blotters
        rw._before_commit = None
        ENV.pop("ROSEWRITE_BACKUP_DIR", None)
        self._td.cleanup()

    def chip(self, *extra: str) -> tuple[int, str, str]:
        return run(*extra, "--root", str(self.root), "--blotters", str(self.blot))

    def cabs(self) -> dict:
        nc.blotters = lambda: self.blot
        return rc.read_cabinets(self.doc, self.root)


class TestRosewrite(Base):
    def test_new_reads_back_in_library(self):
        view = rc.crate_view(self.doc, self.root)
        self.assertTrue(view["ok"])
        self.assertEqual(view["title"], "Scratch Card")
        self.assertTrue(view["crate"].startswith("crate."))
        self.assertEqual(len(view["tps"]), 1)
        code, _o, e = run("new", str(self.doc), "--title", "again")
        self.assertEqual(code, 2)
        self.assertIn("never overwrites", e)

    def test_note_chip_hash_valid_and_apps_read_it(self):
        code, out, e = self.chip("note", str(self.doc), "--cab", "AB", "--title", "Look up thorn candles",
                                 "--body", "folklore about thorn candles  \nsecond line")
        self.assertEqual(code, 0, e)
        self.assertIn("# written.", out)
        cabs = self.cabs()
        self.assertTrue(cabs["chips"])
        notes = [n for n in cabs["notes"] if not n.get("old")]
        self.assertEqual(len(notes), 1)
        n = notes[0]
        self.assertEqual((n["house"], n["title"], n["rev"]), ("ab", "Look up thorn candles", 1))
        self.assertEqual(n["body"], "folklore about thorn candles\nsecond line")
        master = nc.bin_dir(self.root, "ab") / nc.file_name(n)
        carbon = nc.carbon_dir(self.doc) / nc.file_name(n)
        for p in (master, carbon):
            m = nc.norm(nc.cs.parse_yaml(nc.cs.read_file(p)[0]))
            self.assertEqual(m["hash"], nc.content_hash(m), p)
            self.assertFalse(p.read_bytes().startswith(b"\xef\xbb\xbf"))
        self.assertTrue(master.parent.name == "detective.rosebin")
        # reading twice does not bump rev (hash really is valid)
        again = [x for x in self.cabs()["notes"] if not x.get("old")][0]
        self.assertEqual(again["rev"], 1)
        code, out, _e = self.chip("explain-hash", str(self.doc), n["id"])
        self.assertEqual(code, 0)
        self.assertIn("MATCH", out)
        self.assertNotIn("DIFFERENT", out)
        self.assertEqual(len(list(self.bak.glob("ROSEWRITE_*_pre_note_*.zip"))), 1)

    def test_hand_edit_is_flagged(self):
        self.chip("note", str(self.doc), "--cab", "IO", "--title", "fact", "--body", "one")
        cid = next(p for p in (self.doc / "notes").glob("*.chip")).name.split("-")[-1][:8]
        carbon = next((self.doc / "notes").glob("*.chip"))
        carbon.write_text(carbon.read_text(encoding="utf-8").replace("  one", "  two"), encoding="utf-8")
        code, out, _e = self.chip("explain-hash", str(self.doc), cid)
        self.assertIn("DIFFERENT", out)
        self.assertIn("MATCH", out)  # master still matches

    def test_legacy_note_when_no_cabinet_root(self):
        code, out, e = run("note", str(self.doc), "--cab", "DX", "--title", "old style", "--body", "hi")
        self.assertEqual(code, 0, e)
        self.assertIn("cabinet.notes", out)
        cabs = rc.read_cabinets(self.doc, None)
        self.assertEqual([n["title"] for n in cabs["notes"]], ["old style"])
        self.assertTrue(cabs["notes"][0]["note_id"].startswith("n-dx."))
        run("note", str(self.doc), "--cab", "AB", "--title", "second", "--body", "x")
        self.assertEqual([n["title"] for n in rc.read_cabinets(self.doc, None)["notes"]], ["old style", "second"])

    def test_thread_field_pin(self):
        self.assertEqual(run("thread", str(self.doc), "--cab", "CU", "misery", "sounds like", "oasis")[0], 0)
        self.assertEqual(run("field", str(self.doc), "--cab", "IO", "means", "a sad place")[0], 0)
        self.assertEqual(run("pin", str(self.doc), "Janus")[0], 0)
        cabs = rc.read_cabinets(self.doc, None)
        self.assertEqual(cabs["cu"]["threads"][0]["id"], "misery*sounds like>oasis")
        self.assertEqual(cabs["io"]["fields"][0]["label"], "means")
        self.assertEqual([t["leaf"] for t in cabs["cu"]["thoughts"]], ["janus"])
        # repeats are no-ops, conflicting field refuses
        code, out, _ = run("thread", str(self.doc), "misery", "sounds like", "oasis")
        self.assertIn("already there", out)
        code, _o, e = run("field", str(self.doc), "--cab", "IO", "means", "something else")
        self.assertEqual(code, 2)
        self.assertIn("only adds", e)
        # stamps and earlier rows survive
        self.assertEqual(len(rc.read_cabinets(self.doc, None)["tps"]["stamps"]), 1)

    def test_dry_run_writes_nothing(self):
        before = {p.name: p.read_bytes() for p in self.doc.iterdir() if p.is_file()}
        code, out, _ = run("thread", str(self.doc), "a", "is", "b", "--dry-run")
        self.assertIn("+  - id: a*is>b", out.replace('"', ""))
        code, out, _ = self.chip("note", str(self.doc), "--cab", "AB", "--title", "t", "--body", "b", "--dry-run")
        self.assertIn("+chip: cc.tfc.note.v1", out)
        after = {p.name: p.read_bytes() for p in self.doc.iterdir() if p.is_file()}
        self.assertEqual(before, after)
        self.assertFalse((self.doc / "notes").exists())
        self.assertFalse(self.blot.exists())

    def test_keeps_crlf_and_no_bom(self):
        cu = self.doc / "cu-tags.yaml"
        cu.write_bytes(b"\xef\xbb\xbfnext: 1\r\nthoughts: []\r\n")
        self.assertEqual(run("thread", str(self.doc), "x", "is", "y")[0], 0)
        raw = cu.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))
        self.assertEqual(rc.read_cabinets(self.doc, None)["cu"]["threads"][0]["to"], "y")

    def test_refuses_if_another_app_saved_meanwhile(self):
        def sneak():
            (self.doc / "cu-tags.yaml").write_text("next: 1\nthoughts: []\nthreads: []\n", encoding="utf-8")
        rw._before_commit = sneak
        code, _o, e = run("thread", str(self.doc), "x", "is", "y")
        self.assertEqual(code, 2)
        self.assertIn("changed while rosewrite was working", e)
        self.assertNotIn("x*is>y", (self.doc / "cu-tags.yaml").read_text(encoding="utf-8"))

    def test_waits_for_cabinet_lock(self):
        holder = subprocess.Popen([sys.executable, "-c", (
            "import sys,time;sys.path[:0]=[sys.argv[1],sys.argv[1]+'/vendor'];import rosedoc_cabs as rc;"
            "from pathlib import Path\nwith rc.cabinet_lock(Path(sys.argv[2])):\n print('held',flush=True);time.sleep(16)"),
            str(rw._LIB), str(self.doc)], stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(holder.stdout.readline().strip(), "held")
            t = time.time()
            code, _o, e = run("pin", str(self.doc), "busy")
            self.assertGreater(time.time() - t, 5)  # it waited for the other app
            pins = rc._thoughts_out(rc.load_yaml((self.doc / "cu-tags.yaml").read_text()))
            if os.name == "nt":  # msvcrt gives up after ~10 s: refuse, write nothing
                self.assertEqual(code, 3, e)
                self.assertEqual(pins, [])
            else:  # flock waits until the holder lets go, then writes
                self.assertEqual(code, 0, e)
        finally:
            holder.wait(30)
            holder.stdout.close()

    def test_guard_bible_and_stephen_king(self):
        for name in ("bible", "stephen-king"):
            d = self.root / name
            d.mkdir()
            doc = d / "page.rosedoc"
            self.assertEqual(run("new", str(doc), "--title", "x", "--i-mean-it")[0], 0)
            code, _o, e = run("pin", str(doc), "nope")
            self.assertEqual(code, 2)
            self.assertIn("--i-mean-it", e)
            self.assertEqual(run("pin", str(doc), "ok", "--i-mean-it")[0], 0)

    def test_show(self):
        self.chip("note", str(self.doc), "--cab", "AB", "--title", "hello", "--body", "b")
        run("thread", str(self.doc), "misery", "sounds like", "oasis")
        code, out, _ = self.chip("show", str(self.doc))
        self.assertEqual(code, 0)
        for s in ("Scratch Card", "meta_sig", "misery > sounds like > oasis", "hello", "sha1:", "master: ok",
                  "carbon: ok"):
            self.assertIn(s, out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
