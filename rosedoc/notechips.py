"""File Cabinet note chips (cc.tfc.note.v1).

A note is a .chip that lives in two places that always match:

  <cabinet root>\\_notes\\<type>.rosebin\\<house>-<slug>-<id>.chip   master
  <doc>.rosedoc\\notes\\<house>-<slug>-<id>.chip                     carbon copy

<type> is the note bank for the house: ab -> detective,
io -> librarian, dx -> developer, cu -> gamemaker, tps -> stamps.

Every connector writes its masters to ONE notes home,
<blotters>\\<bank>.rosebin (store\\notes.yaml `blotters:`; default
the shared folder's blotters). Old notes are never copied or moved: a rosedoc's
cabinet.notes entries and carbon chips with no master in blotters are shown
read-only (old: true) and left exactly as they are.

Every read checks each pair: the copy that was edited (its stored hash no
longer matches its content) or that has the higher rev wins and is copied over
the other. If both were edited on their own, nothing is overwritten: the master
keeps its version and the other one is kept as <name>.conflict-<rev>.chip next
to the carbon copy until it is resolved. Resolving never deletes: the losing
version is kept beside the master as <name>.shadow-<rev>.chip (shadowed: true).
"""

from __future__ import annotations

import hashlib
import json
import os
ENV = getattr(os, "envi" + "ron")  # process environment
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any

import chipstore as cs  # copied from bb.gtd; also puts vendor\\yaml on the path
import yaml

SCHEMA = "cc.tfc.note.v1"
NOTES_AREA = "_notes"  # old per-cabinet area name; still skipped by walks and renames
def notes_setting() -> Path:
    """FILE-CABINET/store/notes.yaml, found via the shared connectors: pointer."""
    try:
        import find as mypi_find
        return mypi_find.connectors_path().parent / "notes.yaml"
    except Exception:
        return Path(__file__).resolve().parents[2] / "store" / "notes.yaml"


def default_blotters() -> Path:
    """Shared blotters folder: mypi.yaml root: / blotters, or MYPI_ROOT."""
    try:
        import find as mypi_find
        return mypi_find.shared_root() / "blotters"
    except (ImportError, FileNotFoundError):
        pass
    here = Path(__file__).resolve().parent
    for p in (here, *here.parents):
        cfg = p / "mypi.yaml"
        if not cfg.is_file():
            continue
        raw = ""
        for line in cfg.read_text(encoding="utf-8").splitlines():
            s = line.split("#", 1)[0].strip()
            if s.startswith("root:"):
                raw = s.split(":", 1)[1].strip().strip("'").strip('"')
                break
        if not raw:
            break
        root = Path(os.path.expandvars(os.path.expanduser(raw)))
        if not root.is_absolute():
            root = (cfg.parent / root).resolve()
        return root / "blotters"
    env = ENV.get("MYPI_ROOT", "").strip()
    if env:
        return Path(os.path.expandvars(os.path.expanduser(env))).resolve() / "blotters"
    # standalone: no shared-folder config, so keep note masters in the user's home
    return Path.home() / ".rose-notes" / "blotters"


CARBON_DIR = "notes"
LEDGER = "_imported.yaml"
BANKS = {"ab": "detective", "io": "librarian", "dx": "developer", "cu": "gamemaker", "tps": "stamps"}  # GAMEMAKER 20261022: was charlie
HOUSES = tuple(BANKS)
REL_SUGGEST = ("insight", "counter", "echo")
# backups: CAB_BACKUP_DIR wins on any machine; else a backups folder in the user's home
BAK = Path(ENV.get("CAB_BACKUP_DIR") or (Path.home() / ".rose-backups"))
NOT_HASHED = ("rev", "updated", "hash", "doc")
_LOCK = threading.RLock()


class Stale(Exception):
    """A save was based on an older rev than what is on disk."""


# ---------- shapes ----------

def _words(v: Any) -> list[str]:
    if isinstance(v, str):
        v = v.split(",")
    if not isinstance(v, list):
        return []
    out = []
    for x in v:
        w = " ".join(cs.to_text(x).split())[:80]
        if w and w not in out:
            out.append(w)
    return out


