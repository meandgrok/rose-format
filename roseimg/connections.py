"""The shared connections list: the one reader and writer of the connectors file.

A connection is a named home folder on this machine (File Cabinet calls them
connectors). Every rom sees the same list, in the same order, with the same ids.

Where the list lives comes from mypi.yaml `connectors:` (find.connectors_path);
no rom names that folder in code. File Cabinet is the one place the list is
managed (add, rename, remove, icon, colour, star) and it writes through save().
Every other rom only reads, through rows() or brief().

  load(p, old)   File Cabinet's full rows; migrates an old connectors.json once
  save(rows, p)  writes the list (same YAML bytes File Cabinet always wrote)
  rows(p)        read-only full rows for other roms; never migrates or writes
  brief(p)       read-only id/name/path strings (DATBOX, CAB)

p defaults to path(). A rom may pass its own path (a test scratch copy, or an
env override it already had); old defaults to the .json beside p.
"""

from __future__ import annotations

import json
import sys
import threading
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
_VENDOR = _HERE / "vendor"
if _VENDOR.is_dir() and str(_VENDOR) not in sys.path:
    sys.path.append(str(_VENDOR))

import yaml  # noqa: E402  vendored PyYAML beside this file
import find as _find  # noqa: E402  mypi.yaml pointer

SCHEMA = "cc.tfc.connectors.v1"  # the list's own header, used only when a header is missing
SKU = "cc.tfc"
KEY = "connectors"
MIGRATE_LOCK = threading.Lock()


def path(start: Path | None = None) -> Path:
    """The list's file, from mypi.yaml `connectors:`."""
    return _find.connectors_path(start)


def json_path(p: Path | None = None) -> Path:
    """The old JSON store beside the list (migrated once, then kept as .migrated)."""
    p = Path(p) if p is not None else path()
    return p.with_suffix(".json")


def dump_text(doc: dict[str, Any]) -> str:
    return yaml.safe_dump(doc, allow_unicode=True, sort_keys=False, default_flow_style=False, width=4096)


def _keep(rows: Any) -> list[dict[str, Any]]:
    if not isinstance(rows, list):
        return []
    return [r for r in rows if isinstance(r, dict) and r.get("id") and r.get("path")]


def _of(doc: Any) -> Any:
    return doc.get(KEY) if isinstance(doc, dict) else None


def _val(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith('"'):
        try:
            return str(json.loads(raw))
        except ValueError:
            return raw.strip('"')
    if raw.startswith("'") and raw.endswith("'") and len(raw) >= 2:
        return raw[1:-1].replace("''", "'")
    return raw


def _line_rows(text: str) -> list[dict[str, str]]:
    """Plain list-of-maps reader, only for a file YAML cannot read."""
    rows: list[dict[str, str]] = []
    inside = False
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith((" ", "\t", "-")):
            inside = line.split(":", 1)[0].strip() == KEY
            continue
        if not inside:
            continue
        s = line.strip()
        if s.startswith("- "):
            rows.append({})
            s = s[2:]
        if rows and ":" in s:
            k, v = s.split(":", 1)
            rows[-1][k.strip()] = _val(v)
    return rows


def migrate(p: Path | None = None, old: Path | None = None) -> None:
    """One time: connectors.json -> connectors.yaml, checked, then the json is renamed (kept)."""
    p = Path(p) if p is not None else path()
    old = Path(old) if old is not None else json_path(p)
    with MIGRATE_LOCK:
        if p.exists() or not old.is_file():
            return
        try:
            doc = json.loads(old.read_text(encoding="utf-8"))
            text = dump_text(doc)
            if yaml.safe_load(text) != doc:
                raise ValueError("round trip differs")
            tmp = p.with_name(p.name + ".tmp")
            tmp.write_text(text, encoding="utf-8", newline="\n")
            if yaml.safe_load(tmp.read_text(encoding="utf-8")) != doc:
                tmp.unlink()
                raise ValueError("written file differs")
            tmp.replace(p)
            old.rename(old.with_name(old.name + ".migrated"))
            print(f"connections: {old.name} moved to {p.name} (old file kept as {old.name}.migrated)")
        except (OSError, ValueError, yaml.YAMLError) as e:
            sys.stderr.write(f"connections: migration skipped: {type(e).__name__}: {e}\n")


def load(p: Path | None = None, old: Path | None = None) -> list[dict[str, Any]]:
    """File Cabinet's read: migrates an old JSON store once; a broken file reads as empty."""
    p = Path(p) if p is not None else path()
    old = Path(old) if old is not None else json_path(p)
    if not p.is_file():
        migrate(p, old)
    if not p.is_file():
        if not old.is_file():  # migration failed: read the old file, never lose rows
            return []
        try:
            doc = json.loads(old.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
    else:
        try:
            doc = yaml.safe_load(p.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError):
            return []
    return _keep(_of(doc))


def _head(p: Path) -> dict[str, Any]:
    try:
        doc = yaml.safe_load(p.read_text(encoding="utf-8")) if p.is_file() else None
    except (OSError, yaml.YAMLError):
        doc = None
    doc = doc if isinstance(doc, dict) else {}
    return {"schema": doc.get("schema") or SCHEMA, "sku": doc.get("sku") or SKU}


def save(rows: list[dict[str, Any]], p: Path | None = None, old: Path | None = None,
         head: dict[str, Any] | None = None) -> None:
    """Write the list. Only File Cabinet calls this."""
    p = Path(p) if p is not None else path()
    old = Path(old) if old is not None else json_path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    out = dict(head) if head is not None else _head(p)
    out.pop(KEY, None)
    out[KEY] = rows
    migrate(p, old)
    p.write_text(dump_text(out), encoding="utf-8", newline="\n")


def rows(p: Path | None = None) -> list[dict[str, Any]]:
    """Read-only full rows for any rom. Never migrates or writes."""
    p = Path(p) if p is not None else path()
    if p.is_file():
        try:
            text = p.read_text(encoding="utf-8-sig")
        except OSError:
            return []
        try:
            got = _keep(_of(yaml.safe_load(text)))
        except yaml.YAMLError:
            got = []
        return got or _keep(_line_rows(text))
    old = json_path(p)
    if not old.is_file():
        return []
    try:
        return _keep(_of(json.loads(old.read_text(encoding="utf-8"))))
    except (OSError, ValueError):
        return []


def text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


def brief(p: Path | None = None) -> list[dict[str, str]]:
    """id, name and path as strings, in list order."""
    return [{"id": text(r.get("id")), "name": text(r.get("name")), "path": text(r.get("path"))}
            for r in rows(p)]
