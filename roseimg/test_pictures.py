"""pictures.py: pack, find, resolve, the catalog cache and thumbnails. Scratch folders only.

Every test builds its own words file, connection folder and connectors file in
a temp folder. The real names.yaml and connectors.yaml are only hashed, before
and after, to prove they were not touched.
    python test_pictures.py
"""

from __future__ import annotations

import hashlib
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import connections as C  # noqa: E402
import pictures as P  # noqa: E402
import rosedoc_cabs as RC  # noqa: E402

PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d4944415478da63f8cfc0f01f0005000201a1e0d2d80000000049454e44ae426082")


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else ""


def _real(fn):
    try:
        return fn()
    except (FileNotFoundError, OSError):
        return None  # standalone: there is no shared-folder config to protect


REAL = [q for q in (_real(C.path), _real(P.words_file)) if q is not None]
BEFORE = {str(p): sha(p) for p in REAL}


class PicturesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="pictures-"))
        self.words = self.tmp / "names.yaml"
        self.words.write_text("drawers:\n  libs: libs\nkinds:\n  still: roseimg\n  sketch: rosesketch\n", encoding="utf-8")
        self.home = self.tmp / "pics"
        (self.home / "leaves").mkdir(parents=True)
        self.pic = self.home / "leaves" / "leaf_study.png"
        self.pic.write_bytes(PNG)
        self.conn = self.tmp / "store" / "connectors.yaml"
        C.save([{"id": "5c7a0001", "name": "Scratch pictures", "path": str(self.home)}], self.conn)
        self.rows = C.rows(self.conn)
        P.set_cache_dir(self.tmp / "cache")
        P.forget()

    def tearDown(self) -> None:
        P.set_cache_dir(None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_kinds_come_from_the_words_file(self) -> None:
        self.assertEqual(P.kinds(self.words), {"still": "roseimg", "sketch": "rosesketch"})
        self.assertEqual(P.still_suffix(self.words), ".roseimg")
        self.words.write_text("kinds:\n  still: picbox\n", encoding="utf-8")
        self.assertEqual(P.still_suffix(self.words), ".picbox")  # renamed in her file, no code change

    def test_no_word_means_no_pack(self) -> None:
        self.words.write_text("drawers:\n  libs: libs\n", encoding="utf-8")
        r = P.pack(self.pic, words=self.words)
        self.assertFalse(r["ok"])
        self.assertTrue(self.pic.is_file())

    def test_pack_mirrors_convert(self) -> None:
        r = P.pack(self.pic, sku="cc.tfc", words=self.words)
        self.assertTrue(r["ok"], r)
        dest = self.home / "leaves" / "leaf_study.roseimg"
        self.assertEqual(r["folder"], dest)
        self.assertFalse(self.pic.exists())
        self.assertEqual((dest / "leaf_study.png").read_bytes(), PNG)
        for name in ("rosedoc.yaml", "meta.yaml", "cu-tags.yaml", "cabinet.notes"):
            self.assertTrue((dest / name).is_file(), name)
        self.assertTrue(P.is_still(dest, self.words))
        f = P.face(dest)
        self.assertEqual(f["crate"], r["crate"])
        self.assertRegex(f["crate"], r"^crate\.[0-9A-F]{16}$")
        self.assertEqual((f["title"], f["kind"], f["picture"], f["caption"]), ("leaf study", "still", "leaf_study.png", ""))
        raw = (dest / "rosedoc.yaml").read_bytes()
        self.assertNotIn(b"\r\n", raw)
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))

    def test_two_packs_never_share_a_crate(self) -> None:
        other = self.home / "other.png"
        other.write_bytes(PNG)
        a = P.pack(self.pic, words=self.words)
        b = P.pack(other, words=self.words)
        self.assertNotEqual(a["crate"], b["crate"])

    def test_refuses_and_leaves_things_alone(self) -> None:
        txt = self.home / "note.txt"
        txt.write_text("x", encoding="utf-8")
        self.assertFalse(P.pack(txt, words=self.words)["ok"])
        (self.home / "leaves" / "leaf_study.roseimg").mkdir()
        r = P.pack(self.pic, words=self.words)
        self.assertFalse(r["ok"])
        self.assertTrue(self.pic.is_file())

    def test_inside_a_package_is_refused(self) -> None:
        r = P.pack(self.pic, words=self.words)
        inner = r["folder"] / "leaf_study.png"
        again = P.pack(inner, words=self.words)
        self.assertFalse(again["ok"])
        self.assertTrue(inner.is_file())

    def test_failed_write_drops_the_half_built_folder(self) -> None:
        with mock.patch.object(P.shutil, "copy2", side_effect=OSError("disk full")):
            r = P.pack(self.pic, words=self.words)
        self.assertFalse(r["ok"])
        self.assertTrue(self.pic.is_file())
        self.assertFalse((self.home / "leaves" / "leaf_study.roseimg").exists())

    def test_failed_unlink_keeps_the_original_and_drops_the_package(self) -> None:
        with mock.patch.object(Path, "unlink", side_effect=OSError("in use")):
            r = P.pack(self.pic, words=self.words)
        self.assertFalse(r["ok"])
        self.assertEqual(self.pic.read_bytes(), PNG)
        self.assertFalse((self.home / "leaves" / "leaf_study.roseimg").exists())

    def test_resolve_finds_the_picture_by_crate(self) -> None:
        r = P.pack(self.pic, words=self.words)
        P.forget()
        got = P.resolve(r["crate"], self.rows, self.words)
        self.assertEqual(got["connection"], "5c7a0001")
        self.assertEqual(got["rel"], "leaves/leaf_study.roseimg")
        self.assertEqual(got["picture"], "leaves/leaf_study.roseimg/leaf_study.png")
        self.assertEqual(P.resolve(r["crate"][6:].lower(), self.rows, self.words)["picture"], got["picture"])

    def test_unknown_crate_is_not_guessed(self) -> None:
        P.pack(self.pic, words=self.words)
        P.forget()
        self.assertIsNone(P.resolve("crate.0000000000000000", self.rows, self.words))
        self.assertIsNone(P.resolve("leaf study", self.rows, self.words))
        self.assertIsNone(P.resolve("", self.rows, self.words))

    def test_a_moved_still_is_found_again(self) -> None:
        r = P.pack(self.pic, words=self.words)
        P.forget()
        self.assertIsNotNone(P.resolve(r["crate"], self.rows, self.words))
        (self.home / "elsewhere").mkdir()
        r["folder"].rename(self.home / "elsewhere" / "leaf_study.roseimg")
        got = P.resolve(r["crate"], self.rows, self.words)
        self.assertEqual(got["rel"], "elsewhere/leaf_study.roseimg")

    def test_trash_copy_ranks_last(self) -> None:
        r = P.pack(self.pic, words=self.words)
        (self.home / "_trash").mkdir()
        shutil.copytree(r["folder"], self.home / "_trash" / "leaf_study.roseimg")
        P.forget()
        self.assertEqual(P.resolve(r["crate"], self.rows, self.words)["rel"], "leaves/leaf_study.roseimg")

    def test_outside_every_connection_does_not_resolve(self) -> None:
        r = P.pack(self.pic, words=self.words)
        P.forget()
        self.assertIsNone(P.resolve(r["crate"], [], self.words))

    # ---------- IMGLIB 20261125: find, fast resolve, the cache file, sketches, thumbnails ----------

    def _sketch(self, name: str, preview: bool = True) -> Path:
        d = self.home / "sketches" / (name + ".rosesketch")
        d.mkdir(parents=True)
        (d / "rosedoc.yaml").write_text(f"rosedoc: 1\ncrate: crate.5CE7C400000000{len(name):02d}\nkind: sketch\ntitle: \"{name}\"\n"
                                        + ('preview: "preview.png"\n' if preview else ""), encoding="utf-8")
        if preview:
            (d / "preview.png").write_bytes(PNG)
        (d / "page.sketch").write_text("{}", encoding="utf-8")
        return d

    def test_find_lists_loose_pictures_as_unpacked(self) -> None:
        got = P.find(rows=self.rows, words=self.words)
        self.assertEqual(got["total"], 1)
        f = got["faces"][0]
        self.assertEqual((f["kind"], f["packed"], f["crate"], f["rel"], f["picture"]), ("plain", False, "", "leaves/leaf_study.png", "leaves/leaf_study.png"))
        self.assertEqual(f["connection_name"], "Scratch pictures")
        self.assertEqual(got["words"], {"still": "roseimg", "sketch": "rosesketch"})

    def test_find_after_pack_shows_the_still_not_the_loose_file(self) -> None:
        P.find(rows=self.rows, words=self.words)  # a catalog exists
        r = P.pack(self.pic, words=self.words)
        self.assertTrue(P.note_packed("5c7a0001", "leaves/leaf_study.roseimg", self.rows, self.words))
        faces = P.find(rows=self.rows, words=self.words)["faces"]
        self.assertEqual([(f["kind"], f["packed"], f["crate"]) for f in faces], [("still", True, r["crate"])])
        self.assertEqual(faces[0]["picture"], "leaves/leaf_study.roseimg/leaf_study.png")

    def test_find_by_name_crate_kind_and_connection(self) -> None:
        r = P.pack(self.pic, words=self.words)
        (self.home / "dusk_hills.jpg").write_bytes(PNG)
        self._sketch("moth wing")
        P.forget()
        allf = P.find(rows=self.rows, words=self.words, fresh=True)
        self.assertEqual(allf["total"], 3)
        self.assertEqual([f["packed"] for f in allf["faces"]], [True, True, False])  # packed first
        self.assertEqual([f["title"] for f in P.find("LEAF", rows=self.rows, words=self.words)["faces"]], ["leaf study"])
        self.assertEqual([f["name"] for f in P.find("dusk hills", rows=self.rows, words=self.words)["faces"]], ["dusk_hills.jpg"])
        self.assertEqual(P.find(r["crate"], rows=self.rows, words=self.words)["faces"][0]["crate"], r["crate"])
        self.assertEqual(P.find(r["crate"][6:14].lower(), rows=self.rows, words=self.words)["faces"][0]["crate"], r["crate"])
        self.assertEqual(P.find("crate.0000", rows=self.rows, words=self.words)["total"], 0)  # crates only, never titles
        self.assertEqual([f["kind"] for f in P.find(rows=self.rows, kinds_on=["sketch"], words=self.words)["faces"]], ["sketch"])
        self.assertEqual({f["kind"] for f in P.find(rows=self.rows, kinds_on=["still", "plain"], words=self.words)["faces"]}, {"still", "plain"})
        self.assertEqual(P.find(rows=self.rows, connections_on=["nope"], words=self.words)["total"], 0)
        page = P.find(rows=self.rows, words=self.words, limit=2, offset=2)
        self.assertEqual((page["total"], len(page["faces"])), (3, 1))

    def test_spares_stay_out_of_find_unless_asked(self) -> None:
        (self.home / "_trash").mkdir()
        (self.home / "_trash" / "old.png").write_bytes(PNG)
        self.assertEqual(P.find(rows=self.rows, words=self.words)["total"], 1)
        self.assertEqual(P.find(rows=self.rows, words=self.words, spares=True)["total"], 2)

    def test_sketch_resolves_to_its_preview(self) -> None:
        d = self._sketch("moth")
        bare = self._sketch("lantern", preview=False)
        P.forget()
        got = P.resolve("crate.5CE7C40000000004", self.rows, self.words)
        self.assertEqual((got["kind"], got["picture"], got["showable"]), ("sketch", "sketches/moth.rosesketch/preview.png", True))
        none = P.resolve("crate.5CE7C40000000007", self.rows, self.words)
        self.assertEqual((none["kind"], none["picture"], none["showable"]), ("sketch", "", False))
        self.assertTrue(d.is_dir() and bare.is_dir())

    def test_a_miss_on_a_fresh_catalog_does_not_walk(self) -> None:
        P.pack(self.pic, words=self.words)
        P.forget()
        P.resolve("crate.0000000000000001", self.rows, self.words)  # builds the catalog
        with mock.patch.object(P, "_scan", side_effect=AssertionError("walked")):
            for i in range(20):
                self.assertIsNone(P.resolve("crate.00000000000000%02d" % (i + 10), self.rows, self.words))

    def test_a_miss_on_an_old_catalog_walks_in_the_background(self) -> None:
        P.resolve("crate.0000000000000001", self.rows, self.words)
        P._CAT["at"] -= P.FRESH_S + 1
        with mock.patch.object(P, "refresh_soon") as soon, mock.patch.object(P, "_scan", side_effect=AssertionError("walked")):
            self.assertIsNone(P.resolve("crate.0000000000000002", self.rows, self.words))
        soon.assert_called_once()

    def test_another_rom_reads_the_cache_file_instead_of_walking(self) -> None:
        r = P.pack(self.pic, words=self.words)
        P.forget()
        self.assertIsNotNone(P.resolve(r["crate"], self.rows, self.words))
        files = list((self.tmp / "cache").glob("catalog-*.json"))
        self.assertEqual(len(files), 1)
        P.set_cache_dir(self.tmp / "cache")  # a fresh process: empty memory, same cache folder
        with mock.patch.object(P, "_scan", side_effect=AssertionError("walked")):
            self.assertEqual(P.resolve(r["crate"], self.rows, self.words)["rel"], "leaves/leaf_study.roseimg")

    def test_a_pack_in_one_rom_is_seen_by_another_without_a_walk(self) -> None:
        P.find(rows=self.rows, words=self.words)
        r = P.pack(self.pic, words=self.words)
        P.note_packed("5c7a0001", "leaves/leaf_study.roseimg", self.rows, self.words)
        P.set_cache_dir(self.tmp / "cache")
        with mock.patch.object(P, "_scan", side_effect=AssertionError("walked")):
            self.assertEqual(P.resolve(r["crate"], self.rows, self.words)["crate"], r["crate"])

    def test_a_renamed_word_never_reuses_an_old_catalog(self) -> None:
        r = P.pack(self.pic, words=self.words)
        P.forget()
        self.assertIsNotNone(P.resolve(r["crate"], self.rows, self.words))
        self.words.write_text("kinds:\n  still: picbox\n", encoding="utf-8")
        self.assertIsNone(P.resolve(r["crate"], self.rows, self.words))  # .roseimg is no longer her word

    def test_cache_is_never_written_inside_a_connection(self) -> None:
        P.set_cache_dir(self.home / "cache-here")
        P.find(rows=self.rows, words=self.words)
        self.assertFalse((self.home / "cache-here").exists())

    def test_thumbnails_are_made_once_outside_the_picture_folder(self) -> None:
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("no Pillow: callers fall back to raw")
        big = self.home / "wide.png"
        Image.new("RGB", (900, 300), (90, 130, 80)).save(big)
        before = sorted(p.name for p in self.home.rglob("*"))
        got = P.thumb(big, 200, P._roots(self.rows))
        self.assertIsNotNone(got)
        out, ctype = got
        self.assertEqual(ctype, "image/webp")
        self.assertIn(self.tmp / "cache", out.parents)
        with Image.open(out) as im:
            self.assertEqual(im.size, (256, 85))  # 200 snaps up to 256
        self.assertEqual(P.thumb(big, 256, P._roots(self.rows))[0], out)
        self.assertEqual(sorted(p.name for p in self.home.rglob("*")), before)
        svg = self.home / "mark.svg"
        svg.write_text("<svg xmlns='http://www.w3.org/2000/svg'/>", encoding="utf-8")
        self.assertIsNone(P.thumb(svg, 256, P._roots(self.rows)))
        (self.home / "broken.png").write_bytes(b"not a png")
        self.assertIsNone(P.thumb(self.home / "broken.png", 256, P._roots(self.rows)))


    def test_zz_real_files_untouched(self) -> None:
        self.assertEqual({str(p): sha(p) for p in REAL}, BEFORE)