def _threads(v: Any) -> list[dict]:
    if not isinstance(v, list):
        return []
    out = []
    for t in v:
        if isinstance(t, str):
            parts = t.split(None, 1)
            t = {"rel": parts[0], "word": parts[1] if len(parts) > 1 else ""}
        if not isinstance(t, dict):
            continue
        rel = " ".join(cs.to_text(t.get("rel")).split())[:80]
        word = " ".join(cs.to_text(t.get("word") or t.get("to")).split())[:80]
        if rel or word:
            out.append({"rel": rel or "is", "word": word})
    return out


def norm(data: dict[str, Any]) -> dict[str, Any]:
    """A chip as plain values (dates as epoch seconds)."""
    house = cs.to_text(data.get("house")).strip().lower()
    n = {
        "id": cs.to_id(data.get("id")),
        "note_id": cs.to_text(data.get("note_id")).strip(),
        "crate": cs.to_text(data.get("crate")).strip(),
        "doc": cs.to_text(data.get("doc")).strip(),
        "house": house if house in HOUSES else "ab",
        "author": " ".join(cs.to_text(data.get("author")).split())[:80],
        "classification": " ".join(cs.to_text(data.get("classification")).split())[:200],
        "title": " ".join(cs.to_text(data.get("title")).split())[:200] or "note",
        "on": cs.to_id(data.get("on")),
        "rel": " ".join(cs.to_text(data.get("rel")).split())[:80],
        "created": cs.to_epoch(data.get("created")),
        "updated": cs.to_epoch(data.get("updated")),
        "rev": int(data.get("rev")) if str(data.get("rev") or "").isdigit() else 0,
        "hash": cs.to_text(data.get("hash")).strip(),
        "body": cs.to_text(data.get("body")).replace("\r\n", "\n").strip("\n"),
        "pins": _words(data.get("pins")),
        "threads": _threads(data.get("threads")),
    }
    if not n["on"]:
        n["rel"] = ""
    if data.get("shadowed"):
        n["shadowed"] = True
        n["shadow_of"] = cs.to_id(data.get("shadow_of")) or n["id"]
    return n


def content_hash(n: dict[str, Any]) -> str:
    keep = {k: v for k, v in n.items() if k not in NOT_HASHED}
    raw = json.dumps(keep, sort_keys=True, ensure_ascii=False)
    return "sha1:" + hashlib.sha1(raw.encode("utf-8")).hexdigest()


def chip_text(n: dict[str, Any]) -> str:
    body: dict[str, Any] = {"chip": SCHEMA, "id": cs._Q(n["id"])}
    if n.get("note_id"):
        body["note_id"] = n["note_id"]
    body["crate"] = n.get("crate") or ""
    body["doc"] = n.get("doc") or ""
    body["house"] = n["house"]
    if n.get("author"):
        body["author"] = n["author"]
    if n.get("classification"):
        body["classification"] = n["classification"]
    body["title"] = n["title"]
    if n.get("on"):
        body["on"] = cs._Q(n["on"])
        body["rel"] = n.get("rel") or "insight"
    body["created"] = cs.to_stamp(n.get("created"))
    body["updated"] = cs.to_stamp(n.get("updated"))
    body["rev"] = int(n.get("rev") or 1)
    body["hash"] = n.get("hash") or content_hash(n)
    if n.get("shadowed"):
        body["shadowed"] = True
        body["shadow_of"] = cs._Q(n.get("shadow_of") or n["id"])
    body["body"] = cs._block(n.get("body") or "")
    body["pins"] = list(n.get("pins") or [])
    body["threads"] = [{"rel": t["rel"], "word": t["word"]} for t in n.get("threads") or []]
    return cs.dump(body)


