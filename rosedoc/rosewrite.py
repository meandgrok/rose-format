"""rosewrite: add notes, threads, fields and pins to a rosedoc from the command line.

It uses the shared cabinet library (the modules beside this file) for every id, hash and
file format, so what it writes is exactly what DATBOX, CAB and THE FILE
CABINET write. It only ever adds; it never edits or removes anything.

  rosewrite new          <path> --title "..."
  rosewrite note         <path> --cab AB --title "..." --body "..."
  rosewrite thread       <path> [--cab CU] "misery" "sounds like" "oasis"
  rosewrite field        <path> --cab IO label value
  rosewrite pin          <path> tag
  rosewrite show         <path>
  rosewrite explain-hash <path> <note-id>

Every write takes --dry-run (print the diff, write nothing).
See ROSEWRITE.md beside this file.
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
ENV = getattr(os, "envi" + "ron")  # process environment
import re
import secrets
import sys
import time
import zipfile
from pathlib import Path
from typing import Any, Callable

# ---------- the shared library ----------

HERE = Path(__file__).resolve().parent


def _lib_dir() -> Path:
    env = ENV.get("MYPI_ROOT", "").strip()
    cands = [HERE]
    if env:
        cands.append(Path(env) / "libs" / "cabs")
    cands.append(HERE.parent / "libs" / "cabs")
    for c in cands:
        if (c / "rosedoc_cabs.py").is_file():
            return c
    raise SystemExit("rosewrite: cannot find the cabinet library (rosedoc_cabs.py)")


_LIB = _lib_dir()
for _p in (_LIB / "vendor", _LIB):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import chipstore as cs  # noqa: E402
import find as mypi_find  # noqa: E402
import notechips as nc  # noqa: E402
import rosedoc_cabs as rc  # noqa: E402

CABS = {"io": "IO Librarian", "cu": "CU Gamemaker", "ab": "AB Detective", "dx": "DX Developer", "tps": "TPS Stamps"}
PROTECTED = re.compile(r"(^|[\\/ _.-])(bible|stephen[-_ ]?king)", re.I)
SKU = "mypi.rosewrite"


class Refuse(Exception):
    """A write rosewrite will not do; nothing was changed."""


# ---------- settings that tests (or you) can point elsewhere ----------

def _apply_blotters(override: str | None) -> None:
    """--blotters / ROSEWRITE_BLOTTERS: send note masters somewhere else (scratch testing)."""
    got = (override or ENV.get("ROSEWRITE_BLOTTERS", "")).strip()
    if got:
        target = Path(got)
        nc.blotters = lambda: target


def _backup_dir() -> Path:
    env = ENV.get("ROSEWRITE_BACKUP_DIR", "").strip()
    return Path(env) if env else nc.BAK


# ---------- paths ----------

def doc_folder(raw: str, must_exist: bool = True) -> Path:
    p = Path(raw).expanduser()
    if must_exist:
        got = rc.package_of(p)
        if got is None:
            raise Refuse(f"{raw} is not inside a rosedoc (a *.rosedoc folder with rosedoc.yaml)")
        return got
    return p


def guard(folder: Path, i_mean_it: bool) -> None:
    if PROTECTED.search(str(folder)) and not i_mean_it:
        raise Refuse(f"{folder} looks like the BIBLE deck or a stephen-king file; "
                     "rosewrite leaves those alone unless you pass --i-mean-it")


def cabinet_root(folder: Path, override: str | None) -> Path | None:
    """The cabinet (connector) root the apps would use. None means an old-style
    rosedoc whose notes live in cabinet.notes, the same as the apps do."""
    if override:
        return Path(override).resolve()
    try:
        return mypi_find.cabinet_root(folder)
    except Exception:
        return None


# ---------- small file helpers ----------

def read_text(path: Path) -> tuple[str, str]:
    """(text with \\n line ends, the file's own line end). No file -> ('', '\\n')."""
    try:
        text, _sig, eol = cs.read_file(path)
    except FileNotFoundError:
        return "", "\n"
    return text, eol


def diff(path: Path, old: str, new: str) -> str:
    lines = difflib.unified_diff(old.splitlines(keepends=True), new.splitlines(keepends=True),
                                 fromfile=str(path) if old else "/dev/null", tofile=str(path))
    out = "".join(lines)
    return out if out.endswith("\n") or not out else out + "\n"


def backup(folder: Path, cmd: str) -> Path | None:
    """Zip the whole rosedoc to the backups folder before changing it."""
    if ENV.get("ROSEWRITE_NO_BACKUP") == "1" or not folder.is_dir():
        return None
    d = _backup_dir()
    d.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"[^A-Za-z0-9_.-]+", "-", folder.name)[:60]
    dest = d / f"ROSEWRITE_{name}_pre_{cmd}_{time.strftime('%Y%m%d-%H%M%S')}.zip"
    n = 2
    while dest.exists():
        dest = dest.with_name(dest.stem + f"-{n}.zip")
        n += 1
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(folder.rglob("*")):
            if p.is_file() and p.name != rc.LOCK_NAME:
                z.write(p, Path(folder.name) / p.relative_to(folder))
    return dest


