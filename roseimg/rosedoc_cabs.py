"""Cabinet data on a rosedoc.

A rosedoc folder holds meta.yaml (io, ab, dx, tps), cu-tags.yaml, and
cabinet.notes. This module reads and writes those three. It does not touch
file.md or rosedoc.yaml, except extract_hash_tags() which is a pure parser
for #hashtags in page text.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator

import notechips

SUFFIX = ".rosedoc"
MARKER = "rosedoc.yaml"
META = "meta.yaml"
CU = "cu-tags.yaml"
NOTES = "cabinet.notes"
HOUSES = ("io", "cu", "ab", "dx", "tps")
FIELD_HOUSES = ("io", "cu", "ab", "dx")  # CHARLIE_FIELDS 20261022: CU keeps metadata too
FIELD_TYPES = ("input", "textbox", "bool", "time")
GRAINS = ("clock", "hour", "day", "month", "year")
NOTE_SEP = "====="
NOTE_ESC = "\\====="
_PLAIN_OK = re.compile(r"^[A-Za-z0-9_.@/+-][A-Za-z0-9 _.@/+()-]*$")
_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()
_LOCK_DEPTH: dict[str, int] = {}

# Body #hashtags: TAG_RE / tag_slug.
TAG_RE = re.compile(r"(?<![&/\w])#([A-Za-z0-9][\w/-]*)")
_HEX_TAG_RE = re.compile(r"^#[0-9A-Fa-f]{3,8}$")
_FENCE_OPEN_RE = re.compile(r"^\s*(```|~~~)")
_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+(.*)$")
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")

PLACES = (
    {"id": "io", "name": "IO", "place": "Librarian"},
    {"id": "cu", "name": "CU", "place": "Gamemaker"},
    {"id": "ab", "name": "AB", "place": "Detective"},
    {"id": "dx", "name": "DX", "place": "Developer"},
    {"id": "tps", "name": "TPS", "place": "Stamps"},
)


def _scalar(v: Any) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int) and not isinstance(v, bool):
        return str(v)
    if isinstance(v, float):
        return str(v)
    s = str(v)
    if (
        s == ""
        or not _PLAIN_OK.match(s)
        or s.lower() in ("null", "true", "false", "~")
        or s.strip() != s
        or re.fullmatch(r"-?\d+(\.\d+)?", s)
    ):
        return json.dumps(s, ensure_ascii=False)
    return s


def _flow(lst: list) -> str:
    return "[" + ", ".join(_scalar(x) for x in lst) + "]"


def dump_yaml(obj: Any, indent: int = 0) -> str:
    pad = " " * indent
    out: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, dict):
                if not v:
                    out.append(f"{pad}{k}: {{}}")
                else:
                    out.append(f"{pad}{k}:")
                    out.append(dump_yaml(v, indent + 2))
            elif isinstance(v, list):
                if all(not isinstance(x, (dict, list)) for x in v):
                    out.append(f"{pad}{k}: {_flow(v)}")
                else:
                    out.append(f"{pad}{k}:")
                    out.append(dump_yaml(v, indent + 2))
            elif isinstance(v, str) and "\n" in v:
                out.append(f"{pad}{k}: |")
                for line in v.rstrip("\n").split("\n"):
                    out.append(f"{pad}  {line}" if line else "")
            else:
                out.append(f"{pad}{k}: {_scalar(v)}")
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, dict) and item:
                body = dump_yaml(item, indent + 2).split("\n")
                body[0] = pad + "- " + body[0][indent + 2:]
                out.extend(body)
            else:
                out.append(f"{pad}- {_scalar(item)}")
    return "\n".join(x for x in out if x is not None)


def _split_commas(inner: str) -> list[str]:
    parts: list[str] = []
    cur, q = "", None
    for ch in inner:
        if q:
            cur += ch
            if ch == q:
                q = None
        elif ch in "\"'":
            q = ch
            cur += ch
        elif ch == ",":
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    parts.append(cur)
    return parts


def _flow_map(s: str) -> dict:
    inner = s[1:-1].strip()
    out: dict = {}
    if not inner:
        return out
    for part in _split_commas(inner):
        if ":" not in part:
            continue
        k, v = part.split(":", 1)
        out[k.strip()] = _parse_scalar(v.strip())
    return out


def _parse_scalar(s: str) -> Any:
    s = s.strip()
    if s == "" or s in ("null", "~"):
        return None if s else ""
    if s == "true":
        return True
    if s == "false":
        return False
    if s == "{}":
        return {}
    if s.startswith("{") and s.endswith("}"):
        return _flow_map(s)
    if s.startswith('"'):
        return json.loads(s)
    if s.startswith("'") and s.endswith("'"):
        return s[1:-1].replace("''", "'")
    if s.startswith("[") and s.endswith("]"):
        inner = s[1:-1].strip()
        if not inner:
            return []
        return [_parse_scalar(p) for p in _split_commas(inner)]
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    if re.fullmatch(r"-?\d+\.\d+", s):
        return float(s)
    return s


def load_yaml(text: str) -> Any:
    lines = [ln.rstrip("\r") for ln in (text or "").split("\n")]
    lines = [ln for ln in lines if not ln.lstrip().startswith("#")]
    pos = [0]

    def ind(ln: str) -> int:
        return len(ln) - len(ln.lstrip(" "))

    def skip_blank() -> None:
        while pos[0] < len(lines) and not lines[pos[0]].strip():
            pos[0] += 1

    def block(level: int) -> Any:
        skip_blank()
        if pos[0] >= len(lines):
            return None
        first = lines[pos[0]]
        if first.lstrip().startswith("- ") or first.strip() == "-":
            return seq(ind(first))
        return mapping(ind(first))

    def literal(level: int) -> str:
        buf = []
        while pos[0] < len(lines):
            ln = lines[pos[0]]
            if ln.strip() and ind(ln) <= level:
                break
            buf.append(ln[level + 2:] if ln.strip() else "")
            pos[0] += 1
        while buf and not buf[-1]:
            buf.pop()
        return "\n".join(buf) + "\n"

    def value_after(rest: str, level: int) -> Any:
        rest = rest.strip()
        if rest in ("|", "|-"):
            return literal(level)
        if rest == "":
            skip_blank()
            if pos[0] < len(lines) and ind(lines[pos[0]]) >= level and (
                ind(lines[pos[0]]) > level or lines[pos[0]].lstrip().startswith("- ")
            ):
                if ind(lines[pos[0]]) == level and not lines[pos[0]].lstrip().startswith("- "):
                    return None
                return block(level)
            return None
        return _parse_scalar(rest)

    def mapping(level: int) -> dict:
        out: dict = {}
        while True:
            skip_blank()
            if pos[0] >= len(lines):
                return out
            ln = lines[pos[0]]
            if ind(ln) != level or ln.lstrip().startswith("- "):
                return out
            m = re.match(r"^\s*([^:]+?):(?:\s(.*)|$)", ln)
            if not m:
                pos[0] += 1
                continue
            pos[0] += 1
            out[m.group(1).strip()] = value_after(m.group(2) or "", level)

    def seq(level: int) -> list:
        out: list = []
        while True:
            skip_blank()
            if pos[0] >= len(lines):
                return out
            ln = lines[pos[0]]
            if ind(ln) != level or not (ln.lstrip().startswith("- ") or ln.strip() == "-"):
                return out
            rest = ln.lstrip()[2:]
            if re.match(r"^[^\"'\[{][^:]*:(\s|$)", rest):
                lines[pos[0]] = " " * (level + 2) + rest
                out.append(mapping(level + 2))
            else:
                pos[0] += 1
                out.append(_parse_scalar(rest))
        return out

    got = block(0)
    return got if got is not None else {}


def split_fm(text: str) -> tuple[dict, str]:
    t = (text or "").replace("\r\n", "\n")
    if t.startswith("\ufeff"):
        t = t[1:]
    if t.startswith("---\n"):
        end = t.find("\n---\n", 3)
        if end >= 0:
            meta = load_yaml(t[4:end]) or {}
            return (meta if isinstance(meta, dict) else {}), t[end + 5:]
        if t.endswith("\n---"):
            meta = load_yaml(t[4:-4]) or {}
            return (meta if isinstance(meta, dict) else {}), ""
    return {}, t


def join_fm(meta: dict, body: str) -> str:
    head = dump_yaml(meta) if meta else ""
    return "---\n" + (head + "\n" if head else "") + "---\n" + (body or "")


def parse_notes(text: str) -> list[dict]:
    t = (text or "").replace("\r\n", "\n")
    chunks: list[list[str]] = [[]]
    for line in t.split("\n"):
        if line == NOTE_SEP:
            chunks.append([])
        else:
            chunks[-1].append(line)
    out: list[dict] = []
    for ch in chunks:
        raw = "\n".join(ch).strip("\n")
        if not raw.strip():
            continue
        meta, body = split_fm(raw + "\n")
        body = "\n".join(NOTE_SEP if ln == NOTE_ESC else ln for ln in body.split("\n"))
        note = dict(meta)
        note["body"] = body.strip("\n")
        out.append(note)
    return out


def dump_notes(notes: list[dict]) -> str:
    parts = []
    for n in notes:
        meta = {k: v for k, v in n.items() if k != "body"}
        body = "\n".join(NOTE_ESC if ln == NOTE_SEP else ln for ln in str(n.get("body") or "").split("\n"))
        parts.append(join_fm(meta, body.strip("\n") + "\n"))
    return (NOTE_SEP + "\n").join(parts)


def new_note_id(house: str) -> str:
    return f"n-{house}." + os.urandom(8).hex().upper()


def _lock(folder: Path) -> threading.RLock:
    key = str(folder.resolve()).lower()
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(key, threading.RLock())


LOCK_NAME = ".cabinet.lock"
STASH_SCHEMA = "cc.tfc.cabinet.stale.v1"


def file_sig(path: Path) -> str:
    """Short sha1 of the file bytes on disk (no BOM). Missing file is the empty hash."""
    try:
        data = path.read_bytes()
    except OSError:
        data = b""
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    return hashlib.sha1(data).hexdigest()[:16]


def _read_and_sig(path: Path) -> tuple[str, str]:
    try:
        data = path.read_bytes()
    except OSError:
        data = b""
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    sig = hashlib.sha1(data).hexdigest()[:16]
    return data.decode("utf-8", errors="replace"), sig


def _lock_exclusive(fh) -> None:
    if os.name == "nt":
        import msvcrt
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
    else:
        import fcntl
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)


def _unlock_exclusive(fh) -> None:
    if os.name == "nt":
        import msvcrt
        try:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
    else:
        import fcntl
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


@contextmanager
def cabinet_lock(folder: Path) -> Iterator[None]:
    """In-process RLock plus an inter-process lock file inside the rosedoc.

    Re-entrant in the same thread so a holder can call write_cabinets /
    add_missing_pins without deadlocking on a second lock-file handle.
    """
    folder = Path(folder)
    try:
        key = str(folder.resolve())
    except OSError:
        key = str(folder)
    with _lock(folder):
        depth = _LOCK_DEPTH.get(key, 0)
        if depth > 0:
            _LOCK_DEPTH[key] = depth + 1
            try:
                yield
            finally:
                _LOCK_DEPTH[key] = _LOCK_DEPTH.get(key, 1) - 1
                if _LOCK_DEPTH.get(key, 0) <= 0:
                    _LOCK_DEPTH.pop(key, None)
            return
        lock_path = folder / LOCK_NAME
        folder.mkdir(parents=True, exist_ok=True)
        fh = open(lock_path, "a+b")
        try:
            fh.seek(0, 2)
            if fh.tell() < 1:
                fh.write(b"\n")
                fh.flush()
            try:
                _lock_exclusive(fh)
            except OSError as e:
                raise TimeoutError("the cabinet is busy; try again") from e
            _LOCK_DEPTH[key] = 1
            try:
                yield
            finally:
                _LOCK_DEPTH.pop(key, None)
                _unlock_exclusive(fh)
        finally:
            fh.close()


def _stash_dir(folder: Path) -> Path:
    d = Path(folder) / "notes"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _is_cabinet_stash(name: str) -> bool:
    return name.startswith("_stale-") and name.endswith(".json") and not name.startswith("_stale-page-")


def stash_cabinets(folder: Path, body: dict[str, Any], error: str) -> str:
    """Keep a rejected save as a recoverable copy until a later save succeeds."""
    ts = int(time.time())
    path = _stash_dir(folder) / f"_stale-{ts}.json"
    n = 1
    while path.exists():
        path = _stash_dir(folder) / f"_stale-{ts}-{n}.json"
        n += 1
    rec = {"schema": STASH_SCHEMA, "saved_at": ts, "error": error, "payload": body}
    _atomic(path, json.dumps(rec, ensure_ascii=False, indent=2) + "\n")
    return path.name


def list_stashes(folder: Path) -> list[dict[str, Any]]:
    d = Path(folder) / "notes"
    if not d.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for pth in sorted(d.glob("_stale-*.json")):
        if not _is_cabinet_stash(pth.name):
            continue
        try:
            rec = json.loads(pth.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            rec = {}
        if not isinstance(rec, dict):
            rec = {}
        payload = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}
        out.append({
            "file": pth.name,
            "saved_at": rec.get("saved_at"),
            "error": rec.get("error") or "",
            "payload": payload,
        })
    return out


def clear_stashes(folder: Path) -> None:
    d = Path(folder) / "notes"
    if not d.is_dir():
        return
    for pth in d.glob("_stale-*.json"):
        if not _is_cabinet_stash(pth.name):
            continue
        try:
            pth.unlink()
        except OSError:
            pass


def _check_file_sigs(folder: Path, body: dict[str, Any]) -> str:
    if "meta_sig" in body and str(body.get("meta_sig") or "") != file_sig(folder / META):
        return "the cabinets changed since you opened them; reload the cabinets"
    if "cu_sig" in body and str(body.get("cu_sig") or "") != file_sig(folder / CU):
        return "the cabinets changed since you opened them; reload the cabinets"
    return ""


def _atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp-{os.getpid()}-{threading.get_ident()}")
    data = text if text.endswith("\n") or not text else text + "\n"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def package_of(path: Path, suffixes: Iterable[str] = ()) -> Path | None:
    """The rosedoc folder that is path, or that holds it.

    `suffixes` opts in other package words that keep the same cabinet files (for example
    (".roseimg",), from her names.yaml). With none given, only a .rosedoc counts, as before.
    """
    try:
        cur = path.resolve()
    except OSError:
        return None
    if isinstance(suffixes, str):
        suffixes = (suffixes,)
    ends = (SUFFIX, *(s.strip().lower() for s in suffixes if isinstance(s, str) and s.strip()))
    for c in (cur, *cur.parents):
        if c.name.lower().endswith(ends) and (c / MARKER).is_file():
            return c
    return None


def _one_line(raw: Any, limit: int) -> str:
    return " ".join(str(raw or "").replace("\r", " ").replace("\n", " ").split())[:limit]


def _as_dict(item: Any) -> dict | None:
    if isinstance(item, dict):
        return item
    if isinstance(item, str) and item.startswith("{") and item.endswith("}"):
        got = _parse_scalar(item)
        return got if isinstance(got, dict) else None
    return None


def _fields_out(section: Any) -> list[dict]:
    rows = section.get("fields") if isinstance(section, dict) else None
    if not isinstance(rows, list):
        return []
    out = []
    for item in rows:
        row = _as_dict(item)
        if not row:
            continue
        kind = str(row.get("type") or "input").strip().lower()
        if kind not in FIELD_TYPES:
            kind = "input"
        kept = dict(row)
        kept["type"] = kind
        kept["label"] = "" if row.get("label") is None else str(row.get("label"))
        val = row.get("value")
        if kind == "bool":
            kept["value"] = val in (True, "true", "1", 1, "yes")
        else:
            kept["value"] = "" if val is None else val
        out.append(kept)
    return out


def _stamps_out(section: Any) -> list[dict]:
    rows = section.get("stamps") if isinstance(section, dict) else None
    if not isinstance(rows, list):
        return []
    out = []
    for item in rows:
        row = _as_dict(item)
        if not row or not str(row.get("title") or "").strip():
            continue
        try:
            at = int(row.get("at") or 0)
        except (TypeError, ValueError):
            at = 0
        if at <= 0:
            continue
        grain = str(row.get("grain") or "clock").strip().lower()
        if grain not in GRAINS:
            grain = "clock"
        out.append({
            "id": str(row.get("id") or ""),
            "title": str(row.get("title") or ""),
            "at": at,
            "grain": grain,
        })
    return out


def _thoughts_out(cu: dict) -> list[dict]:
    rows = cu.get("thoughts") if isinstance(cu, dict) else None
    if not isinstance(rows, list):
        return []
    out = []
    for item in rows:
        row = _as_dict(item)
        if not row:
            continue
        leaf = str(row.get("leaf") or row.get("id") or "").strip()
        if not leaf:
            continue
        try:
            at = int(row.get("at") or 0)
        except (TypeError, ValueError):
            at = 0
        out.append({"id": str(row.get("id") or leaf), "at": at, "leaf": leaf})
    return out


def _threads_out(cu: dict) -> list[dict]:
    rows = cu.get("threads") if isinstance(cu, dict) else None
    if not isinstance(rows, list):
        return []
    out = []
    for item in rows:
        row = _as_dict(item)
        if not row:
            continue
        frm = str(row.get("from") or "").strip()
        rel = str(row.get("rel") or "").strip()
        to = str(row.get("to") or "").strip()
        if not frm and not rel and not to:
            continue
        try:
            at = int(row.get("at") or 0)
        except (TypeError, ValueError):
            at = 0
        out.append({
            "id": str(row.get("id") or ""),
            "at": at,
            "from": frm,
            "rel": rel,
            "to": to,
        })
    return out


def _chip_notes(folder: Path, root: Path) -> tuple[list[dict], list[str]]:
    # NOTE_CHIPS 20261021: a migrated cabinet reads notes from chips (pairs repaired here).
    rows, warnings = notechips.read_doc(root, folder)
    return [notechips.public(n, folder) for n in rows], warnings


def _old_notes(folder: Path, root: Path) -> list[dict]:
    # BLOTTERS 20261022: old notes stay where they are and show read-only (old: true).
    out = [{**notechips.public(n, folder), "old": True} for n in notechips.old_notes(root, folder)]
    for i, note in enumerate(parse_notes(_read(folder / NOTES))):
        if isinstance(note, dict) and str(note.get("house") or "").strip().lower() in HOUSES:
            out.append({**note, "id": f"old-{i}", "old": True})
    return out


def notes_sig(notes: list[dict]) -> str:
    raw = ",".join(sorted(f"{n.get('id')}:{n.get('rev')}" for n in notes))
    return notechips.hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def read_cabinets(folder: Path, root: Path | None = None) -> dict[str, Any]:
    meta_text, meta_sig = _read_and_sig(folder / META)
    cu_text, cu_sig = _read_and_sig(folder / CU)
    meta = load_yaml(meta_text) or {}
    if not isinstance(meta, dict):
        meta = {}
    cu = load_yaml(cu_text) or {}
    if not isinstance(cu, dict):
        cu = {}
    marker = load_yaml(_read(folder / MARKER)) or {}
    title = ""
    if isinstance(marker, dict):
        title = str(marker.get("title") or "")
    notes = []
    chips = notechips.is_migrated(root)
    warnings: list[str] = []
    if chips:
        notes, warnings = _chip_notes(folder, root)
        sig = notes_sig(notes)
        notes = notes + _old_notes(folder, root)
    else:
        for note in parse_notes(_read(folder / NOTES)):
            if not isinstance(note, dict):
                continue
            house = str(note.get("house") or "").strip().lower()
            if house not in HOUSES:
                continue
            notes.append(note)
    extra: dict[str, Any] = {}
    if chips:
        extra = {"chips": True, "notes_sig": sig, "rels": notechips.rels_used(root),
                 "note_warnings": warnings}
    return {
        **extra,
        "ok": True,
        "title": title,
        "houses": list(PLACES),
        "meta_sig": meta_sig,
        "cu_sig": cu_sig,
        "stashes": list_stashes(folder),
        "io": {"fields": _fields_out(meta.get("io"))},
        "ab": {"fields": _fields_out(meta.get("ab"))},
        "dx": {"fields": _fields_out(meta.get("dx"))},
        "tps": {"stamps": _stamps_out(meta.get("tps"))},
        "cu": {
            "next": int(cu.get("next") or 1) if str(cu.get("next") or "").lstrip("-").isdigit() else 1,
            "thoughts": _thoughts_out(cu),
            "threads": _threads_out(cu),
            "fields": _fields_out(meta.get("cu")),
        },
        "notes": notes,
    }


def _clean_fields(rows: Any) -> tuple[list[dict] | None, str]:
    if rows is None:
        rows = []
    if not isinstance(rows, list):
        return None, "fields need a list"
    if len(rows) > 200:
        return None, "too many fields"
    out = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        label = _one_line(item.get("label"), 200)
        kind = str(item.get("type") or "input").strip().lower()
        if kind not in FIELD_TYPES:
            kind = "input"
        val = item.get("value")
        blank_val = val in (None, "", False) or (isinstance(val, str) and not val.strip())
        if not label and blank_val:
            continue
        if not label:
            return None, "a field needs a label"
        kept = {k: v for k, v in item.items() if k not in ("type", "label", "value")}
        kept["type"] = kind
        kept["label"] = label
        if kind == "bool":
            kept["value"] = val in (True, "true", "1", 1, "yes")
        elif kind == "time":
            if isinstance(val, bool) or val is None:
                kept["value"] = ""
            elif isinstance(val, int):
                kept["value"] = val
            else:
                text = _one_line(val, 80)
                kept["value"] = int(text) if re.fullmatch(r"-?\d+", text) else text
        else:
            text = str(val or "")
            if len(text) > 8000:
                return None, "that field is too long"
            kept["value"] = text
        out.append(kept)
    return out, ""


def _stamp_id(title: str, at: int, existing: str) -> str:
    if existing:
        return _one_line(existing, 80)
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "stamp"
    return f"{slug}-{at}"[:80]


def _clean_stamps(rows: Any) -> tuple[list[dict] | None, str]:
    if rows is None:
        rows = []
    if not isinstance(rows, list):
        return None, "stamps need a list"
    if len(rows) > 200:
        return None, "too many stamps"
    out = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        title = _one_line(item.get("title"), 200)
        if not title:
            continue
        try:
            at = int(item.get("at") or 0)
        except (TypeError, ValueError):
            return None, "a stamp needs a when"
        if at <= 0:
            return None, "a stamp needs a when"
        grain = str(item.get("grain") or "day").strip().lower()
        if grain not in GRAINS:
            grain = "day"
        out.append({
            "id": _stamp_id(title, at, str(item.get("id") or "")),
            "title": title,
            "at": at,
            "grain": grain,
        })
    return out, ""


def _clean_thoughts(rows: Any, now: int) -> tuple[list[dict] | None, str]:
    if rows is None:
        rows = []
    if not isinstance(rows, list):
        return None, "thoughts need a list"
    if len(rows) > 400:
        return None, "too many thoughts"
    out = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        leaf = _one_line(item.get("leaf") or item.get("id"), 80)
        if not leaf:
            continue
        try:
            at = int(item.get("at") or 0)
        except (TypeError, ValueError):
            at = 0
        if at <= 0:
            at = now
        out.append({"id": leaf, "at": at, "leaf": leaf})
    return out, ""


def _clean_threads(rows: Any, now: int) -> tuple[list[dict] | None, str]:
    if rows is None:
        rows = []
    if not isinstance(rows, list):
        return None, "threads need a list"
    if len(rows) > 400:
        return None, "too many threads"
    out = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        frm = _one_line(item.get("from"), 80)
        rel = _one_line(item.get("rel"), 80)
        to = _one_line(item.get("to"), 80)
        if not frm and not rel and not to:
            continue
        if not frm or not to:
            return None, "a thread needs a from and a to"
        if not rel:
            rel = "is"
        try:
            at = int(item.get("at") or 0)
        except (TypeError, ValueError):
            at = 0
        if at <= 0:
            at = now
        out.append({"id": f"{frm}*{rel}>{to}"[:240], "at": at, "from": frm, "rel": rel, "to": to})
    return out, ""


def _clean_notes(rows: Any, now: int) -> tuple[list[dict] | None, str]:
    if rows is None:
        rows = []
    if not isinstance(rows, list):
        return None, "notes need a list"
    if len(rows) > 200:
        return None, "too many notes"
    out = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        house = str(item.get("house") or "").strip().lower()
        title = _one_line(item.get("title"), 200)
        body = str(item.get("body") or "").replace("\r\n", "\n")
        if len(body) > 100_000:
            return None, "a note is too long"
        klass = _one_line(item.get("classification"), 200)
        if not title and not body.strip() and not klass:
            continue
        if house not in HOUSES:
            return None, "a note needs a cabinet"
        if not title:
            return None, "a note needs a title"
        try:
            date = int(item.get("date") or 0)
        except (TypeError, ValueError):
            date = 0
        if date <= 0:
            date = now
        note_id = _one_line(item.get("note_id"), 80)
        if not note_id.startswith("n-"):
            note_id = new_note_id(house)
        note: dict[str, Any] = {"note_id": note_id, "house": house, "title": title}
        if klass:
            note["classification"] = klass
        note["date"] = date
        spawned = item.get("spawned")
        if isinstance(spawned, list) and spawned:
            note["spawned"] = [_one_line(x, 80) for x in spawned if _one_line(x, 80)]
        note["body"] = body.strip("\n")
        out.append(note)
    return out, ""


def _check_chip_notes(folder: Path, root: Path, rows: Any, sig: Any) -> str:
    current, _w = _chip_notes(folder, root)
    if sig and str(sig) != notes_sig(current):
        return "the notes changed since you opened them; reload the cabinets"
    have = {n["id"]: n for n in current}
    for item in rows if isinstance(rows, list) else []:
        if not isinstance(item, dict):
            continue
        cid = str(item.get("id") or "")
        if cid and cid in have and item.get("rev") not in (None, "") and int(item.get("rev") or 0) != have[cid]["rev"]:
            return f"\"{have[cid]['title']}\" changed since you opened it; reload the cabinets"
    return ""


def _save_chip_notes(folder: Path, root: Path, rows: Any, sig: Any) -> None:
    current, _w = _chip_notes(folder, root)
    keep: set[str] = set()
    for item in rows if isinstance(rows, list) else []:
        if not isinstance(item, dict) or not str(item.get("title") or "").strip():
            continue
        cid = str(item.get("id") or "")
        if item.get("old") or cid.startswith("old-") or (cid and cid not in {n["id"] for n in current}
                                                       and cid in {n["id"] for n in notechips.old_notes(root, folder)}):
            continue  # BLOTTERS: old notes are read-only; never copied into blotters
        rev = item.get("rev")
        n = notechips.save(root, folder, item, int(rev) if str(rev or "").isdigit() else None)
        keep.add(n["id"])
    if sig:  # only a client that saw the whole list may drop notes from it
        for n in current:
            if n["id"] not in keep:
                notechips.drop(root, folder, n["id"])


def write_cabinets(folder: Path, body: dict[str, Any], root: Path | None = None) -> dict[str, Any]:
    if not isinstance(body, dict):
        return {"ok": False, "error": "nothing to save"}
    now = int(time.time())
    fields: dict[str, list] = {}
    for house in FIELD_HOUSES:
        if house not in body:
            continue
        sec = body.get(house) if isinstance(body.get(house), dict) else {}
        if house == "cu" and "fields" not in sec:
            continue
        cleaned, err = _clean_fields(sec.get("fields"))
        if err:
            return {"ok": False, "error": err}
        fields[house] = cleaned or []
    stamps = None
    stamps_sent = "tps" in body
    if stamps_sent:
        tps_in = body.get("tps") if isinstance(body.get("tps"), dict) else {}
        stamps, err = _clean_stamps(tps_in.get("stamps"))
        if err:
            return {"ok": False, "error": err}
    cu_in = body.get("cu") if isinstance(body.get("cu"), dict) else {}
    thoughts = None
    thoughts_sent = "cu" in body and "thoughts" in cu_in
    threads = None
    threads_sent = "cu" in body and "threads" in cu_in
    if thoughts_sent:
        thoughts, err = _clean_thoughts(cu_in.get("thoughts"), now)
        if err:
            return {"ok": False, "error": err}
    if threads_sent:
        threads, err = _clean_threads(cu_in.get("threads"), now)
        if err:
            return {"ok": False, "error": err}
    chips = notechips.is_migrated(root)
    notes = None
    if chips:
        pass
    elif "notes" in body:
        notes, err = _clean_notes(body.get("notes"), now)
        if err:
            return {"ok": False, "error": err}

    try:
        with cabinet_lock(folder):
            err = _check_file_sigs(folder, body)
            if err:
                stashed = stash_cabinets(folder, body, err)
                return {"ok": False, "error": err, "stale": True, "stashed": stashed}
            if chips:
                err = _check_chip_notes(folder, root, body.get("notes"), body.get("notes_sig"))
                if err:
                    stashed = stash_cabinets(folder, body, err)
                    return {"ok": False, "error": err, "stale": True, "stashed": stashed}
            meta = load_yaml(_read(folder / META)) or {}
            if not isinstance(meta, dict):
                meta = {}
            meta_dirty = bool(fields) or stamps_sent
            for house, cleaned in fields.items():
                sec = meta.get(house)
                if house == "cu" and not cleaned and not isinstance(sec, dict):
                    continue  # no empty cu: section in meta.yaml until CU writes a field
                if not isinstance(sec, dict):
                    sec = {}
                sec["fields"] = cleaned
                meta[house] = sec
            if stamps_sent:
                tps = meta.get("tps")
                if not isinstance(tps, dict):
                    tps = {}
                tps["stamps"] = stamps or []
                meta["tps"] = tps
            if meta_dirty:
                ordered = {h: meta[h] for h in ("io", "cu", "ab", "dx", "tps") if h in meta}
                ordered.update({k: v for k, v in meta.items() if k not in ordered})
                _atomic(folder / META, dump_yaml(ordered))

            if thoughts_sent or threads_sent:
                cu = load_yaml(_read(folder / CU)) or {}
                if not isinstance(cu, dict):
                    cu = {}
                if thoughts_sent:
                    cu["thoughts"] = thoughts or []
                if threads_sent:
                    if threads:
                        cu["threads"] = threads
                    elif "threads" in cu:
                        cu["threads"] = []
                try:
                    nxt = int(cu.get("next") or 1)
                except (TypeError, ValueError):
                    nxt = 1
                thought_n = len(cu.get("thoughts") or [])
                cu["next"] = max(nxt, thought_n + 1, 1)
                cu.setdefault("thoughts", [])
                _atomic(folder / CU, dump_yaml(cu))
            if chips:
                if "notes" in body or body.get("notes_sig"):
                    _save_chip_notes(folder, root, body.get("notes"), body.get("notes_sig"))
            elif notes is not None:
                _atomic(folder / NOTES, dump_notes(notes or []))
            clear_stashes(folder)
    except TimeoutError as e:
        return {"ok": False, "error": str(e)}
    return read_cabinets(folder, root)


def tag_slug(raw: str) -> str:
    """The word is the tag. ROSE and rose are the same bag-label."""
    s = (raw or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    s = s.lstrip("#").strip()
    s = re.sub(r"\s+", "-", s)
    s = s.lower()
    s = re.sub(r"[^a-z0-9_/-]+", "", s)
    s = re.sub(r"-{2,}", "-", s).strip("-/")
    if not s or not re.match(r"[a-z0-9]", s):
        return ""
    return s


def extract_hash_tags(text: str) -> list[str]:
    """#hashtags in page text, unique, in order.

    Skips ATX headings (the heading marker; tags in the title text still count),
    inline code, fenced blocks, and hex colors such as #fff or #ffffff.
    """
    if not text:
        return []
    src = str(text).replace("\r\n", "\n").replace("\r", "\n")
    kept: list[str] = []
    fence = None
    for line in src.split("\n"):
        if fence is not None:
            if line.strip().startswith(fence):
                fence = None
            continue
        opened = _FENCE_OPEN_RE.match(line)
        if opened:
            fence = opened.group(1)
            continue
        heading = _HEADING_RE.match(line)
        if heading:
            line = heading.group(1)
        line = _INLINE_CODE_RE.sub(" ", line)
        kept.append(line)
    blob = "\n".join(kept)
    out: list[str] = []
    seen: set[str] = set()
    for m in TAG_RE.finditer(blob):
        token = "#" + m.group(1)
        if _HEX_TAG_RE.match(token):
            continue
        slug = tag_slug(m.group(1))
        if slug and slug not in seen:
            seen.add(slug)
            out.append(slug)
    return out


def add_missing_pins(folder: Path, slugs: list[str], root: Path | None = None) -> dict[str, Any]:
    """Add-only CU pins for the given slugs. Never removes a pin.

    Uses cabinet_lock and the current cu-tags file. Does not stash on failure
    and does not clear existing cabinet stashes. Returns a read_cabinets
    document plus 'added'. On failure: ok False and 'pending' (the slugs
    still missing).
    """
    want: list[str] = []
    seen: set[str] = set()
    for raw in slugs or []:
        slug = tag_slug(str(raw or ""))
        if slug and slug not in seen:
            seen.add(slug)
            want.append(slug)

    def _have(cabs: dict[str, Any]) -> set[str]:
        rows = ((cabs.get("cu") or {}).get("thoughts") or [])
        return {str(t.get("leaf") or t.get("id") or "").strip().lower() for t in rows if isinstance(t, dict)}

    def _once() -> dict[str, Any]:
        with cabinet_lock(folder):
            cabs = read_cabinets(folder, root)
            have = _have(cabs)
            missing = [s for s in want if s not in have]
            if not missing:
                out = dict(cabs)
                out["ok"] = True
                out["added"] = []
                return out
            cu = load_yaml(_read(folder / CU)) or {}
            if not isinstance(cu, dict):
                cu = {}
            thoughts = list(_thoughts_out(cu))
            now = int(time.time())
            have_now = {str(t.get("leaf") or t.get("id") or "").strip().lower() for t in thoughts}
            added: list[str] = []
            for slug in missing:
                if slug in have_now:
                    continue
                thoughts.append({"id": slug, "at": now, "leaf": slug})
                have_now.add(slug)
                added.append(slug)
            if not added:
                out = dict(read_cabinets(folder, root))
                out["ok"] = True
                out["added"] = []
                return out
            cu["thoughts"] = thoughts
            try:
                nxt = int(cu.get("next") or 1)
            except (TypeError, ValueError):
                nxt = 1
            cu["next"] = max(nxt, len(thoughts) + 1, 1)
            cu.setdefault("thoughts", [])
            _atomic(folder / CU, dump_yaml(cu))
            out = dict(read_cabinets(folder, root))
            out["ok"] = True
            out["added"] = added
            return out

    try:
        result = _once()
    except Exception as e:
        result = {"ok": False, "error": str(e), "pending": want}
    if result.get("ok"):
        return result
    try:
        retry = _once()
    except Exception as e:
        retry = {"ok": False, "error": str(e), "pending": want}
    if retry.get("ok"):
        return retry
    pending = [s for s in want if s not in _have(retry) and s not in _have(result)]
    if not pending:
        pending = list(want)
    out = dict(retry) if isinstance(retry, dict) else {"ok": False}
    out["ok"] = False
    out["pending"] = pending
    return out


def repoint_doc_chips(old_abs: Path, new_abs: Path, root: Path | None) -> int:
    """Update blotter master `doc` paths after a rosedoc folder moves.

    Carbon copies travel with the package. Masters stay in the shared blotters
    home; only their doc pointer (and a matching carbon at the new folder)
    is rewritten. Matches THE FILE CABINET's folder-rename repoint.
    """
    if root is None:
        return 0
    try:
        old_rel = Path(old_abs).resolve().relative_to(Path(root).resolve()).as_posix()
        new_rel = Path(new_abs).resolve().relative_to(Path(root).resolve()).as_posix()
    except (OSError, ValueError):
        return 0
    if old_rel == new_rel:
        return 0
    moved = 0
    with notechips._LOCK:
        for _cid, mp in notechips.all_masters(root).items():
            n, _t, meol = notechips._read_chip(mp)
            if n is None or not n.get("doc"):
                continue
            doc = str(n["doc"])
            if doc != old_rel and not doc.startswith(old_rel + "/"):
                continue
            doc_new = new_rel + doc[len(old_rel):]
            folder = Path(root) / Path(*doc_new.split("/"))
            cp = notechips.carbon_dir(folder) / mp.name
            if not cp.exists():
                continue
            n2 = notechips.stamp({**n, "doc": doc_new}, int(n.get("rev") or 0) + 1)
            notechips._write_pair(root, folder, n2, mp, cp, meol)
            moved += 1
    return moved


def move_package(folder: Path, dest: Path, root: Path | None = None) -> dict[str, Any]:
    """Move a rosedoc folder to dest (which must not exist) and repoint chips.

    The inter-process cabinet lock is released before the folder is renamed,
    because Windows will not move a directory that has a locked file inside it.
    The in-process lock is held across the move so the same app cannot interleave.
    """
    folder = Path(folder)
    dest = Path(dest)
    if not folder.is_dir() or not folder.name.lower().endswith(SUFFIX):
        return {"ok": False, "error": "not a rosedoc"}
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        src = folder.resolve()
        dest_r = dest.resolve()
        parent = dest_r.parent
    except OSError:
        return {"ok": False, "error": "could not move that card"}
    if dest_r == src or src in dest_r.parents:
        return {"ok": False, "error": "cannot move a card into itself"}
    with _lock(folder):
        if dest.exists() or any(c.name.lower() == dest.name.lower() for c in dest.parent.iterdir()):
            return {"ok": False, "error": "that name is already here"}
        try:
            shutil.move(str(src), str(dest_r))
        except OSError:
            return {"ok": False, "error": "could not move that card"}
        try:
            new_abs = dest_r.resolve()
        except OSError:
            new_abs = dest_r
        chips = 0
        try:
            chips = repoint_doc_chips(src, new_abs, root)
        except Exception:
            chips = 0
            err_chips = True
        else:
            err_chips = False
    out = {
        "ok": True,
        "name": new_abs.name,
        "from": str(src),
        "to": str(new_abs),
        "chips": chips,
    }
    if err_chips:
        out["chips_error"] = True
    return out


# CRATE_VIEW 20261021: one read-only report of what this rosedoc carries.
# Local data only (no cross-doc chests). Agents edit via PUT /api/cabinets.
PAGE = "file.md"


def crate_view(folder: Path, root: Path | None = None) -> dict[str, Any]:
    cabs = read_cabinets(folder, root)
    marker = load_yaml(_read(folder / MARKER)) or {}
    if not isinstance(marker, dict):
        marker = {}
    headers, _body = split_fm(_read(folder / PAGE))
    notes = []
    for n in cabs.get("notes") or []:
        row = {
            "house": str(n.get("house") or ""),
            "title": str(n.get("title") or ""),
            "classification": str(n.get("classification") or n.get("class") or ""),
            "body": str(n.get("body") or ""),
        }
        if cabs.get("chips"):
            for k in ("id", "on", "rel", "pins", "threads", "created", "rev", "conflict", "type"):
                row[k] = n.get(k)
        notes.append(row)
    cu = cabs.get("cu") or {}
    return {
        "ok": True,
        "title": str(marker.get("title") or cabs.get("title") or folder.name),
        "crate": str(marker.get("crate") or ""),
        "created": str(marker.get("created") or ""),
        "headers": {str(k): v for k, v in (headers or {}).items()},
        "io": (cabs.get("io") or {}).get("fields") or [],
        "ab": (cabs.get("ab") or {}).get("fields") or [],
        "dx": (cabs.get("dx") or {}).get("fields") or [],
        "tps": (cabs.get("tps") or {}).get("stamps") or [],
        "cu": {"pins": cu.get("thoughts") or [], "threads": cu.get("threads") or [],
               "fields": cu.get("fields") or []},  # CRATE_CU 20261022: cu: fields from meta.yaml
        "notes": notes,
        "chips": bool(cabs.get("chips")),
    }


def _md_val(v: Any) -> str:
    if isinstance(v, list):
        return ", ".join(_md_val(x) for x in v)
    if isinstance(v, dict):
        return ", ".join(f"{k}: {_md_val(x)}" for k, x in v.items())
    if v is True:
        return "yes"
    if v is False:
        return "no"
    return _one_line(v, 400)


def _when(at: Any) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(int(at)))
    except (TypeError, ValueError, OverflowError, OSError):
        return str(at or "")


def crate_markdown(view: dict[str, Any]) -> str:
    out = [f"# {view.get('title') or 'rosedoc'}", ""]
    sub = [x for x in (view.get("crate"), view.get("path")) if x]
    if sub:
        out += [" · ".join(f"`{x}`" for x in sub), ""]

    def chest(name: str, lines: list[str]) -> None:
        if lines:
            out.extend([f"## {name}", "", *lines, ""])

    chest("headers", [f"- **{k}:** {_md_val(v)}" for k, v in (view.get("headers") or {}).items() if _md_val(v)])
    for key, name in (("io", "librarian (IO)"), ("cu", "gamemaker (CU)"), ("ab", "detective (AB)"), ("dx", "developer (DX)")):
        rows = (view.get(key) or {}).get("fields") if key == "cu" else view.get(key)  # CRATE_CU 20261022
        chest(name, [f"- **{f.get('label') or '?'}:** {_md_val(f.get('value'))}" for f in rows or []])
    chest("tps", [f"- {s.get('title')} — {_when(s.get('at'))} ({s.get('grain')})" for s in view.get("tps") or []])
    cu = view.get("cu") or {}
    pins = [str(p.get("leaf") or p.get("id") or "") for p in cu.get("pins") or []]
    chest("as pin", [" ".join(f"`{p}`" for p in pins if p)] if pins else [])
    chest("as thread", [f"- {t.get('from') or '—'} → *{t.get('rel') or '—'}* → {t.get('to') or ''}" for t in cu.get("threads") or []])
    lines: list[str] = []

    def note_md(n: dict, depth: int) -> None:
        mark = "#" * min(3 + depth, 6)
        head = f"{mark} {n.get('title') or 'note'} ({str(n.get('house') or '').upper()}"
        head += f" · {n['classification']})" if n.get("classification") else ")"
        if n.get("rel") and depth:
            head = f"{mark} ↳ *{n['rel']}* · " + head[len(mark) + 1:]
        if n.get("id"):
            head += f" `{n['id']}`"
        if n.get("conflict"):
            head += " ⚠ two versions"
        lines.extend([head, ""])
        if n.get("orphan_of"):
            lines.extend([f"*orphaned from {n['orphan_of']}*", ""])
        lines.extend([str(n.get("body") or "").strip(), ""])
        if n.get("pins"):
            lines.extend([" ".join(f"`{p}`" for p in n["pins"]), ""])
        for t in n.get("threads") or []:
            lines.append(f"- *{t.get('rel')}* → {t.get('word')}")
        if n.get("threads"):
            lines.append("")
        for ch in n.get("children") or []:
            note_md(ch, depth + 1)

    rows = view.get("notes") or []
    for n in (notechips.tree(rows) if view.get("chips") else rows):
        note_md(n, 0)
    chest("notes", lines)
    return "\n".join(out).rstrip() + "\n"