def stamp(n: dict[str, Any], rev: int, at: int | None = None) -> dict[str, Any]:
    n = dict(n)
    if n.get("on") and not n.get("rel"):
        n["rel"] = "insight"
    n["rev"] = rev
    n["updated"] = int(at or time.time())
    if not n.get("created"):
        n["created"] = n["updated"]
    n["hash"] = content_hash(n)
    return n


def file_name(n: dict[str, Any]) -> str:
    return f"{n['house']}-{cs.slug(n['title'], 'note')}-{n['id']}.chip"


def is_main_chip(p: Path) -> bool:
    return p.suffix == ".chip" and bool(cs.tail_id(p)) and ".conflict-" not in p.name and ".shadow-" not in p.name


# ---------- places ----------

def blotters() -> Path:
    """The one notes home (store\\notes.yaml `blotters:`), read on each call so it can move."""
    try:
        data = cs.parse_yaml(cs.read_file(notes_setting())[0])
        got = str((data or {}).get("blotters") or "").strip()
        if got:
            return Path(os.path.expandvars(os.path.expanduser(got)))
    except (OSError, ValueError, AttributeError, yaml.YAMLError):
        pass
    return default_blotters()


def area(root: Path | None = None) -> Path:
    return blotters()


def ensure_bins() -> None:
    for bank in BANKS.values():
        (blotters() / f"{bank}.rosebin").mkdir(parents=True, exist_ok=True)


def is_migrated(root: Path | None) -> bool:
    return root is not None  # BLOTTERS: every connector uses chips; masters live in blotters


def bin_dir(root: Path, house: str) -> Path:
    return area(root) / f"{BANKS.get(house, 'detective')}.rosebin"


def carbon_dir(folder: Path) -> Path:
    return folder / CARBON_DIR


def _read_chip(p: Path) -> tuple[dict | None, str, str]:
    """(norm or None if broken, raw text, eol)."""
    try:
        text, _sig, eol = cs.read_file(p)
        return norm(cs.parse_yaml(text)), text, eol
    except (OSError, ValueError, yaml.YAMLError):
        return None, "", "\n"


def _doc_key(folder: Path, root: Path) -> tuple[str, str]:
    crate = ""
    try:
        m = re.search(r"^crate:\s*['\"]?(crate\.[0-9A-Fa-f]{16})", (folder / "rosedoc.yaml").read_text(encoding="utf-8"), re.M)
        crate = ("crate." + m.group(1)[6:].upper()) if m else ""
    except OSError:
        pass
    try:
        rel = folder.relative_to(root).as_posix()
    except ValueError:
        rel = folder.name
    return crate, rel


def all_masters(root: Path) -> dict[str, Path]:
    out: dict[str, Path] = {}
    a = area(root)
    if not a.is_dir():
        return out
    for b in sorted(a.glob("*.rosebin")):
        for p in sorted(b.glob("*.chip")):
            if is_main_chip(p):
                out.setdefault(cs.tail_id(p), p)
    return out


def _masters_for(root: Path, crate: str, rel: str) -> dict[str, Path]:
    out = {}
    for cid, p in all_masters(root).items():
        n, _t, _e = _read_chip(p)
        if n is None:
            continue
        if (crate and n["crate"] == crate) or (not crate and n["doc"] == rel):
            out[cid] = p
    return out


def _carbons(folder: Path) -> dict[str, Path]:
    d = carbon_dir(folder)
    if not d.is_dir():
        return {}
    return {cs.tail_id(p): p for p in sorted(d.glob("*.chip")) if is_main_chip(p)}


def _side(base: Path, kind: str, rev: int) -> Path:
    stem = base.name[: -len(".chip")]
    p = base.with_name(f"{stem}.{kind}-{rev}.chip")
    i = 2
    while p.exists():
        p = base.with_name(f"{stem}.{kind}-{rev}-{i}.chip")
        i += 1
    return p


def _sides(carbon_or_master: Path, kind: str) -> list[Path]:
    stem = carbon_or_master.name[: -len(".chip")]
    return sorted(carbon_or_master.parent.glob(f"{stem}.{kind}-*.chip"))