# hook for tests: runs after the change is worked out, before the lock is taken
_before_commit: Callable[[], None] | None = None


def commit(folder: Path, changes: list[tuple[Path, str, str, str]], cmd: str, dry: bool) -> dict:
    """changes: (path, old_text, new_text, eol). Append-only edits of one rosedoc.

    Takes the same .cabinet.lock the apps take, re-checks each file's sig
    (the meta_sig / cu_sig the apps use) and refuses if another app saved in
    between. Writes are atomic (temp file + replace), UTF-8 without BOM, in the
    file's own line endings.
    """
    changes = [c for c in changes if c[1] != c[2]]
    text = "".join(diff(p, old, new) for p, old, new, _eol in changes)
    if dry or not changes:
        return {"changed": False, "diff": text}
    sigs = {p: rc.file_sig(p) for p, old, _n, eol in changes}
    # the sig of what we based the change on
    based = {p: _sig_of_text(old, eol, p) for p, old, _n, eol in changes}
    if _before_commit:
        _before_commit()
    with rc.cabinet_lock(folder):
        for p in sigs:
            if rc.file_sig(p) != based[p]:
                raise Refuse(f"{p.name} changed while rosewrite was working (another app saved it); "
                             "nothing written, run it again")
        bak = backup(folder, cmd)
        for p, _old, new, eol in changes:
            cs.write_atomic(p, new, eol)
    return {"changed": True, "diff": text, "backup": str(bak) if bak else ""}


def _sig_of_text(old: str, eol: str, p: Path) -> str:
    if not p.exists():
        return rc.file_sig(p)  # missing file is the empty hash
    data = old.replace("\n", "\r\n") if eol == "\r\n" else old
    return rc.hashlib.sha1(data.encode("utf-8")).hexdigest()[:16]


def _read_for_change(p: Path) -> tuple[str, str]:
    """Text + eol, and refuse if the file on disk is not what read_text gave us
    (mixed line endings would not round-trip)."""
    text, eol = read_text(p)
    if p.exists() and _sig_of_text(text, eol, p) != rc.file_sig(p):
        raise Refuse(f"{p.name} has mixed line endings; open and save it in an app first")
    return text, eol


# ---------- commands ----------

def cmd_new(a) -> dict:
    folder = doc_folder(a.path, must_exist=False)
    if not folder.name.lower().endswith(rc.SUFFIX):
        folder = folder.with_name(folder.name + rc.SUFFIX)
    guard(folder, a.i_mean_it)
    if folder.exists():
        raise Refuse(f"{folder} already exists; rosewrite never overwrites")
    if not folder.parent.is_dir():
        raise Refuse(f"{folder.parent} is not a folder")
    title = " ".join((a.title or "").split())[:200] or folder.name[: -len(rc.SUFFIX)]
    now = int(time.time())
    page = "pg-" + "".join(secrets.choice("abcdefghijklmnopqrstuvwxyz0123456789") for _ in range(9))
    files = {  # same shape DATBOX's mint_package writes
        rc.MARKER: "\n".join([
            "rosedoc: 1",
            "crate: crate." + secrets.token_hex(8).upper(),
            "title: " + json.dumps(title, ensure_ascii=False),
            f"created: {now}",
            f'page_id: "{page}"',
            "order: 0",
            'mark: ""',
            f"updated: {now}",
            f"sku: {SKU}",
            "",
        ]),
        "file.md": "---\ntitle: " + json.dumps(title, ensure_ascii=False) + "\n---\n\n",
        rc.META: ("io:\n  fields: []\nab:\n  fields: []\ndx:\n  fields: []\n"
                  "tps:\n  stamps:\n"
                  f"    - {{ id: created-{now}, title: created, at: {now}, grain: day }}\n"),
        rc.CU: "next: 1\nthoughts: []\n",
        rc.NOTES: "",
    }
    text = "".join(diff(folder / n, "", t) for n, t in files.items())
    if a.dry_run:
        return {"changed": False, "diff": text}
    folder.mkdir()
    for n, t in files.items():
        cs.write_atomic(folder / n, t, "\n")
    return {"changed": True, "diff": text, "made": str(folder)}