class SetFaceTests(unittest.TestCase):
    """set_face edits only the title and caption lines; package_of takes her still word; the cabinets work on a still."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="setface-"))
        self.words = self.tmp / "names.yaml"
        self.words.write_text("kinds:\n  still: roseimg\n  sketch: rosesketch\n", encoding="utf-8")
        self.home = self.tmp / "pics"
        self.home.mkdir()
        pic = self.home / "leaf.png"
        pic.write_bytes(PNG)
        self.folder = P.pack(pic, sku="cc.tfc", words=self.words)["folder"]
        self.marker = self.folder / "rosedoc.yaml"

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def doc(self) -> dict:
        return P.yaml.safe_load(self.marker.read_text(encoding="utf-8"))

    def lines(self) -> list[bytes]:
        return self.marker.read_bytes().splitlines(keepends=True)

    def test_only_the_title_and_caption_lines_change(self) -> None:
        was = self.lines()
        r = P.set_face(self.folder, title="Leaf: study #2", caption="Wet, after rain.", words=self.words)
        self.assertTrue(r["ok"] and r["changed"], r)
        now = self.lines()
        self.assertEqual(len(now), len(was))
        diff = [i for i, (a, b) in enumerate(zip(was, now)) if a != b]
        self.assertEqual([was[i].split(b":")[0] for i in diff], [b"title", b"caption"])
        d = self.doc()
        self.assertEqual((d["title"], d["caption"]), ("Leaf: study #2", "Wet, after rain."))
        self.assertEqual(r["face"]["title"], "Leaf: study #2")
        self.assertEqual(r["sig"], P.face_sig(self.folder))

    def test_one_field_alone_and_a_no_op_writes_nothing(self) -> None:
        r = P.set_face(self.folder, caption="only this", words=self.words)
        self.assertTrue(r["changed"])
        self.assertEqual(self.doc()["title"], "leaf")
        raw, mt = self.marker.read_bytes(), self.marker.stat().st_mtime_ns
        r = P.set_face(self.folder, title="leaf", caption="only this", words=self.words)
        self.assertTrue(r["ok"] and not r["changed"])
        self.assertEqual((self.marker.read_bytes(), self.marker.stat().st_mtime_ns), (raw, mt))

    def test_crlf_and_bom_and_other_keys_survive(self) -> None:
        raw = self.marker.read_bytes().replace(b"\n", b"\r\n")
        self.marker.write_bytes(b"\xef\xbb\xbf" + raw)
        keep = {k: v for k, v in self.doc().items() if k not in ("title", "caption")}
        P.set_face(self.folder, title="New", caption="Cap", words=self.words)
        now = self.marker.read_bytes()
        self.assertTrue(now.startswith(b"\xef\xbb\xbf"))
        self.assertEqual(now.count(b"\r\n"), now.count(b"\n"))
        d = self.doc()
        self.assertEqual({k: v for k, v in d.items() if k not in ("title", "caption")}, keep)

    def test_values_are_one_clean_line_and_limits_hold(self) -> None:
        r = P.set_face(self.folder, title='  Fern "wet" \u2014 \u00e9 \U0001F33F  ', caption="a\n\tb\r\nc", words=self.words)
        self.assertTrue(r["ok"], r)
        d = self.doc()
        self.assertEqual((d["title"], d["caption"]), ('Fern "wet" \u2014 \u00e9 \U0001F33F', "a b c"))
        was = self.marker.read_bytes()
        for kw in ({"title": "   "}, {"title": "x" * 121}, {"caption": "y" * 281}, {"title": 5}, {}):
            self.assertFalse(P.set_face(self.folder, words=self.words, **kw)["ok"], kw)
        self.assertEqual(self.marker.read_bytes(), was)
        self.assertTrue(P.set_face(self.folder, title="x" * 120, caption="", words=self.words)["ok"])
        self.assertEqual(self.doc()["caption"], "")

    def test_a_missing_caption_line_is_added_after_the_picture_line(self) -> None:
        text = self.marker.read_text(encoding="utf-8").replace('caption: ""\n', "")
        self.marker.write_text(text, encoding="utf-8", newline="\n")
        keep = {k: v for k, v in self.doc().items()}
        self.assertTrue(P.set_face(self.folder, caption="added", words=self.words)["changed"])
        names = [ln.split(":")[0] for ln in self.marker.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(names[names.index("picture") + 1], "caption")
        d = self.doc()
        self.assertEqual({k: v for k, v in d.items() if k != "caption"}, keep)
        self.assertEqual(d["caption"], "added")

    def test_a_title_over_several_lines_is_refused_untouched(self) -> None:
        text = self.marker.read_text(encoding="utf-8").replace('title: "leaf"\n', "title: >\n  folded\n  words\n")
        self.marker.write_text(text, encoding="utf-8", newline="\n")
        was = self.marker.read_bytes()
        r = P.set_face(self.folder, title="x", words=self.words)
        self.assertFalse(r["ok"])
        self.assertEqual(self.marker.read_bytes(), was)

    def test_a_stale_save_is_refused(self) -> None:
        old = P.face_sig(self.folder)
        self.assertTrue(P.set_face(self.folder, title="A", expect=old, words=self.words)["ok"])
        r = P.set_face(self.folder, title="B", expect=old, words=self.words)
        self.assertTrue(r["stale"] and not r["ok"])
        self.assertEqual(self.doc()["title"], "A")
        self.assertTrue(P.set_face(self.folder, title="B", expect=r["sig"], words=self.words)["ok"])

    def test_only_a_still_is_edited(self) -> None:
        rd = self.home / "page.rosedoc"
        rd.mkdir()
        (rd / "rosedoc.yaml").write_text('rosedoc: 1\ncrate: crate.0000000000000001\ntitle: "page"\n', encoding="utf-8")
        sk = self.home / "m.rosesketch"
        sk.mkdir()
        (sk / "rosedoc.yaml").write_text('rosedoc: 1\ncrate: crate.0000000000000002\nkind: sketch\ntitle: "m"\n', encoding="utf-8")
        plain = self.home / "plain.roseimg"
        plain.mkdir()
        before = {p: (p / "rosedoc.yaml").read_bytes() for p in (rd, sk)}
        for p in (rd, sk, plain, self.home / "leaf.roseimg" / "leaf.png"):
            self.assertFalse(P.set_face(p, title="x", words=self.words)["ok"], p)
        self.assertEqual({p: (p / "rosedoc.yaml").read_bytes() for p in (rd, sk)}, before)

    def test_no_stray_files_are_left(self) -> None:
        P.set_face(self.folder, title="T", caption="C", words=self.words)
        names = sorted(p.name for p in self.folder.iterdir())
        self.assertFalse([n for n in names if ".tmp" in n or n.endswith((".bak", "~"))], names)

    def test_package_of_takes_her_still_word_and_nothing_else_changes(self) -> None:
        pic = self.folder / "leaf.png"
        self.assertIsNone(RC.package_of(pic))                      # the old default: only a .rosedoc
        self.assertIsNone(RC.package_of(self.folder))
        self.assertEqual(RC.package_of(pic, (".roseimg",)), self.folder.resolve())
        self.assertEqual(RC.package_of(self.folder, [".ROSEIMG"]), self.folder.resolve())
        self.assertEqual(RC.package_of(pic, ".roseimg"), self.folder.resolve())
        self.assertIsNone(RC.package_of(pic, (".other",)))
        self.assertIsNone(RC.package_of(pic, ("", None)))
        rd = self.home / "page.rosedoc"
        rd.mkdir()
        (rd / "rosedoc.yaml").write_text("rosedoc: 1\n", encoding="utf-8")
        self.assertEqual(RC.package_of(rd), rd.resolve())
        self.assertEqual(RC.package_of(rd, (".roseimg",)), rd.resolve())
        bare = self.home / "bare.roseimg"
        bare.mkdir()
        self.assertIsNone(RC.package_of(bare, (".roseimg",)))     # no rosedoc.yaml, no package

    def test_the_cabinets_read_and_write_a_still_and_leave_its_face_alone(self) -> None:
        pic = self.folder / "leaf.png"
        marker_before, pic_before = sha(self.marker), sha(pic)
        view = RC.read_cabinets(self.folder, self.home)
        self.assertTrue(view["ok"])
        self.assertEqual(view["title"], "leaf")
        out = RC.write_cabinets(self.folder, {
            "io": {"fields": [{"type": "input", "label": "medium", "value": "ink"}]},
            "cu": {"thoughts": [{"leaf": "fern"}]},
            "meta_sig": view["meta_sig"], "cu_sig": view["cu_sig"]}, self.home)
        self.assertTrue(out["ok"], out)
        back = RC.read_cabinets(self.folder, self.home)
        self.assertEqual([f["label"] for f in back["io"]["fields"]], ["medium"])
        self.assertEqual([t["leaf"] for t in back["cu"]["thoughts"]], ["fern"])
        self.assertEqual((sha(self.marker), sha(pic)), (marker_before, pic_before))
        P.set_face(self.folder, title="Changed", words=self.words)   # a face edit leaves the cabinets alone
        self.assertEqual([f["label"] for f in RC.read_cabinets(self.folder, self.home)["io"]["fields"]], ["medium"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