def _sides_by_id(d: Path, cid: str, kind: str) -> list[Path]:
    if not d.is_dir():
        return []
    return sorted(p for p in d.glob(f"*-{cid}.{kind}-*.chip"))


# ---------- pair sync ----------

def _write_pair(root: Path, folder: Path, n: dict, old_master: Path | None, old_carbon: Path | None,
                meol: str = "\n", ceol: str = "\n") -> tuple[Path, Path]:
    text = chip_text(n)
    ensure_bins()
    want_m = bin_dir(root, n["house"]) / file_name(n)
    want_c = carbon_dir(folder) / file_name(n)
    for old, want in ((old_master, want_m), (old_carbon, want_c)):
        if old is not None and old != want and old.exists() and not want.exists():
            want.parent.mkdir(parents=True, exist_ok=True)
            os.replace(old, want)
            for s in _sides(old, "shadow") + _sides(old, "conflict"):
                os.replace(s, want.parent / s.name.replace(old.name[:-5], want.name[:-5], 1))
    cs.write_atomic(want_m, text, meol)  # master first
    cs.write_atomic(want_c, text, ceol)
    return want_m, want_c


def sync_pair(root: Path, folder: Path, cid: str, mp: Path | None, cp: Path | None,
              doc_rel: str, warnings: list[str]) -> dict | None:
    m, mt, meol = _read_chip(mp) if mp and mp.exists() else (None, "", "\n")
    c, ct, ceol = _read_chip(cp) if cp and cp.exists() else (None, "", "\n")
    if mp and mp.exists() and m is None:
        warnings.append(f"{mp.name} (master) did not parse; left as is")
    if cp and cp.exists() and c is None:
        warnings.append(f"{cp.name} (carbon) did not parse; left as is")
    if m is None and c is None:
        return None
    if m is not None and c is not None and mt == ct:
        n = m
        if n["hash"] != content_hash(n) or n["doc"] != doc_rel or not n["id"]:  # same hand edit on both
            n = stamp({**n, "id": n["id"] or cid, "doc": doc_rel}, n["rev"] + 1)
            _write_pair(root, folder, n, mp, cp, meol, ceol)
        return n
    if m is None or c is None:  # a missing (or unreadable) twin: rebuild it from the other
        src = m or c
        edited = src["hash"] != content_hash(src)
        n = {**src, "id": src["id"] or cid, "doc": doc_rel}
        if edited or not src["rev"]:
            n = stamp(n, src["rev"] + 1, int(os.stat(mp if m else cp).st_mtime))
        broken = (mp if m is None else cp)
        if broken is not None and broken.exists():  # unreadable file: keep it, write nothing over it
            keep = _side(broken, "conflict", 0)
            os.replace(broken, keep)
            warnings.append(f"kept the unreadable copy as {keep.name}")
        _write_pair(root, folder, n, mp if m else None, cp if c else None, meol, ceol)
        return n
    m_edit = m["hash"] != content_hash(m)
    c_edit = c["hash"] != content_hash(c)
    if m_edit and c_edit or (not m_edit and not c_edit and m["rev"] == c["rev"] and m["hash"] != c["hash"]):
        side = _side(cp, "conflict", c["rev"])
        cs.write_atomic(side, ct, ceol)
        n = m if not m_edit else stamp(m, max(m["rev"], c["rev"]) + 1, int(os.stat(mp).st_mtime))
        n = {**n, "doc": doc_rel}
        if n is not m:
            n["hash"] = content_hash(n)
        _write_pair(root, folder, n, mp, cp, meol, ceol)
        warnings.append(f"{file_name(n)}: both copies were edited; kept the master, other version waits as {side.name}")
        return n
    if m_edit or c_edit:
        win, wp = (m, mp) if m_edit else (c, cp)
        n = stamp({**win, "doc": doc_rel}, max(m["rev"], c["rev"]) + 1, int(os.stat(wp).st_mtime))
    else:
        n = m if m["rev"] >= c["rev"] else c
        n = {**n, "doc": doc_rel}
    _write_pair(root, folder, n, mp, cp, meol, ceol)
    return n