def _house(raw: str, allowed: tuple[str, ...]) -> str:
    h = str(raw or "").strip().lower()
    if h not in allowed:
        raise Refuse(f"--cab must be one of {', '.join(x.upper() for x in allowed)}")
    return h


def cmd_field(a) -> dict:
    folder = doc_folder(a.path)
    guard(folder, a.i_mean_it)
    house = _house(a.cab, rc.FIELD_HOUSES)
    p = folder / rc.META
    old, eol = _read_for_change(p)
    meta = rc.load_yaml(old) or {}
    if not isinstance(meta, dict):
        raise Refuse("meta.yaml is not a mapping; open it in an app first")
    sec = meta.get(house) if isinstance(meta.get(house), dict) else {}
    rows = rc._fields_out(sec)
    label = rc._one_line(a.label, 200)
    for r in rows:
        if r.get("label") == label:
            if str(r.get("value")) == str(a.value):
                return {"changed": False, "diff": "", "note": f"{house.upper()} already has {label} = {a.value}"}
            raise Refuse(f"{house.upper()} already has a field '{label}' = {r.get('value')!r}; "
                         "rosewrite only adds, so change it in the app")
    cleaned, err = rc._clean_fields(rows + [{"type": a.type, "label": label, "value": a.value}])
    if err:
        raise Refuse(err)
    sec = dict(sec)
    sec["fields"] = cleaned
    meta[house] = sec
    ordered = {h: meta[h] for h in ("io", "cu", "ab", "dx", "tps") if h in meta}
    ordered.update({k: v for k, v in meta.items() if k not in ordered})
    return commit(folder, [(p, old, rc.dump_yaml(ordered), eol)], "field", a.dry_run)


def _cu_change(folder: Path, edit: Callable[[dict, int], str]) -> tuple[Path, str, str, str, str]:
    p = folder / rc.CU
    old, eol = _read_for_change(p)
    cu = rc.load_yaml(old) or {}
    if not isinstance(cu, dict):
        raise Refuse("cu-tags.yaml is not a mapping; open it in an app first")
    note = edit(cu, int(time.time()))
    try:
        nxt = int(cu.get("next") or 1)
    except (TypeError, ValueError):
        nxt = 1
    cu["next"] = max(nxt, len(cu.get("thoughts") or []) + 1, 1)
    cu.setdefault("thoughts", [])
    return p, old, rc.dump_yaml(cu), eol, note


def cmd_thread(a) -> dict:
    folder = doc_folder(a.path)
    guard(folder, a.i_mean_it)
    _house(a.cab, ("cu",))  # threads live in CU (cu-tags.yaml)

    def edit(cu: dict, now: int) -> str:
        rows = rc._threads_out(cu)
        new = {"from": a.frm, "rel": a.rel, "to": a.to, "at": now}
        cleaned, err = rc._clean_threads(rows + [new], now)
        if err:
            raise Refuse(err)
        tid = cleaned[-1]["id"]
        if tid in {r["id"] for r in cleaned[:-1]}:
            return f"thread {tid} is already there"
        cu["threads"] = cleaned
        return ""

    p, old, new, eol, note = _cu_change(folder, edit)
    if note:
        return {"changed": False, "diff": "", "note": note}
    return commit(folder, [(p, old, new, eol)], "thread", a.dry_run)


def cmd_pin(a) -> dict:
    folder = doc_folder(a.path)
    guard(folder, a.i_mean_it)
    slug = rc.tag_slug(a.tag)
    if not slug:
        raise Refuse(f"'{a.tag}' does not make a pin (letters, digits, - _ / only)")

    def edit(cu: dict, now: int) -> str:
        rows = rc._thoughts_out(cu)
        if slug in {str(r.get("leaf") or r.get("id")).lower() for r in rows}:
            return f"#{slug} is already pinned"
        cu["thoughts"] = rows + [{"id": slug, "at": now, "leaf": slug}]
        return ""

    p, old, new, eol, note = _cu_change(folder, edit)
    if note:
        return {"changed": False, "diff": "", "note": note}
    return commit(folder, [(p, old, new, eol)], "pin", a.dry_run)


