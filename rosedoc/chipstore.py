"""GTD chip store: one .rosebin folder per bin, one .chip file per card.

  store/gtd/gtd.yaml                      index: schema, sku, bin order
  store/gtd/<slug>-<binid>.rosebin/
    bin.yaml                              bin id, name, dates, card order
    <slug>-<cardid>.chip                  one card (YAML)

Agents may edit these files directly. Every request re-reads from disk,
and a write refuses to land on a file that changed since it was read.
A file that does not parse is skipped with a warning and never rewritten.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import secrets
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent / "vendor"))
import yaml  # noqa: E402  (vendored PyYAML, pure python)

ID_RE = re.compile(r"^[0-9a-f]{8}$")
TAIL_RE = re.compile(r"-([0-9a-f]{8})$")
INDEX_SCHEMA = "bb.gtd.v2"
BIN_SCHEMA = "bb.gtd.bin.v2"
CHIP_SCHEMA = "bb.gtd.chip.v2"
SKU = "bb.gtd"


def _log(msg: str) -> None:
    if sys.stderr is not None:  # pythonw has no stderr
        try:
            sys.stderr.write(msg)
        except (OSError, ValueError):
            pass


class Conflict(Exception):
    """A file changed on disk after it was read."""


# ---------- small helpers ----------

def mint(taken: set[str]) -> str:
    for _ in range(16):
        made = secrets.token_hex(4)
        if made not in taken:
            return made
    return secrets.token_hex(4)


def slug(text: Any, fallback: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")[:40].strip("-")
    return s or fallback


def tail_id(path: Path) -> str:
    name = path.name
    for ext in (".rosebin", ".chip"):
        if name.endswith(ext):
            name = name[: -len(ext)]
    m = TAIL_RE.search(name)
    return m.group(1) if m else ""


def to_epoch(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, dt.datetime):
        if value.tzinfo is None:
            value = value.astimezone()
        return int(value.timestamp())
    if isinstance(value, dt.date):
        return int(dt.datetime(value.year, value.month, value.day).timestamp())
    text = str(value or "").strip()
    if not text:
        return 0
    if text.isdigit():
        return int(text)
    try:
        got = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return 0
    if got.tzinfo is None:
        got = got.astimezone()
    return int(got.timestamp())


def to_stamp(epoch: Any) -> str:
    n = to_epoch(epoch)
    if n <= 0:
        return ""
    return dt.datetime.fromtimestamp(n).astimezone().isoformat(timespec="seconds")


def to_bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("true", "yes", "y", "on", "1", "x")
    return bool(value)


def to_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def to_id(value: Any) -> str:
    text = to_text(value).strip().lower()
    return text if ID_RE.fullmatch(text) else ""


# ---------- YAML out ----------

class _Q(str):
    """Always single-quoted (ids, so 12345678 never turns into a number)."""


class _Block(str):
    """Literal block scalar (multi-line capture)."""


class _Dumper(yaml.SafeDumper):
    pass


_Dumper.add_representer(_Q, lambda d, v: d.represent_scalar("tag:yaml.org,2002:str", str(v), style="'"))
_Dumper.add_representer(_Block, lambda d, v: d.represent_scalar("tag:yaml.org,2002:str", str(v), style="|"))


def _block(text: str) -> Any:
    if not text:
        return ""
    # Block style can't carry trailing spaces, so they are trimmed for the file.
    text = "\n".join(line.rstrip(" \t") for line in text.split("\n")).strip("\n")
    return _Block(text) if text else ""


def dump(data: dict[str, Any]) -> str:
    return yaml.dump(data, Dumper=_Dumper, sort_keys=False, allow_unicode=True,
                     default_flow_style=False, width=100)


# ---------- files ----------

def read_file(path: Path) -> tuple[str, tuple[int, int], str]:
    raw = path.read_bytes()
    stat = os.stat(path)
    text = raw.decode("utf-8-sig")
    eol = "\r\n" if "\r\n" in text else "\n"
    return text.replace("\r\n", "\n"), (stat.st_mtime_ns, stat.st_size), eol


def sig_of(path: Path) -> tuple[int, int] | None:
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return None
    return (st.st_mtime_ns, st.st_size)


def write_atomic(path: Path, text: str, eol: str = "\n") -> tuple[int, int]:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    data = text.replace("\r\n", "\n")
    if eol == "\r\n":
        data = data.replace("\n", "\r\n")
    with open(tmp, "wb") as fh:
        fh.write(data.encode("utf-8"))
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    return sig_of(path) or (0, 0)


def parse_yaml(text: str) -> dict[str, Any]:
    data = yaml.safe_load(text) if text.strip() else {}
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ValueError("top level is not a mapping")
    return data


# ---------- the store ----------

class Store:
    def __init__(self, root: Path, legacy_json: Path) -> None:
        self.root = root
        self.index = root / "gtd.yaml"
        self.legacy = legacy_json

    # ---- index ----
    def read_index(self) -> tuple[list[str], dict[str, Any]]:
        """Bin order from gtd.yaml; meta holds sig/eol/ok for a safe rewrite."""
        meta: dict[str, Any] = {"sig": None, "eol": "\n", "ok": True}
        if not self.index.is_file():
            return [], meta
        try:
            text, sig, eol = read_file(self.index)
            data = parse_yaml(text)
        except (OSError, ValueError, yaml.YAMLError) as e:
            meta["ok"] = False
            meta["warning"] = f"gtd.yaml did not parse ({type(e).__name__}); left as is"
            return [], meta
        meta.update(sig=sig, eol=eol)
        order = [to_id(x) for x in (data.get("bins") or []) if to_id(x)] if isinstance(data.get("bins"), list) else []
        return order, meta

    def write_index(self, order: list[str], meta: dict[str, Any]) -> None:
        if not meta.get("ok", True):
            return  # never overwrite an index we could not read
        if sig_of(self.index) != meta.get("sig"):
            raise Conflict("gtd.yaml")
        body = {"schema": INDEX_SCHEMA, "sku": SKU, "bins": [_Q(b) for b in order]}
        meta["sig"] = write_atomic(self.index, dump(body), meta.get("eol", "\n"))

    # ---- bins ----
    def folders(self) -> list[Path]:
        if not self.root.is_dir():
            return []
        return sorted(p for p in self.root.iterdir() if p.is_dir() and p.name.endswith(".rosebin"))

    def load_all(self) -> tuple[list[dict[str, Any]], list[str]]:
        warnings: list[str] = []
        order, meta = self.read_index()
        if meta.get("warning"):
            warnings.append(meta["warning"])
        rows: dict[str, dict[str, Any]] = {}
        for folder in self.folders():
            row = self.load_bin_folder(folder)
            warnings.extend(row["_warnings"])
            if row.get("_broken"):
                continue
            if row["id"] in rows:
                warnings.append(f"{folder.name}: same bin id as {rows[row['id']]['_dir'].name}; skipped")
                continue
            rows[row["id"]] = row
        ranked = [rows[b] for b in order if b in rows]
        rest = sorted((r for b, r in rows.items() if b not in order), key=lambda r: (r["created"], r["name"]))
        return ranked + rest, warnings

    def find_bin(self, bid: str) -> dict[str, Any] | None:
        for folder in self.folders():
            if tail_id(folder) == bid:
                row = self.load_bin_folder(folder)
                if not row.get("_broken") and row["id"] == bid:
                    return row
        rows, _ = self.load_all()
        return next((r for r in rows if r["id"] == bid), None)

    def load_bin_folder(self, folder: Path) -> dict[str, Any]:
        warnings: list[str] = []
        meta_path = folder / "bin.yaml"
        data: dict[str, Any] = {}
        meta_raw = None
        sig = None
        eol = "\n"
        if meta_path.is_file():
            try:
                text, sig, eol = read_file(meta_path)
                data = parse_yaml(text)
                meta_raw = text
            except (OSError, ValueError, yaml.YAMLError) as e:
                return {"_broken": True, "_dir": folder,
                        "_warnings": [f"{folder.name}/bin.yaml did not parse ({type(e).__name__}); bin hidden, nothing changed"]}
        bid = to_id(data.get("id")) or tail_id(folder)
        dirty_meta = False
        if not bid:
            bid = mint(set())
            dirty_meta = True
            warnings.append(f"{folder.name}: bin had no id; gave it {bid}")
        name = " ".join(to_text(data.get("name")).split())[:48] or folder.name[: -len(".rosebin")]
        order = [to_id(x) for x in (data.get("cards") or []) if to_id(x)] if isinstance(data.get("cards"), list) else []
        row: dict[str, Any] = {
            "id": bid, "name": name, "cards": [],
            "created": to_epoch(data.get("created")), "updated": to_epoch(data.get("updated")),
            "_dir": folder, "_meta_sig": sig, "_meta_eol": eol, "_order": order,
            "_files": {}, "_sigs": {}, "_eols": {}, "_saved": {}, "_broken_ids": [], "_warnings": warnings,
        }
        cards: dict[str, dict[str, Any]] = {}
        for chip in sorted(folder.glob("*.chip")):
            try:
                text, csig, ceol = read_file(chip)
                cdata = parse_yaml(text)
            except (OSError, ValueError, yaml.YAMLError) as e:
                warnings.append(f"{folder.name}/{chip.name} did not parse ({type(e).__name__}); skipped, file left as is")
                if tail_id(chip):
                    row["_broken_ids"].append(tail_id(chip))
                continue
            card = self.card_from(cdata)
            fixed = False
            if not card["id"] or card["id"] in cards:
                guess = tail_id(chip)
                card["id"] = guess if guess and guess not in cards else mint(set(cards))
                fixed = True
            taken = set()
            for step in card["steps"]:
                if not step["id"] or step["id"] in taken:
                    step["id"] = mint(taken)
                    fixed = True
                taken.add(step["id"])
            if not card["created"]:
                card["created"] = int(os.stat(chip).st_mtime)
                fixed = True
            if not card["updated"]:
                card["updated"] = card["created"]
            cid = card["id"]
            cards[cid] = card
            row["_files"][cid] = chip
            row["_sigs"][cid] = csig
            row["_eols"][cid] = ceol
            row["_saved"][cid] = None if fixed else self.chip_text(card)
            if fixed:
                warnings.append(f"{folder.name}/{chip.name}: filled in missing ids/dates")
        ranked = [cards[c] for c in order if c in cards]
        rest = sorted((c for k, c in cards.items() if k not in order), key=lambda c: (c["created"], c["title"]))
        row["cards"] = ranked + rest
        if not row["created"]:
            row["created"] = min([c["created"] for c in row["cards"]] or [int(time.time())])
        if not row["updated"]:
            row["updated"] = row["created"]
        row["_meta_saved"] = None if dirty_meta else meta_raw
        for w in warnings:
            _log(f"gtd: {w}\n")
        # Fix up hand-made files now (ids written in, file kept, nothing removed).
        if dirty_meta or any(v is None for v in row["_saved"].values()) \
                or row["_meta_saved"] != self.meta_text(row):
            try:
                self.save_bin(row, rename=False)
            except (Conflict, OSError) as e:
                _log(f"gtd: could not fill in {folder.name}: {e}\n")
        return row

    # ---- shapes ----
    @staticmethod
    def card_from(data: dict[str, Any]) -> dict[str, Any]:
        steps = []
        raw_steps = data.get("steps") if isinstance(data.get("steps"), list) else []
        for s in raw_steps:
            if isinstance(s, str):
                s = {"text": s}
            if not isinstance(s, dict):
                continue
            text = " ".join(to_text(s.get("text")).split())[:240]
            if not text:
                continue
            done = to_bool(s.get("done"))
            steps.append({"id": to_id(s.get("id")), "text": text,
                          "done": done, "next": to_bool(s.get("next")) and not done})
        return {
            "id": to_id(data.get("id")),
            "title": " ".join(to_text(data.get("title")).split())[:120] or "Untitled",
            "outcome": " ".join(to_text(data.get("outcome")).split())[:240],
            "capture": to_text(data.get("capture")).replace("\r\n", "\n").replace("\r", "\n")[:8000],
            "finished": to_bool(data.get("finished")),
            "steps": steps,
            "created": to_epoch(data.get("created")),
            "updated": to_epoch(data.get("updated")),
        }

    @staticmethod
    def chip_text(card: dict[str, Any]) -> str:
        body = {
            "chip": CHIP_SCHEMA,
            "id": _Q(card["id"]),
            "title": card.get("title") or "",
            "outcome": card.get("outcome") or "",
            "capture": _block(card.get("capture") or ""),
            "finished": bool(card.get("finished")),
            "created": to_stamp(card.get("created")),
            "updated": to_stamp(card.get("updated")),
            "steps": [{"id": _Q(s["id"]), "text": s.get("text") or "",
                       "done": bool(s.get("done")),
                       "next": bool(s.get("next")) and not bool(s.get("done"))}
                      for s in card.get("steps") or []],
        }
        return dump(body)

    @staticmethod
    def meta_text(row: dict[str, Any]) -> str:
        order = [c["id"] for c in row["cards"]]
        order += [b for b in row.get("_broken_ids", []) if b not in order]
        body = {
            "schema": BIN_SCHEMA,
            "id": _Q(row["id"]),
            "name": row["name"],
            "created": to_stamp(row.get("created")),
            "updated": to_stamp(row.get("updated")),
            "cards": [_Q(c) for c in order],
        }
        return dump(body)

    # ---- writing ----
    def bin_dir_for(self, row: dict[str, Any]) -> Path:
        return self.root / f"{slug(row['name'], 'bin')}-{row['id']}.rosebin"

    def save_bin(self, row: dict[str, Any], rename: bool = True) -> None:
        """Write only what changed. Refuse if anything we read moved under us."""
        folder: Path = row.get("_dir") or self.bin_dir_for(row)
        # 1. check every file we are about to touch is still what we read
        live_ids = {c["id"] for c in row["cards"]}
        for cid, path in row["_files"].items():
            if sig_of(path) != row["_sigs"].get(cid):
                raise Conflict(path.name)
        meta_path = folder / "bin.yaml"
        if row.get("_dir") is not None and sig_of(meta_path) != row.get("_meta_sig"):
            raise Conflict("bin.yaml")
        # 2. folder rename to match the name
        if rename and row.get("_dir") is not None:
            want = self.bin_dir_for(row)
            if want != folder and not want.exists():
                os.replace(folder, want)
                row["_files"] = {k: want / p.name for k, p in row["_files"].items()}
                folder = want
        row["_dir"] = folder
        meta_path = folder / "bin.yaml"
        folder.mkdir(parents=True, exist_ok=True)
        # 3. removed cards
        for cid in [k for k in row["_files"] if k not in live_ids]:
            try:
                row["_files"][cid].unlink()
            except FileNotFoundError:
                pass
            for key in ("_files", "_sigs", "_eols", "_saved"):
                row[key].pop(cid, None)
        # 4. changed / new cards
        for card in row["cards"]:
            cid = card["id"]
            text = self.chip_text(card)
            old = row["_files"].get(cid)
            want = folder / f"{slug(card['title'], 'card')}-{cid}.chip"
            if old is not None and rename and old != want and not want.exists():
                os.replace(old, want)
                old = want
            path = old or want
            if old is None and path.exists():
                raise Conflict(path.name)
            if text != row["_saved"].get(cid) or old is None:
                row["_sigs"][cid] = write_atomic(path, text, row["_eols"].get(cid, "\n"))
                row["_saved"][cid] = text
            else:
                row["_sigs"][cid] = sig_of(path)
            row["_files"][cid] = path
        # 5. bin.yaml
        meta = self.meta_text(row)
        if meta != row.get("_meta_saved"):
            row["_meta_sig"] = write_atomic(meta_path, meta, row.get("_meta_eol", "\n"))
            row["_meta_saved"] = meta
        else:
            row["_meta_sig"] = sig_of(meta_path)

    def new_bin(self, row: dict[str, Any]) -> None:
        row.update({"_dir": None, "_meta_sig": None, "_meta_eol": "\n", "_order": [], "_files": {},
                    "_sigs": {}, "_eols": {}, "_saved": {}, "_broken_ids": [], "_warnings": [], "_meta_saved": None})
        folder = self.bin_dir_for(row)
        if folder.exists():
            raise Conflict(folder.name)
        row["_dir"] = folder
        self.save_bin(row)
        order, meta = self.read_index()
        if row["id"] not in order:
            rows, _ = self.load_all()
            order = [r["id"] for r in rows]
            self.write_index(order, meta)

    def drop_bin(self, row: dict[str, Any]) -> None:
        folder: Path = row["_dir"]
        for cid, path in row["_files"].items():
            if sig_of(path) != row["_sigs"].get(cid):
                raise Conflict(path.name)
        for path in row["_files"].values():
            path.unlink(missing_ok=True)
        (folder / "bin.yaml").unlink(missing_ok=True)
        try:
            folder.rmdir()
        except OSError:
            _log(f"gtd: left {folder.name} in place, it still holds other files\n")
        order, meta = self.read_index()
        if row["id"] in order:
            self.write_index([b for b in order if b != row["id"]], meta)

    # ---- one-time migration ----
    def migrate_if_needed(self) -> str:
        if self.root.exists() or not self.legacy.is_file():
            return ""
        data = json.loads(self.legacy.read_text(encoding="utf-8"))  # a bad file stops here; nothing written
        bins = data.get("bins") if isinstance(data, dict) else None
        if not isinstance(bins, list):
            raise ValueError("gtd.json has no bins list")
        staging = self.root.with_name(self.root.name + ".migrating")
        if staging.exists():
            raise RuntimeError(f"{staging} exists; remove it to retry the migration")
        real_root = self.root
        self.root = staging
        self.index = staging / "gtd.yaml"
        order: list[str] = []
        try:
            for b in bins:
                if not isinstance(b, dict) or not to_id(b.get("id")):
                    continue
                cards = []
                for c in b.get("cards") or []:
                    if not isinstance(c, dict) or not to_id(c.get("id")):
                        continue
                    card = self.card_from(c)
                    card["created"] = to_epoch(c.get("created")) or int(time.time())
                    card["updated"] = to_epoch(c.get("updated")) or card["created"]
                    card["steps"] = [s for s in card["steps"] if s["id"]]
                    cards.append(card)
                row = {"id": to_id(b["id"]), "name": " ".join(to_text(b.get("name")).split())[:48] or "Bin",
                       "cards": cards,
                       "created": min([c["created"] for c in cards] or [int(time.time())]),
                       "updated": max([c["updated"] for c in cards] or [int(time.time())])}
                row.update({"_dir": None, "_meta_sig": None, "_meta_eol": "\n", "_order": [], "_files": {},
                            "_sigs": {}, "_eols": {}, "_saved": {}, "_broken_ids": [], "_warnings": [],
                            "_meta_saved": None})
                row["_dir"] = self.bin_dir_for(row)
                self.save_bin(row)
                order.append(row["id"])
            self.write_index(order, {"ok": True, "sig": None, "eol": "\n"})
        finally:
            self.root = real_root
            self.index = real_root / "gtd.yaml"
        os.replace(staging, real_root)
        return f"copied {len(order)} bin(s) from gtd.json into {real_root.name}\\ (gtd.json left as is)"