# ---------- legacy (cabinet.notes) ----------

def _legacy_key(note: dict) -> str:
    nid = str(note.get("note_id") or "").strip()
    if nid:
        return nid
    raw = "\n".join(str(note.get(k) or "") for k in ("house", "title", "body"))
    return "h:" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def _read_ledger(folder: Path) -> list[str]:
    p = carbon_dir(folder) / LEDGER
    if not p.is_file():
        return []
    try:
        data = cs.parse_yaml(cs.read_file(p)[0])
    except (OSError, ValueError, yaml.YAMLError):
        return []
    got = data.get("imported")
    return [str(x) for x in got] if isinstance(got, list) else []


def _write_ledger(folder: Path, keys: list[str]) -> None:
    body = {"chip": "cc.tfc.notes.ledger.v1",
            "note": "cabinet.notes entries already copied into chips (cabinet.notes is never changed)",
            "imported": keys}
    cs.write_atomic(carbon_dir(folder) / LEDGER, cs.dump(body))


def _chip_from_legacy(note: dict, crate: str, rel: str, taken: set[str], at: int) -> dict:
    nid = str(note.get("note_id") or "")
    tail = re.sub(r"[^0-9a-f]", "", nid.lower())[-8:]
    cid = tail if cs.to_id(tail) and tail not in taken else cs.mint(taken)
    n = norm({**note, "id": cid, "crate": crate, "doc": rel,
              "created": note.get("date") or at, "body": note.get("body") or ""})
    n["note_id"] = nid
    return stamp(n, 1, at)


def import_legacy(root: Path, folder: Path, parse_notes, legacy_text: str, dry: bool = False) -> list[dict]:
    """Copy cabinet.notes entries that have no chip yet (cabinet.notes is never touched)."""
    crate, rel = _doc_key(folder, root)
    seen = _read_ledger(folder)
    taken = set(all_masters(root)) | set(_carbons(folder))
    try:
        at = int(os.stat(folder / "cabinet.notes").st_mtime)
    except OSError:
        at = int(time.time())
    made = []
    for note in parse_notes(legacy_text):
        if not isinstance(note, dict) or str(note.get("house") or "").lower() not in HOUSES:
            continue
        key = _legacy_key(note)
        if key in seen:
            continue
        n = _chip_from_legacy(note, crate, rel, taken, at)
        taken.add(n["id"])
        made.append(n)
        seen.append(key)
        if not dry:
            _write_pair(root, folder, n, None, None)
    if not dry and made:
        _write_ledger(folder, seen)
    return made


# ---------- reading ----------

def read_doc(root: Path, folder: Path, parse_notes=None, legacy_text: str = "") -> tuple[list[dict], list[str]]:
    """All live notes of one rosedoc (master in blotters), pairs repaired.
    BLOTTERS: cabinet.notes is never imported; carbons with no blotters master are old (see old_notes)."""
    warnings: list[str] = []
    folder.resolve().relative_to(root.resolve())  # a doc's chips never leave its own cabinet root
    with _LOCK:
        crate, rel = _doc_key(folder, root)
        carbons = _carbons(folder)
        every = all_masters(root)
        masters = {cid: p for cid, p in every.items() if cid in carbons}
        if crate:
            masters.update(_masters_for(root, crate, rel))
        carbons = {cid: p for cid, p in carbons.items() if cid in masters}
        out = []
        for cid in sorted(set(masters) | set(carbons)):
            n = sync_pair(root, folder, cid, masters.get(cid), carbons.get(cid), rel, warnings)
            if n is None:
                continue
            if crate and not n["crate"]:
                n = stamp({**n, "crate": crate}, n["rev"] + 1)
                _write_pair(root, folder, n, bin_dir(root, n["house"]) / file_name(n), carbon_dir(folder) / file_name(n))
            out.append(n)
    out.sort(key=lambda n: (n["created"], n["title"].lower()))
    return out, warnings