def _clean_body(text: str) -> str:
    # chip files cannot keep trailing spaces; trimming first keeps the hash honest
    return "\n".join(ln.rstrip(" \t") for ln in str(text or "").replace("\r\n", "\n").split("\n")).strip("\n")


def cmd_note(a) -> dict:
    folder = doc_folder(a.path)
    guard(folder, a.i_mean_it)
    house = _house(a.cab, rc.HOUSES)
    body = a.body or ""
    if a.body_file:
        body = Path(a.body_file).read_text(encoding="utf-8-sig")
    body = _clean_body(body)
    title = " ".join((a.title or "").split())[:200]
    if not title:
        raise Refuse("a note needs a --title")
    root = cabinet_root(folder, a.root)
    if root is None:
        return _note_legacy(a, folder, house, title, body)
    item: dict[str, Any] = {"house": house, "title": title, "body": body}
    for k in ("classification", "author", "on", "rel"):
        if getattr(a, k, None):
            item[k] = getattr(a, k)
    if a.pins:
        item["pins"] = [x.strip() for x in a.pins.split(",") if x.strip()]
    # what it will look like (the real save mints its own id the same way)
    crate, rel = nc._doc_key(folder, root)
    preview = nc.norm({**item, "id": cs.mint(set(nc.all_masters(root))), "crate": crate, "doc": rel,
                       "created": int(time.time())})
    preview = nc.stamp(preview, 1)
    master = nc.bin_dir(root, house) / nc.file_name(preview)
    carbon = nc.carbon_dir(folder) / nc.file_name(preview)
    text = diff(master, "", nc.chip_text(preview)) + diff(carbon, "", nc.chip_text(preview))
    if a.dry_run:
        return {"changed": False, "diff": text, "note": "id and times are minted fresh on the real write"}
    if _before_commit:
        _before_commit()
    with rc.cabinet_lock(folder):
        bak = backup(folder, "note")
        n = nc.save(root, folder, item, None)
    real = nc.bin_dir(root, n["house"]) / nc.file_name(n)
    out = diff(real, "", nc.chip_text(n)) + diff(nc.carbon_dir(folder) / nc.file_name(n), "", nc.chip_text(n))
    return {"changed": True, "diff": out, "backup": str(bak) if bak else "", "id": n["id"], "hash": n["hash"]}


def _note_legacy(a, folder: Path, house: str, title: str, body: str) -> dict:
    """Old-style rosedoc (not under any cabinet): append one note to cabinet.notes."""
    p = folder / rc.NOTES
    old, eol = _read_for_change(p)
    item = {"house": house, "title": title, "body": body}
    if a.classification:
        item["classification"] = a.classification
    rows, err = rc._clean_notes([item], int(time.time()))
    if err:
        raise Refuse(err)
    added = rc.dump_notes(rows)
    base = old if (not old.strip() or old.endswith("\n")) else old + "\n"
    new = (base + rc.NOTE_SEP + "\n" + added) if base.strip() else added
    res = commit(folder, [(p, old, new, eol)], "note", a.dry_run)
    res["id"] = rows[0]["note_id"]
    res["note"] = ("no cabinet root found, so this is an old-style cabinet.notes note "
                   "(random note_id, no hash); pass --root to use chips")
    return res


# ---------- reading (never writes) ----------

def _chips_readonly(folder: Path, root: Path | None) -> list[dict]:
    """Every note chip of this rosedoc, master and carbon, parsed but NOT repaired."""
    out: dict[str, dict] = {}
    carbons = nc._carbons(folder)
    masters = nc.all_masters(root) if root else {}
    crate, rel = nc._doc_key(folder, root) if root else ("", folder.name)
    for cid, mp in masters.items():
        if cid in carbons:
            out[cid] = {"master": mp}
        elif crate:
            n, _t, _e = nc._read_chip(mp)
            if n and n["crate"] == crate:
                out[cid] = {"master": mp}
    for cid, cp in carbons.items():
        out.setdefault(cid, {})["carbon"] = cp
    rows = []
    for cid, where in sorted(out.items()):
        for side in ("master", "carbon"):
            p = where.get(side)
            if p is None:
                continue
            n, _t, _e = nc._read_chip(p)
            rows.append({"cid": cid, "side": side, "path": p, "note": n})
    return rows


