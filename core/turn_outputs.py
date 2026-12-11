"""
Blob Assistant — Files an agent turn produced (renders, generated images, videos, exports …).

After a turn the project folder is scanned for media files written during the turn, and paths mentioned in the
tool output / the reply are checked too (for files saved outside the project). The result is stored with the
reply as `outputs`, so the chat shows them and the Media panel lists them under Output.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

KINDS: dict[str, set[str]] = {
    "image": {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg", ".exr", ".tif", ".tiff"},
    "video": {".mp4", ".webm", ".mov", ".mkv", ".avi", ".gif"},
    "audio": {".mp3", ".wav", ".ogg", ".flac", ".m4a"},
    "model": {".glb", ".gltf", ".fbx", ".obj", ".stl", ".usd", ".usdz", ".ply", ".blend"},
    "document": {".pdf", ".docx", ".xlsx", ".pptx", ".csv"},
    "archive": {".zip", ".7z", ".tar", ".gz", ".tgz", ".rar"},
}
MEDIA_EXT = set().union(*KINDS.values())
SKIP_DIRS = {
    ".git", "node_modules", ".venv", "venv", "env", "__pycache__", ".next", "dist", "build", "target", ".cache",
    ".pytest_cache", ".mypy_cache", ".idea", ".vscode", "site-packages",
}
_EXT_RE = "|".join(sorted((e.lstrip(".") for e in MEDIA_EXT), key=len, reverse=True))
_PATH_RES = [
    re.compile(rf"(?<![\w.~/-])((?:~|/)[^\s'\"`<>|*?]*?\.(?:{_EXT_RE}))(?![\w])", re.I),
    re.compile(rf"(?<![\w])([A-Za-z]:[\\/][^\s'\"`<>|*?]*?\.(?:{_EXT_RE}))(?![\w])", re.I),
    re.compile(rf"(?<![\w./\\:~-])((?:[\w.-]+[\\/])*[\w.-]+\.(?:{_EXT_RE}))(?![\w])", re.I),
]


def kind_of(path: str | Path) -> str:
    ext = Path(str(path)).suffix.lower()
    for kind, exts in KINDS.items():
        if ext in exts:
            return kind
    return "file"


def _scan_dir(root: Path, since: float, limit_entries: int = 20000) -> list[Path]:
    out: list[Path] = []
    seen = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
        for fn in filenames:
            seen += 1
            if seen > limit_entries:
                return out
            if Path(fn).suffix.lower() not in MEDIA_EXT:
                continue
            p = Path(dirpath) / fn
            try:
                if p.stat().st_mtime >= since:
                    out.append(p)
            except OSError:
                continue
    return out


def _paths_in_text(text: str, workspace: Path | None) -> list[Path]:
    found: list[Path] = []
    for rx in _PATH_RES:
        for m in rx.finditer(text or ""):
            raw = m.group(1).strip().rstrip(".,;:)")
            p = Path(raw).expanduser()
            if not p.is_absolute():
                if workspace is None:
                    continue
                p = workspace / raw
            found.append(p)
    return found


def collect(
    workspace_dir: str | None,
    since_ts: float,
    texts: list[str] | None = None,
    *,
    exclude: set[str] | None = None,
    limit: int = 24,
) -> list[dict[str, Any]]:
    """Media files created or changed since `since_ts` (newest first)."""
    since = float(since_ts) - 2.0
    ws = Path(workspace_dir).expanduser() if workspace_dir else None
    cands: list[Path] = []
    if ws is not None and ws.is_dir():
        cands += _scan_dir(ws, since)
    for t in texts or []:
        cands += _paths_in_text(t, ws if (ws is not None and ws.is_dir()) else None)
    items: dict[str, dict[str, Any]] = {}
    for p in cands:
        try:
            rp = p.resolve()
            st = rp.stat()
        except OSError:
            continue
        key = str(rp)
        if key in items or (exclude and key in exclude) or not rp.is_file():
            continue
        if rp.suffix.lower() not in MEDIA_EXT or st.st_mtime < since or st.st_size == 0:
            continue
        items[key] = {"path": key, "name": rp.name, "kind": kind_of(rp), "size": st.st_size, "mtime": st.st_mtime}
    return sorted(items.values(), key=lambda x: x["mtime"], reverse=True)[:limit]