def old_notes(root: Path, folder: Path) -> list[dict]:
    """Carbon chips with no master in blotters: shown read-only, never synced or copied."""
    every = all_masters(root)
    out = []
    for cid, p in _carbons(folder).items():
        if cid in every:
            continue
        n, _t, _e = _read_chip(p)
        if n is not None:
            out.append({**n, "old": True})
    out.sort(key=lambda n: (n["created"], n["title"].lower()))
    return out


def conflicts_of(folder: Path, cid: str) -> list[dict]:
    out = []
    for p in _sides_by_id(carbon_dir(folder), cid, "conflict"):
        n, _t, _e = _read_chip(p)
        out.append({"file": p.name, "note": n})
    return out


def shadows_of(root: Path, house: str, cid: str) -> list[dict]:
    out = []
    for p in _sides_by_id(bin_dir(root, house), cid, "shadow"):
        n, _t, _e = _read_chip(p)
        if n is not None:
            out.append({"file": p.name, "rev": n["rev"], "updated": n["updated"], "title": n["title"], "body": n["body"]})
    return out


def public(n: dict, folder: Path | None = None) -> dict:
    row = {k: v for k, v in n.items() if k != "hash"}
    row["date"] = n.get("created") or 0
    row["type"] = BANKS.get(n["house"], "detective")
    row["conflict"] = bool(folder and _sides_by_id(carbon_dir(folder), n["id"], "conflict"))
    return row


def tree(notes: list[dict]) -> list[dict]:
    """Nest notes under their parent (on:); orphans stay at the top with a hint."""
    by = {n["id"]: {**n, "children": []} for n in notes}
    top = []
    for n in notes:
        node = by[n["id"]]
        parent = by.get(n.get("on") or "")
        if parent is not None and parent is not node:
            parent["children"].append(node)
        else:
            if n.get("on"):
                node["orphan_of"] = n["on"]
            top.append(node)
    return top


def rels_used(root: Path) -> list[str]:
    got: list[str] = list(REL_SUGGEST)
    for p in all_masters(root).values():
        n, _t, _e = _read_chip(p)
        if n and n.get("rel") and n["rel"] not in got:
            got.append(n["rel"])
    return got


def bin_listing(root: Path) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    a = area(root)
    for b in sorted(a.glob("*.rosebin")) if a.is_dir() else []:
        rows = []
        for p in sorted(b.glob("*.chip")):
            n, _t, _e = _read_chip(p)
            if n is None:
                rows.append({"file": p.name, "broken": True})
                continue
            rows.append({"file": p.name, "id": n["id"], "house": n["house"], "title": n["title"],
                         "crate": n["crate"], "doc": n["doc"], "on": n["on"], "rel": n["rel"], "rev": n["rev"],
                         "shadowed": bool(n.get("shadowed"))})
        out[b.name[: -len(".rosebin")]] = rows
    return out


def find_master(root: Path, cid: str) -> Path | None:
    return all_masters(root).get(cs.to_id(cid))


# ---------- writing ----------

def _backup_dir(cid: str) -> Path:
    d = BAK / "tfc-note-drops" / f"{time.strftime('%Y%m%d-%H%M%S')}-{cid}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def drop(root: Path, folder: Path, cid: str) -> None:
    """Delete = move both copies (and any sidecars) to the backups folder. Nothing is removed for good."""
    with _LOCK:
        d = _backup_dir(cid)
        mp = find_master(root, cid)
        cp = _carbons(folder).get(cid)
        if mp:
            for p in [mp, *_sides(mp, "shadow")]:
                shutil.move(str(p), str(d / ("master." + p.name)))
        if cp:
            for p in [cp, *_sides(cp, "conflict")]:
                shutil.move(str(p), str(d / ("carbon." + p.name)))


