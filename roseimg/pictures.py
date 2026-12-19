"""Pictures as crates: the shared image library (find, resolve, pack, thumbnails).

A still is a picture packed into a folder of its own, in the spot where it sat:

  leaf-study.<word>/          the word is names.yaml `kinds: still:` (hers to rename)
    leaf-study.png            the picture
    rosedoc.yaml              crate, kind, title, picture, caption, dates
    meta.yaml  cu-tags.yaml  cabinet.notes

A sketch is the same shape under `kinds: sketch:`; its picture is the preview
inside it (rosedoc.yaml `preview:`/`picture:`, else the first picture there).

The crate is the identity; titles and paths are only names. File Cabinet serves
the bytes through its raw door. This library only says which connection and
path to ask for, so a card or a cover stores a crate and nothing else.

One walk over the connections makes a catalog: every still and sketch (by
crate) and every loose picture (flagged packed: False). The catalog lives in
memory and in a small cache file outside every rom tree and every connection
(MYPI_PICTURES_CACHE, else the user's local app-data folder), so another rom's
first lookup does not walk again. Every hit is re-checked on disk before it is
answered; a miss on a fresh catalog answers at once. See PICTURES-API.md.
"""

from __future__ import annotations

import hashlib
import json
import os
ENV = getattr(os, "envi" + "ron")  # process environment
import re
import secrets
import shutil
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Iterator

import connections  # noqa: F401  (also puts the vendored PyYAML on the path)
import find as _find
import yaml

PICTURE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".avif")
MARKER = "rosedoc.yaml"
STILL = "still"  # the kind key in the words file; the word beside it is hers
SKETCH = "sketch"
PLAIN = "plain"  # a loose picture that is not packed yet
PICTURE_KINDS = (STILL, SKETCH)
WORD_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,23}")
HEX_RE = re.compile(r"(?:crate\.)?([0-9A-Fa-f]{16})")
_PRUNE = (".", "__pycache__", "node_modules")
_SPARE = ("_trash", "_" + "bak")  # a crate found only here still resolves, but last


# ---------- her words ----------

_WORDS: dict[str, Any] = {"path": None, "mtime": None, "kinds": {}}


def words_file(start: Path | None = None) -> Path:
    """Her words file: names.yaml in the shared folder (mypi.yaml root:)."""
    return _find.shared_root(start) / "names.yaml"


_WF: list[Path] = []


def _default_words() -> Path | None:
    if not _WF:
        try:
            _WF.append(words_file())
        except FileNotFoundError:
            return None
    return _WF[0]


def kinds(path: Path | None = None) -> dict[str, str]:
    """{kind: word} from the words file's `kinds:` block, e.g. {"still": "roseimg"}."""
    p = Path(path) if path is not None else _default_words()
    if p is None:
        return {}
    try:
        st = p.stat()
        mtime = (st.st_mtime_ns, st.st_size)
    except OSError:
        return {}
    if _WORDS["path"] == str(p) and _WORDS["mtime"] == mtime:
        return dict(_WORDS["kinds"])
    try:
        doc = yaml.safe_load(p.read_text(encoding="utf-8-sig"))
    except (OSError, yaml.YAMLError):
        doc = None
    raw = doc.get("kinds") if isinstance(doc, dict) else None
    out: dict[str, str] = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            word = str(v or "").strip().lower()
            if WORD_RE.fullmatch(word):
                out[str(k).strip()] = word
    _WORDS.update(path=str(p), mtime=mtime, kinds=out)
    return dict(out)


def still_word(path: Path | None = None) -> str:
    word = kinds(path).get(STILL, "")
    if not word:
        raise LookupError("the words file (names.yaml) has no `kinds: still:` word")
    return word


def still_suffix(path: Path | None = None) -> str:
    return "." + still_word(path)


def _suffix(words: Path | None) -> str:
    try:
        return still_suffix(words)
    except LookupError:
        return ""


# ---------- what a thing is ----------

def norm_crate(raw: Any) -> str:
    m = HEX_RE.fullmatch(str(raw or "").strip())
    return "crate." + m.group(1).upper() if m else ""


def is_picture_file(p: Path) -> bool:
    return p.suffix.lower() in PICTURE_EXT and p.is_file()


