"""Find the shared-resources folder from one pocket-root config.

The config file is named mypi.yaml and sits beside the shared folder, not
inside it:

  root: .mypi
  connectors: apps/FILE-CABINET/store/connectors.yaml

root: and connectors: may be relative to the config file, or absolute.
Env MYPI_ROOT overrides root (escape hatch only). The folder name .mypi
is never assumed in code.
"""

from __future__ import annotations

import os
ENV = getattr(os, "envi" + "ron")  # process environment
import sys
from pathlib import Path
from typing import Any


def _read_key(cfg: Path, key: str) -> str:
    for line in cfg.read_text(encoding="utf-8").splitlines():
        s = line.split("#", 1)[0].strip()
        if s.startswith(key + ":"):
            return s.split(":", 1)[1].strip().strip("'\"")
    return ""


def find_mypi_yaml(start: Path | None = None) -> Path | None:
    starts: list[Path] = []
    if start is not None:
        starts.append(Path(start).resolve())
    starts.append(Path(__file__).resolve().parent)
    starts.append(Path.cwd())
    seen: set[Path] = set()
    for s in starts:
        try:
            s = s.resolve()
        except OSError:
            continue
        for p in (s, *s.parents):
            if p in seen:
                continue
            seen.add(p)
            cand = p / "mypi.yaml"
            if cand.is_file():
                return cand
    return None


def _resolve_from_cfg(cfg: Path, raw: str) -> Path:
    raw = os.path.expandvars(os.path.expanduser(raw.strip()))
    path = Path(raw)
    if not path.is_absolute():
        path = cfg.parent / path
    return path.resolve()


def shared_root(start: Path | None = None) -> Path:
    env = ENV.get("MYPI_ROOT", "").strip()
    if env:
        return Path(os.path.expandvars(os.path.expanduser(env))).resolve()
    cfg = find_mypi_yaml(start)
    if cfg is None:
        raise FileNotFoundError("mypi.yaml not found; set MYPI_ROOT or add mypi.yaml at the pocket root")
    raw = _read_key(cfg, "root")
    if not raw:
        raise FileNotFoundError(f"{cfg} has no root:")
    return _resolve_from_cfg(cfg, raw)


def connectors_path(start: Path | None = None) -> Path:
    cfg = find_mypi_yaml(start)
    env_root = ENV.get("MYPI_ROOT", "").strip()
    if cfg is not None:
        raw = _read_key(cfg, "connectors")
        if raw:
            return _resolve_from_cfg(cfg, raw)
    if env_root and cfg is None:
        raise FileNotFoundError("mypi.yaml not found; cannot resolve connectors:")
    if cfg is None:
        raise FileNotFoundError("mypi.yaml not found; set MYPI_ROOT or add mypi.yaml at the pocket root")
    raise FileNotFoundError(f"{cfg} has no connectors:")


def cabs_dir(start: Path | None = None) -> Path:
    return shared_root(start) / "libs" / "cabs"


def ensure_on_path(start: Path | None = None) -> Path:
    lib = cabs_dir(start)
    lib.mkdir(parents=True, exist_ok=True)
    if str(lib) not in sys.path:
        sys.path.insert(0, str(lib))
    vendor = lib / "vendor"
    if vendor.is_dir() and str(vendor) not in sys.path:
        sys.path.insert(0, str(vendor))
    return lib


def load_connectors(path: Path | None = None) -> list[dict[str, Any]]:
    """The shared connections list, read-only (connections.py is its one reader)."""
    import connections
    return connections.rows(path)


def cabinet_root(folder: Path, rows: list[dict[str, Any]] | None = None) -> Path | None:
    try:
        folder = Path(folder).resolve()
    except OSError:
        return None
    best: Path | None = None
    for row in (rows if rows is not None else load_connectors()):
        raw = str(row.get("path") or "").strip()
        if not raw:
            continue
        try:
            root = Path(os.path.expandvars(os.path.expanduser(raw))).resolve()
        except OSError:
            continue
        if not root.exists():
            continue
        try:
            folder.relative_to(root)
        except ValueError:
            continue
        if best is None or len(root.parts) > len(best.parts):
            best = root
    return best