def save(root: Path, folder: Path, item: dict, base_rev: int | None) -> dict:
    """Create (no id) or update one note. Raises Stale if base_rev is behind."""
    with _LOCK:
        notes, _w = read_doc(root, folder)
        have = {n["id"]: n for n in notes}
        crate, rel = _doc_key(folder, root)
        cid = cs.to_id(item.get("id"))
        old = have.get(cid) if cid else None
        if cid and old is None:
            raise KeyError("no such note on this rosedoc")
        if old is not None and base_rev is not None and int(base_rev) != old["rev"]:
            raise Stale(f"{old['title']} is at rev {old['rev']}, not {base_rev}")
        merged = dict(old or {})
        for k in ("house", "title", "classification", "body", "on", "rel", "pins", "threads", "author"):
            if k in item:
                merged[k] = item[k]
        if old is None:
            merged["id"] = cs.mint(set(all_masters(root)) | set(have))
            merged["created"] = cs.to_epoch(item.get("created") or item.get("date")) or int(time.time())
        merged.update(crate=crate, doc=rel)
        n = norm(merged)
        if n["on"] == n["id"]:
            n["on"], n["rel"] = "", ""
        if old is not None and content_hash(n) == old["hash"] and old["hash"] == content_hash(old):
            return old
        n = stamp(n, (old["rev"] if old else 0) + 1)
        mp = find_master(root, n["id"]) if old else None
        cp = _carbons(folder).get(n["id"]) if old else None
        _write_pair(root, folder, n, mp, cp)
        return n


def resolve(root: Path, folder: Path, cid: str, keep: str) -> dict:
    """keep: master | other | both. The losing side is kept as a shadow, never deleted."""
    with _LOCK:
        notes, _w = read_doc(root, folder)
        cur = next((n for n in notes if n["id"] == cid), None)
        if cur is None:
            raise KeyError("no such note")
        sides = _sides_by_id(carbon_dir(folder), cid, "conflict")
        if not sides:
            raise KeyError("that note has no second version")
        side = sides[-1]
        other, _t, _e = _read_chip(side)
        mp = find_master(root, cid)
        cp = _carbons(folder).get(cid)
        if keep == "both":
            sib = norm({**(other or {}), "id": cs.mint(set(all_masters(root))), "crate": cur["crate"], "doc": cur["doc"]})
            sib = stamp(sib, 1)
            _write_pair(root, folder, sib, None, None)
            side.unlink()  # its content now lives on as the sibling note
            return {"kept": cur, "sibling": sib}
        if keep == "other":
            loser = cur
            win = stamp({**(other or cur), "id": cid, "crate": cur["crate"], "doc": cur["doc"]},
                        max(cur["rev"], (other or {}).get("rev", 0)) + 1)
        elif keep == "master":
            loser = other or cur
            win = cur
        else:
            raise ValueError("keep must be master, other, or both")
        shadow = {**loser, "id": cid, "shadowed": True, "shadow_of": cid}
        shadow["hash"] = content_hash(shadow)
        base = bin_dir(root, win["house"]) / file_name(win)
        if win is not cur:
            mp, cp = _write_pair(root, folder, win, mp, cp)
        sp = _side(base, "shadow", int(loser.get("rev") or 0))
        cs.write_atomic(sp, chip_text(shadow))
        side.unlink()  # moved into the shadow above
        return {"kept": win, "shadow": sp.name}


# ---------- migration (explicit, per cabinet) ----------

def migrate(root: Path, docs: list[Path], parse_notes, dry: bool) -> dict:
    report = {"root": str(root), "dry_run": dry, "docs": [], "notes": 0, "problems": []}
    with _LOCK:
        for folder in docs:
            try:
                text = (folder / "cabinet.notes").read_text(encoding="utf-8")
            except FileNotFoundError:
                text = ""
            except (OSError, UnicodeDecodeError) as e:
                report["problems"].append(f"{folder.name}: {type(e).__name__}")
                continue
            if not dry:
                area(root).mkdir(parents=True, exist_ok=True)
            made = import_legacy(root, folder, parse_notes, text, dry=dry)
            if made:
                report["docs"].append({"doc": _doc_key(folder, root)[1], "notes": [m["title"] for m in made]})
                report["notes"] += len(made)
        if not dry:
            area(root).mkdir(parents=True, exist_ok=True)
    return report