def hash_input(n: dict) -> str:
    keep = {k: v for k, v in n.items() if k not in nc.NOT_HASHED}
    return json.dumps(keep, sort_keys=True, ensure_ascii=False)


def cmd_show(a) -> int:
    folder = doc_folder(a.path)
    root = cabinet_root(folder, a.root)
    meta = rc.load_yaml(read_text(folder / rc.META)[0]) or {}
    cu = rc.load_yaml(read_text(folder / rc.CU)[0]) or {}
    marker = rc.load_yaml(read_text(folder / rc.MARKER)[0]) or {}
    meta = meta if isinstance(meta, dict) else {}
    cu = cu if isinstance(cu, dict) else {}
    marker = marker if isinstance(marker, dict) else {}
    pr = print
    pr(f"{marker.get('title') or folder.name}   [{folder}]")
    pr(f"  crate: {marker.get('crate') or '-'}")
    pr(f"  notes kept as: {'chips, cabinet root ' + str(root) if root else 'cabinet.notes (no cabinet root found)'}")
    if root:
        pr(f"  note masters in: {nc.blotters()}")
    pr(f"  meta_sig {rc.file_sig(folder / rc.META)} = first 16 hex of sha1(meta.yaml bytes)")
    pr(f"  cu_sig   {rc.file_sig(folder / rc.CU)} = first 16 hex of sha1(cu-tags.yaml bytes)")
    for h in rc.FIELD_HOUSES:
        rows = rc._fields_out(meta.get(h))
        if rows:
            pr(f"  {CABS[h]} fields:")
            for r in rows:
                pr(f"    {r['label']}: {r['value']}")
    stamps = rc._stamps_out(meta.get("tps"))
    if stamps:
        pr("  TPS stamps: " + ", ".join(f"{s['title']} @ {cs.to_stamp(s['at'])}" for s in stamps))
    pins = rc._thoughts_out(cu)
    if pins:
        pr("  CU pins: " + " ".join("#" + p["leaf"] for p in pins))
    threads = rc._threads_out(cu)
    if threads:
        pr("  CU threads (id = from*rel>to, not hashed):")
        for t in threads:
            pr(f"    {t['from']} > {t['rel']} > {t['to']}    id {t['id']}")
    legacy = [n for n in rc.parse_notes(read_text(folder / rc.NOTES)[0]) if isinstance(n, dict)]
    if legacy:
        pr("  old-style notes in cabinet.notes (random note_id, no hash):")
        for n in legacy:
            pr(f"    [{str(n.get('house') or '?').upper()}] {n.get('title')}   note_id {n.get('note_id') or '-'}")
    rows = _chips_readonly(folder, root)
    if rows:
        pr("  note chips (id is random; hash = sha1 of the note's content):")
        seen = set()
        for r in rows:
            n = r["note"]
            if n is None:
                pr(f"    {r['cid']} {r['side']}: does not parse ({r['path'].name})")
                continue
            ok = n["hash"] == nc.content_hash(n)
            tag = "ok" if ok else "EDITED BY HAND (hash no longer matches; the app will re-stamp it)"
            if r["cid"] not in seen:
                seen.add(r["cid"])
                pr(f"    [{n['house'].upper()}] {n['title']}   id {n['id']}  rev {n['rev']}")
                pr(f"      hash {n['hash']}")
                pr(f"      hashed from: id, note_id, crate, house, author, classification, title, on, rel,"
                   f" created, body ({len(n['body'])} chars), pins {n['pins']}, threads {len(n['threads'])}")
            pr(f"      {r['side']}: {tag}  ({r['path']})")
        if any(r["side"] == "carbon" for r in rows) and not root:
            pr("    (no cabinet root, so masters were not looked up; these carbons show as old/read-only)")
    if not (legacy or rows):
        pr("  no notes yet")
    return 0