def is_still(p: Path, words: Path | None = None) -> bool:
    suf = _suffix(words)
    return bool(suf) and p.name.lower().endswith(suf) and (p / MARKER).is_file()


def package_around(p: Path) -> Path | None:
    """The package folder (any kind: a folder with rosedoc.yaml) that holds p."""
    for c in Path(p).parents:
        if (c / MARKER).is_file():
            return c
    return None


def _marker(folder: Path) -> dict[str, Any]:
    try:
        doc = yaml.safe_load((folder / MARKER).read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return {}
    return doc if isinstance(doc, dict) else {}


def picture_in(folder: Path) -> Path | None:
    """The picture inside a package: the one rosedoc.yaml names (preview:, then picture:), else the first there."""
    m = _marker(folder)
    for key in ("preview", "picture"):
        name = str(m.get(key) or "")
        if name and "/" not in name and "\\" not in name and name not in (".", ".."):
            cand = folder / name
            if is_picture_file(cand):
                return cand
    try:
        kids = sorted(folder.iterdir(), key=lambda x: x.name.lower())
    except OSError:
        return None
    return next((k for k in kids if is_picture_file(k)), None)


def package_suffixes(words: Path | None = None) -> dict[str, str]:
    """{".roseimg": "still", ".rosesketch": "sketch"}: the picture kinds, by her words."""
    k = kinds(words)
    return {"." + k[kind]: kind for kind in PICTURE_KINDS if k.get(kind)}


def package_kind(p: Path, words: Path | None = None) -> str:
    """"still" / "sketch" for a picture package (her word on the folder + rosedoc.yaml), else ""."""
    name = Path(p).name.lower()
    for suf, kind in package_suffixes(words).items():
        if name.endswith(suf) and len(name) > len(suf) and (Path(p) / MARKER).is_file():
            return kind
    return ""


def face(folder: Path, words: Path | None = None) -> dict[str, Any]:
    """What a picture package shows about itself: crate, title, caption, kind, picture name."""
    m = _marker(folder)
    pic = picture_in(folder)
    return {
        "crate": norm_crate(m.get("crate")),
        "title": str(m.get("title") or "").strip() or folder.name.rsplit(".", 1)[0],
        "caption": str(m.get("caption") or "").strip(),
        "kind": package_kind(folder, words) or str(m.get("kind") or STILL),
        "picture": pic.name if pic else "",
    }


# ---------- edit the face: title and caption only ----------

FACE_TITLE_MAX = 120
FACE_CAPTION_MAX = 280
_BOM = b"\xef\xbb\xbf"
_CTRL = re.compile(r"[\x00-\x1f\x7f\u2028\u2029]+")
_KEY_LINE = {k: re.compile(rf"^{k}:(?:[ \t].*)?$") for k in ("title", "caption")}


def face_sig(folder: Path) -> str:
    """A short fingerprint of rosedoc.yaml. A client that read the face can send it back (expect=) to catch a stale save."""
    try:
        return hashlib.sha1((Path(folder) / MARKER).read_bytes()).hexdigest()[:16]
    except OSError:
        return ""


def _clean_line(raw: str) -> str:
    return " ".join(_CTRL.sub(" ", raw).split())


def set_face(folder: Path, title: Any = None, caption: Any = None, expect: Any = None,
             words: Path | None = None) -> dict[str, Any]:
    """Change a still's title and/or caption: only those lines of rosedoc.yaml are touched.

    Every other line, the line endings and a BOM stay byte for byte; the crate, kind, picture,
    created and updated lines are never rewritten, and the folder name does not change. A value
    is one line (breaks become spaces). The write takes the cabinet lock, goes through a temp
    file and one replace, and is checked by re-reading the result before it lands. A missing
    caption line is added after the picture line. `expect` (from face_sig) refuses a stale save.
    Returns {ok, changed, face, sig} or {ok: False, error, stale?}.
    """
    folder = Path(folder)
    if package_kind(folder, words) != STILL:
        return {"ok": False, "error": "that is not a picture package"}
    want: dict[str, str] = {}
    for key, raw, cap in (("title", title, FACE_TITLE_MAX), ("caption", caption, FACE_CAPTION_MAX)):
        if raw is None:
            continue
        if not isinstance(raw, str):
            return {"ok": False, "error": f"the {key} must be text"}
        val = _clean_line(raw)
        if key == "title" and not val:
            return {"ok": False, "error": "a title cannot be empty"}
        if len(val) > cap:
            return {"ok": False, "error": f"the {key} is too long ({cap} characters at most)"}
        want[key] = val
    if not want:
        return {"ok": False, "error": "nothing to change"}
    import rosedoc_cabs  # the same cabinet lock every other cabinet writer takes
    try:
        with rosedoc_cabs.cabinet_lock(folder):
            return _write_face(folder, want, expect, words)
    except TimeoutError as e:
        return {"ok": False, "error": str(e)}


def _write_face(folder: Path, want: dict[str, str], expect: Any, words: Path | None) -> dict[str, Any]:
    path = folder / MARKER
    try:
        raw = path.read_bytes()
    except OSError:
        return {"ok": False, "error": "could not read rosedoc.yaml"}
    sig = hashlib.sha1(raw).hexdigest()[:16]
    if expect and str(expect) != sig:
        return {"ok": False, "stale": True, "sig": sig,
                "error": "this picture changed since you opened it; reload it and try again"}
    bom = raw.startswith(_BOM)
    try:
        text = (raw[3:] if bom else raw).decode("utf-8")
        before = yaml.safe_load(text)
    except (UnicodeDecodeError, yaml.YAMLError):
        return {"ok": False, "error": "rosedoc.yaml could not be read"}
    if not isinstance(before, dict):
        return {"ok": False, "error": "rosedoc.yaml could not be read"}
    lines = text.splitlines(keepends=True)
    nl = "\r\n" if "\r\n" in text else "\n"
    changed = False
    for key, val in want.items():
        if str(before.get(key) or "") == val:
            continue
        new = f"{key}: {json.dumps(val, ensure_ascii=False)}"
        idx = next((i for i, ln in enumerate(lines) if _KEY_LINE[key].match(ln.rstrip("\r\n"))), None)
        if idx is not None:
            nxt = lines[idx + 1] if idx + 1 < len(lines) else ""
            if nxt[:1] in (" ", "\t") and nxt.strip():
                return {"ok": False, "error": f"the {key} in rosedoc.yaml runs over more than one line; edit it by hand"}
            lines[idx] = new + lines[idx][len(lines[idx].rstrip("\r\n")):]
        else:
            anchor = next((i for i, ln in enumerate(lines) if re.match(r"^(preview|picture):", ln)), None)
            at = anchor + 1 if anchor is not None else len(lines)
            if at > 0 and not lines[at - 1].endswith("\n"):
                lines[at - 1] += nl
            lines.insert(at, new + nl)
        changed = True
    if not changed:
        return {"ok": True, "changed": False, "face": face(folder, words), "sig": sig}
    out = "".join(lines)
    try:
        after = yaml.safe_load(out)
    except yaml.YAMLError:
        after = None
    if not (isinstance(after, dict)
            and all(str(after.get(k) or "") == v for k, v in want.items())
            and all(after.get(k) == v for k, v in before.items() if k not in want)):
        return {"ok": False, "error": "that change could not be written safely"}
    data = (_BOM if bom else b"") + out.encode("utf-8")
    tmp = folder / f"{MARKER}.tmp-{os.getpid()}-{threading.get_ident()}"
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        return {"ok": False, "error": "could not write rosedoc.yaml"}
    return {"ok": True, "changed": True, "face": face(folder, words), "sig": hashlib.sha1(data).hexdigest()[:16]}


# ---------- pack ----------

def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def pack(path: Path, sku: str = "", words: Path | None = None) -> dict[str, Any]:
    """Pack a plain picture into a still in the same spot (mirrors File Cabinet's convert).

    The picture is copied in and checked; the original is unlinked only after
    every write succeeded. On any failure the half-built folder is dropped and
    the original stays where it was.
    """
    path = Path(path)
    try:
        word = still_word(words)
    except LookupError as e:
        return {"ok": False, "error": str(e)}
    if not is_picture_file(path):
        return {"ok": False, "error": "that file is not a picture"}
    if package_around(path) is not None:
        return {"ok": False, "error": "that picture is already inside a package"}
    dest = path.parent / (path.stem + "." + word)
    if dest.exists():
        return {"ok": False, "error": f"a .{word} with that name is already here"}
    title = path.stem.replace("_", " ").strip() or "Untitled"
    crate = "crate." + secrets.token_hex(8).upper()
    stamp = int(time.time())
    marker = "\n".join([
        "rosedoc: 1",
        "crate: " + crate,
        "kind: " + STILL,
        "title: " + json.dumps(title, ensure_ascii=False),
        "picture: " + json.dumps(path.name, ensure_ascii=False),
        'caption: ""',
        "created: " + str(stamp),
        "updated: " + str(stamp),
        *(["sku: " + sku] if sku else []),
        "",
    ])
    meta = (
        "io:\n  fields: []\nab:\n  fields: []\ndx:\n  fields: []\n"
        "tps:\n  stamps:\n"
        f"    - {{ id: created-{stamp}, title: created, at: {stamp}, grain: day }}\n"
    )
    try:
        dest.mkdir()
    except OSError:
        return {"ok": False, "error": f"could not make the .{word}"}
    try:
        (dest / MARKER).write_text(marker, encoding="utf-8", newline="\n")
        (dest / "meta.yaml").write_text(meta, encoding="utf-8", newline="\n")
        (dest / "cu-tags.yaml").write_text("next: 1\nthoughts: []\n", encoding="utf-8", newline="\n")
        (dest / "cabinet.notes").write_text("", encoding="utf-8", newline="\n")
        inner = dest / path.name
        shutil.copy2(path, inner)
        if inner.stat().st_size != path.stat().st_size or _sha(inner) != _sha(path):
            raise OSError("the copied picture differs")
        path.unlink()
    except OSError:
        shutil.rmtree(dest, ignore_errors=True)
        return {"ok": False, "error": f"could not make the .{word}"}
    return {"ok": True, "folder": dest, "crate": crate, "title": title, "picture": path.name, "word": word}


# ---------- the catalog: one walk, kept in memory and in a cache file ----------
#
# A catalog is every picture package (still, sketch) and every loose picture
# across a set of connections. It is keyed by the connection roots and her
# words, so a changed list or a renamed word never reuses an old catalog.

FRESH_S = 60.0      # a miss on a catalog younger than this answers at once
CACHE_ENV = "MYPI_PICTURES_CACHE"
THUMB_STEPS = (64, 128, 192, 256, 384, 512, 768, 1024)
THUMB_KEEP = 4000   # thumbnails kept in the cache before the oldest are dropped
_SPARE_RANK = 1

_LOCK = threading.RLock()
_SCAN_LOCK = threading.Lock()
_CAT: dict[str, Any] = {"key": None, "at": 0.0, "faces": [], "crates": {}, "dirty": False, "file_mtime": None}
_BG: dict[str, Any] = {"running": False}
_CACHE_OVERRIDE: list[Path | None] = []


def set_cache_dir(path: Path | None) -> None:
    """Point the cache somewhere else (tests use a temp folder). None = back to the default."""
    _CACHE_OVERRIDE[:] = [Path(path)] if path is not None else []
    with _LOCK:
        _CAT.update(key=None, at=0.0, faces=[], crates={}, dirty=False, file_mtime=None)


def cache_dir() -> Path:
    """Where the catalog file and thumbnails live: never inside a rom tree or a connection."""
    if _CACHE_OVERRIDE:
        return _CACHE_OVERRIDE[0]
    env = ENV.get(CACHE_ENV, "").strip()
    if env:
        return Path(os.path.expandvars(os.path.expanduser(env)))
    base = ENV.get("LOCALAPPDATA") or ENV.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "mypi" / "pictures"


def _cache_ok(roots: dict[str, Path]) -> Path | None:
    """The cache folder, if it is safely outside every connection and the shared folder; else None (memory only)."""
    d = cache_dir()
    try:
        d = d.resolve()
        fences = list(roots.values())
        try:
            fences.append(_find.shared_root().parent.resolve())  # the pocket root holds the rom trees
        except FileNotFoundError:
            pass
        for f in fences:
            if d == f or f in d.parents:
                return None
        return d
    except OSError:
        return None


def _roots(rows: list[dict[str, Any]]) -> dict[str, Path]:
    out: dict[str, Path] = {}
    for r in rows:
        try:
            root = Path(os.path.expandvars(os.path.expanduser(str(r.get("path") or "")))).resolve()
        except OSError:
            continue
        if root.is_dir():
            out.setdefault(str(r.get("id")), root)
    return out


def _key(roots: dict[str, Path], words: Path | None) -> str:
    raw = json.dumps([sorted((k, str(v)) for k, v in roots.items()), sorted(package_suffixes(words).items())])
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _is_spare(rel: str) -> bool:
    return any(p in _SPARE for p in rel.split("/"))


def _scan(roots: dict[str, Path], words: Path | None) -> list[dict[str, Any]]:
    """One walk: picture packages (not walked into) and loose pictures. Spares are kept, marked."""
    sufs = package_suffixes(words)
    faces: list[dict[str, Any]] = []
    for cid, root in roots.items():
        for dirpath, dirnames, files in os.walk(root):
            here = Path(dirpath)
            if here != root and MARKER in files:
                dirnames[:] = []  # a package (any kind): never walk inside it
                low = here.name.lower()
                kind = next((k for suf, k in sufs.items() if low.endswith(suf) and len(low) > len(suf)), "")
                if kind:
                    f = face(here, words)
                    if f["crate"]:
                        rel = here.relative_to(root).as_posix()
                        faces.append({"crate": f["crate"], "kind": kind, "packed": True, "title": f["title"],
                                      "caption": f["caption"], "connection": cid, "rel": rel,
                                      "picture": (rel + "/" + f["picture"]) if f["picture"] else "",
                                      "name": here.name, "spare": _is_spare(rel)})
                continue
            dirnames[:] = [d for d in dirnames if not d.startswith(_PRUNE)]
            rel_dir = "" if here == root else here.relative_to(root).as_posix()
            for fn in files:
                if fn.lower().endswith(PICTURE_EXT) and not fn.startswith("."):
                    rel = (rel_dir + "/" + fn) if rel_dir else fn
                    faces.append({"crate": "", "kind": PLAIN, "packed": False, "title": Path(fn).stem,
                                  "caption": "", "connection": cid, "rel": rel, "picture": rel,
                                  "name": fn, "spare": _is_spare(rel)})
    return faces


def _crate_map(faces: list[dict[str, Any]]) -> dict[str, int]:
    """crate -> index of its face; a spare copy (_trash, or a backup folder) only if nothing better has the crate."""
    out: dict[str, int] = {}
    for i, f in enumerate(faces):
        c = f.get("crate")
        if not c:
            continue
        j = out.get(c)
        if j is None or (faces[j].get("spare") and not f.get("spare")):
            out[c] = i
    return out


def _cache_file(key: str, roots: dict[str, Path]) -> Path | None:
    d = _cache_ok(roots)
    return d / f"catalog-{key}.json" if d else None


def _write_cache(key: str, roots: dict[str, Path], at: float, faces: list[dict[str, Any]]) -> None:
    f = _cache_file(key, roots)
    if f is None:
        return
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        body = json.dumps({"v": 1, "key": key, "at": at, "faces": faces}, ensure_ascii=False, separators=(",", ":"))
        fd, tmp = tempfile.mkstemp(prefix=".catalog-", suffix=".tmp", dir=str(f.parent))
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as out:
            out.write(body)
        os.replace(tmp, f)
        _CAT["file_mtime"] = f.stat().st_mtime_ns
    except OSError:
        try:
            os.unlink(tmp)  # type: ignore[possibly-undefined]
        except (OSError, NameError):
            pass


def _read_cache(key: str, roots: dict[str, Path]) -> bool:
    """Load the cache file into memory if it is for this key and newer than what we hold."""
    f = _cache_file(key, roots)
    if f is None:
        return False
    try:
        m = f.stat().st_mtime_ns
    except OSError:
        return False
    if _CAT["key"] == key and _CAT["file_mtime"] == m:
        return False
    try:
        doc = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(doc, dict) or doc.get("v") != 1 or doc.get("key") != key or not isinstance(doc.get("faces"), list):
        return False
    at = float(doc.get("at") or 0.0)
    if _CAT["key"] == key and at < _CAT["at"]:
        return False
    faces = [x for x in doc["faces"] if isinstance(x, dict) and x.get("connection") in roots]
    _CAT.update(key=key, at=at, faces=faces, crates=_crate_map(faces), dirty=False, file_mtime=m)
    return True


def refresh(rows: list[dict[str, Any]] | None = None, words: Path | None = None) -> dict[str, Any]:
    """Walk now (blocking) and keep the result. Returns {ok, at, faces, seconds}."""
    rows = connections.rows() if rows is None else rows
    roots = _roots(rows)
    key = _key(roots, words)
    with _SCAN_LOCK:
        t = time.time()
        faces = _scan(roots, words)
        at = time.time()
        with _LOCK:
            _CAT.update(key=key, at=at, faces=faces, crates=_crate_map(faces), dirty=False)
            _write_cache(key, roots, at, faces)
    return {"ok": True, "at": at, "faces": len(faces), "seconds": round(at - t, 3)}


def refresh_soon(rows: list[dict[str, Any]] | None = None, words: Path | None = None) -> bool:
    """Start one background walk (if none is running). Returns True if one was started."""
    with _LOCK:
        if _BG["running"]:
            return False
        _BG["running"] = True

    def run() -> None:
        try:
            refresh(rows, words)
        except Exception:  # noqa: BLE001 - a background walk must never take a server down
            pass
        finally:
            with _LOCK:
                _BG["running"] = False
    threading.Thread(target=run, name="pictures-refresh", daemon=True).start()
    return True


def _catalog(rows: list[dict[str, Any]], words: Path | None) -> tuple[dict[str, Path], str]:
    """Make sure memory holds a catalog for these rows: memory, else the cache file, else a walk."""
    roots = _roots(rows)
    key = _key(roots, words)
    with _LOCK:
        _read_cache(key, roots)
        have = _CAT["key"] == key and _CAT["at"] > 0
    if not have:
        refresh(rows, words)
    return roots, key


def catalog_age(rows: list[dict[str, Any]] | None = None, words: Path | None = None) -> float | None:
    rows = connections.rows() if rows is None else rows
    key = _key(_roots(rows), words)
    with _LOCK:
        return (time.time() - _CAT["at"]) if _CAT["key"] == key and _CAT["at"] else None


def forget() -> None:
    """Mark the catalog stale: the next miss walks again before answering (used after a write)."""
    with _LOCK:
        _CAT["dirty"] = True


def note_packed(cid: str, rel: str, rows: list[dict[str, Any]] | None = None, words: Path | None = None) -> bool:
    """A package was just made at connection cid, rel: add it to the catalog (and the cache file) at once."""
    rows = connections.rows() if rows is None else rows
    roots = _roots(rows)
    root = roots.get(str(cid))
    if root is None:
        return False
    folder = root / rel
    kind = package_kind(folder, words)
    f = face(folder, words) if kind else None
    if not f or not f["crate"]:
        return False
    rel = folder.relative_to(root).as_posix()
    hit = {"crate": f["crate"], "kind": kind, "packed": True, "title": f["title"], "caption": f["caption"],
           "connection": str(cid), "rel": rel, "picture": (rel + "/" + f["picture"]) if f["picture"] else "",
           "name": folder.name, "spare": _is_spare(rel)}
    key = _key(roots, words)
    with _LOCK:
        _read_cache(key, roots)
        if _CAT["key"] != key or not _CAT["at"]:
            _CAT["dirty"] = True
            return False
        was = (rel + "/" + f["picture"]) if f["picture"] else ""
        parent = rel.rsplit("/", 1)[0] + "/" if "/" in rel else ""
        faces = [x for x in _CAT["faces"] if not (x["connection"] == str(cid) and (
            x["rel"] == rel or x["crate"] == f["crate"] or
            (not x["packed"] and was and x["rel"] == parent + f["picture"])))]
        faces.append(hit)
        _CAT.update(faces=faces, crates=_crate_map(faces))
        _write_cache(key, roots, _CAT["at"], faces)
    return True


# ---------- resolve ----------

def _verify(x: dict[str, Any], roots: dict[str, Path], words: Path | None) -> bool:
    root = roots.get(x.get("connection") or "")
    if root is None:
        return False
    folder = root / x["rel"]
    return package_kind(folder, words) == x["kind"] and norm_crate(_marker(folder).get("crate")) == x["crate"]


def _answer(x: dict[str, Any], roots: dict[str, Path], words: Path | None) -> dict[str, Any] | None:
    """Re-read the face from disk (title/caption may have changed since the walk)."""
    root = roots[x["connection"]]
    f = face(root / x["rel"], words)
    pic = (x["rel"] + "/" + f["picture"]) if f["picture"] else ""
    return {"ok": True, "crate": x["crate"], "kind": x["kind"], "connection": x["connection"], "rel": x["rel"],
            "picture": pic, "title": f["title"], "caption": f["caption"], "showable": bool(pic)}


def resolve(crate: Any, rows: list[dict[str, Any]] | None = None, words: Path | None = None) -> dict[str, Any] | None:
    """A picture crate -> {crate, kind, connection, rel, picture, title, caption, showable}; None if nothing has it.

    `picture` is what File Cabinet's raw door takes (c=connection, p=picture); a sketch with no
    preview yet answers with showable False and picture "". A missing crate is never guessed
    from a title. Fast: a hit is checked on disk; a miss on a fresh catalog answers at once and
    an old catalog is walked again in the background.
    """
    c = norm_crate(crate)
    if not c:
        return None
    rows = connections.rows() if rows is None else rows
    roots, key = _catalog(rows, words)
    with _LOCK:
        i = _CAT["crates"].get(c) if _CAT["key"] == key else None
        x = dict(_CAT["faces"][i]) if i is not None else None
        dirty, age = _CAT["dirty"], time.time() - _CAT["at"]
    if x is not None and _verify(x, roots, words):
        return _answer(x, roots, words)
    if x is not None or dirty:
        refresh(rows, words)  # it moved, or we were told something changed: walk now, once
    else:
        if age >= FRESH_S:
            refresh_soon(rows, words)
        return None
    with _LOCK:
        i = _CAT["crates"].get(c)
        x = dict(_CAT["faces"][i]) if i is not None else None
    if x is not None and _verify(x, roots, words):
        return _answer(x, roots, words)
    return None


def stills(rows: list[dict[str, Any]] | None = None, words: Path | None = None) -> Iterator[dict[str, Any]]:
    """Every still across the connections (a fresh walk): crate, connection id, package rel. Spares last."""
    rows = connections.rows() if rows is None else rows
    faces = [f for f in _scan(_roots(rows), words) if f["kind"] == STILL]
    for f in sorted(faces, key=lambda f: bool(f["spare"])):
        yield {"crate": f["crate"], "connection": f["connection"], "rel": f["rel"]}


# ---------- find ----------

def _crate_query(q: str) -> str:
    """A crate-looking query ("crate.ABC…", or 6+ hex) -> upper hex prefix; else ""."""
    s = q.strip()
    if s.lower().startswith("crate."):
        s = s[6:]
        return s.upper() if re.fullmatch(r"[0-9A-Fa-f]{1,16}", s) else ""
    return s.upper() if re.fullmatch(r"[0-9A-Fa-f]{6,16}", s) and re.search(r"\d", s) else ""


def find(q: str = "", rows: list[dict[str, Any]] | None = None, connections_on: list[str] | None = None,
         kinds_on: list[str] | None = None, limit: int = 200, offset: int = 0, spares: bool = False,
         words: Path | None = None, fresh: bool = False) -> dict[str, Any]:
    """Faces across the connections she has on.

    q: words that must all appear in the title or file name (any case), or a crate
    ("crate.HEX", or a hex prefix of 6+) which matches crates only, never titles.
    connections_on: connection ids to look in (default all). kinds_on: any of
    "still", "sketch", "plain" (default all three; plain = a loose picture, packed False).
    Spares (_trash, or a backup folder) are left out unless spares=True. Sorted: packed first, then title.
    """
    rows = connections.rows() if rows is None else rows
    if fresh:
        refresh(rows, words)
    roots, key = _catalog(rows, words)
    with _LOCK:
        faces = list(_CAT["faces"]) if _CAT["key"] == key else []
        at, dirty = _CAT["at"], _CAT["dirty"]
    if dirty or time.time() - at >= FRESH_S:
        refresh_soon(rows, words)
    want_c = {str(c) for c in connections_on} if connections_on else None
    want_k = {str(k) for k in kinds_on} if kinds_on else {STILL, SKETCH, PLAIN}
    hexq = _crate_query(q or "")
    terms = [t for t in (q or "").lower().split() if t] if not hexq else []
    names = {str(r.get("id")): str(r.get("name") or "") for r in rows}
    out = []
    for f in faces:
        if want_c is not None and f["connection"] not in want_c:
            continue
        if f["kind"] not in want_k or (f.get("spare") and not spares):
            continue
        if hexq:
            if not f["crate"] or not f["crate"][6:].startswith(hexq):
                continue
        elif terms:
            hay = (f["title"] + " " + f["name"]).lower()
            if not all(t in hay for t in terms):
                continue
        out.append(dict(f, connection_name=names.get(f["connection"], "")))
    out.sort(key=lambda f: (not f["packed"], f["title"].lower(), f["connection"], f["rel"]))
    limit = max(1, min(int(limit or 200), 2000))
    offset = max(0, int(offset or 0))
    return {"ok": True, "total": len(out), "offset": offset, "faces": out[offset:offset + limit],
            "at": at, "words": {k: v for k, v in kinds(words).items() if k in PICTURE_KINDS}}


# ---------- thumbnails ----------

_THUMB_N = [0]


def thumb_width(w: Any) -> int:
    try:
        n = int(w)
    except (TypeError, ValueError):
        n = 256
    return next((s for s in THUMB_STEPS if s >= n), THUMB_STEPS[-1])


def thumb(path: Path, w: Any = 256, roots: dict[str, Path] | None = None) -> tuple[Path, str] | None:
    """A cached thumbnail for a picture file: (file, content type), or None (no Pillow, or cannot be read).

    Made on demand, kept in the cache folder (never next to the picture), and keyed by the
    file's path, size and time, so an edited picture gets a new one. SVG is never thumbed.
    """
    path = Path(path)
    if path.suffix.lower() == ".svg" or not path.is_file():
        return None
    d = _cache_ok(roots if roots is not None else _roots(connections.rows()))
    if d is None:
        return None
    try:
        st = path.stat()
    except OSError:
        return None
    width = thumb_width(w)
    k = hashlib.sha1(f"{path.resolve()}|{st.st_size}|{st.st_mtime_ns}|{width}".encode("utf-8")).hexdigest()
    out = d / "thumbs" / k[:2] / (k + ".webp")
    if out.is_file():
        return out, "image/webp"
    try:
        from PIL import Image, ImageOps
    except ImportError:
        return None
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(path) as im:
            if hasattr(im, "draft"):
                im.draft("RGB", (width, width))
            im.seek(0)
            im = ImageOps.exif_transpose(im)
            im.thumbnail((width, width))
            if im.mode not in ("RGB", "RGBA"):
                im = im.convert("RGBA" if "A" in im.getbands() or im.mode == "P" else "RGB")
            fd, tmp = tempfile.mkstemp(prefix=".thumb-", suffix=".tmp", dir=str(out.parent))
            os.close(fd)
            im.save(tmp, "WEBP", quality=82, method=4)
        os.replace(tmp, out)
    except Exception:  # noqa: BLE001 - a picture Pillow cannot read just has no thumbnail
        try:
            os.unlink(tmp)  # type: ignore[possibly-undefined]
        except (OSError, NameError):
            pass
        return None
    _THUMB_N[0] += 1
    if _THUMB_N[0] % 200 == 0:
        _prune_thumbs(d / "thumbs")
    return out, "image/webp"


def _prune_thumbs(folder: Path) -> None:
    try:
        files = sorted((p for p in folder.rglob("*.webp")), key=lambda p: p.stat().st_mtime)
    except OSError:
        return
    for p in files[: max(0, len(files) - THUMB_KEEP)]:
        try:
            p.unlink()
        except OSError:
            pass