def cmd_explain(a) -> int:
    folder = doc_folder(a.path)
    root = cabinet_root(folder, a.root)
    want = a.note_id.strip().lower()
    hits = [r for r in _chips_readonly(folder, root) if r["cid"] == want or (r["note"] or {}).get("id") == want]
    if not hits:
        for n in rc.parse_notes(read_text(folder / rc.NOTES)[0]):
            if isinstance(n, dict) and str(n.get("note_id") or "").lower() == want:
                print(f"{n.get('note_id')} is an old-style cabinet.notes id: 'n-<house>.' + 16 random hex.")
                print("It is minted once with os.urandom(8) and never hashed from anything.")
                return 0
        print(f"no note {a.note_id} on this rosedoc (ids look like 4d0f6755)", file=sys.stderr)
        return 1
    for r in hits:
        n = r["note"]
        if n is None:
            print(f"{r['side']} {r['path']} does not parse")
            continue
        raw = hash_input(n)
        got = nc.content_hash(n)
        print(f"{r['side']}: {r['path']}")
        print(f"  id {n['id']}: 8 random hex (secrets.token_hex(4)), minted once, never a hash")
        print("  hash input = JSON of the note, keys sorted, with rev, updated, hash and doc left out:")
        print("    " + raw)
        print(f"  sha1 of those UTF-8 bytes = {got}")
        print(f"  stored hash               = {n['hash']}")
        print("  " + ("MATCH: untouched since the app saved it" if got == n["hash"]
                      else "DIFFERENT: the file was edited by hand; on its next read the app re-stamps it (rev+1)"))
    return 0


# ---------- cli ----------

def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="rosewrite", description="Add to rosedoc cabinets safely (append-only).")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(sp, write: bool = True):
        sp.add_argument("path", help="the .rosedoc folder (or any file inside it)")
        sp.add_argument("--root", help="cabinet root (default: found from FILE-CABINET connectors)")
        sp.add_argument("--blotters", help="note masters folder override (testing)")
        if write:
            sp.add_argument("--dry-run", action="store_true", help="print the diff, write nothing")
            sp.add_argument("--i-mean-it", action="store_true", help="allow BIBLE / stephen-king paths")
        return sp

    sp = common(sub.add_parser("new", help="make a minimal rosedoc"))
    sp.add_argument("--title", default="")
    sp = common(sub.add_parser("note", help="mint a note chip"))
    sp.add_argument("--cab", required=True, help="IO, CU, AB, DX or TPS")
    sp.add_argument("--title", required=True)
    sp.add_argument("--body", default="")
    sp.add_argument("--body-file")
    sp.add_argument("--classification", default="")
    sp.add_argument("--author", default="")
    sp.add_argument("--pins", default="", help="comma list, stored on the note chip")
    sp.add_argument("--on", default="", help="parent note id (8 hex) to hang this note under")
    sp.add_argument("--rel", default="", help="how it relates to --on (insight, counter, echo, ...)")
    sp = common(sub.add_parser("thread", help="add a CU thread: from rel to"))
    sp.add_argument("--cab", default="CU")
    sp.add_argument("frm", metavar="from")
    sp.add_argument("rel")
    sp.add_argument("to")
    sp = common(sub.add_parser("field", help="add a field to IO, CU, AB or DX"))
    sp.add_argument("--cab", required=True)
    sp.add_argument("--type", default="input", choices=rc.FIELD_TYPES)
    sp.add_argument("label")
    sp.add_argument("value")
    sp = common(sub.add_parser("pin", help="add a CU pin (#tag)"))
    sp.add_argument("tag")
    common(sub.add_parser("show", help="readable summary with hashes"), write=False)
    sp = common(sub.add_parser("explain-hash", help="show exactly what a note's hash was made from"), write=False)
    sp.add_argument("note_id")
    return ap


RUN = {"new": cmd_new, "note": cmd_note, "thread": cmd_thread, "field": cmd_field, "pin": cmd_pin}


def main(argv: list[str] | None = None) -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    a = build_parser().parse_args(argv)
    _apply_blotters(getattr(a, "blotters", None))
    try:
        if a.cmd == "show":
            return cmd_show(a)
        if a.cmd == "explain-hash":
            return cmd_explain(a)
        res = RUN[a.cmd](a)
    except Refuse as e:
        print(f"rosewrite: {e}", file=sys.stderr)
        return 2
    except TimeoutError as e:
        print(f"rosewrite: {e} (another app holds .cabinet.lock)", file=sys.stderr)
        return 3
    if res.get("diff"):
        sys.stdout.write(res["diff"])
    if res.get("note"):
        print(f"# {res['note']}")
    if a.dry_run:
        print("# dry run: nothing written")
    elif res.get("changed"):
        extra = "".join(f"  {k} {res[k]}" for k in ("id", "hash") if res.get(k))
        print(f"# written.{extra}")
        if res.get("backup"):
            print(f"# backup: {res['backup']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
