"""
Blob Assistant — Offline Blender Python API documentation search (`blender_api_docs`).

Local models often know an older Blender API (e.g. `Action.fcurves`, removed in Blender 5 in favour of
layered actions / channelbags). This tool searches the official API reference (RST files shipped with the
Blender MCP package) so the agent can check real class members and operator signatures before writing code.

Docs location: `capabilities.blender_api_docs_dir` in config, otherwise auto-detected.
"""

from __future__ import annotations

import glob
import os
import re
from functools import lru_cache
from pathlib import Path

from capabilities.registry import ToolContext, tool
from config.settings import settings

_CANDIDATE_GLOBS = [
    "~/.local/share/uv/tools/blender-mcp/lib/python3*/site-packages/blmcp/data/api",
    "~/.config/Claude/Claude Extensions/*/blmcp/data/api",
    "~/.local/lib/python3*/site-packages/blmcp/data/api",
]


@lru_cache(maxsize=1)
def _docs_dir() -> Path | None:
    cfg = str(settings.get("capabilities.blender_api_docs_dir", "") or "").strip()
    if cfg and Path(cfg).expanduser().is_dir():
        return Path(cfg).expanduser()
    for pat in _CANDIDATE_GLOBS:
        for hit in sorted(glob.glob(os.path.expanduser(pat)), reverse=True):
            if Path(hit).is_dir():
                return Path(hit)
    return None


@lru_cache(maxsize=1)
def _doc_index() -> list[tuple[Path, str, str]]:
    """(path, lowercase stem, lowercase text) for every API page — loaded once (~16 MB)."""
    d = _docs_dir()
    if not d:
        return []
    out: list[tuple[Path, str, str]] = []
    for f in sorted(d.glob("*.rst")):
        try:
            out.append((f, f.stem.lower(), f.read_text(encoding="utf-8", errors="replace").lower()))
        except Exception:
            continue
    return out


def _version_line(d: Path) -> str:
    idx = d / "index.rst"
    try:
        for ln in idx.read_text(encoding="utf-8", errors="replace").splitlines()[:20]:
            if "Python API" in ln:
                return ln.strip()
    except Exception:
        pass
    return ""


def _snippets(text: str, weights: dict[str, float], max_chars: int) -> str:
    """Pick the passages that contain the rarest (most specific) query words."""
    lines = text.splitlines()
    scored: list[tuple[float, int]] = []
    for i, ln in enumerate(lines):
        low = ln.lower()
        sc = sum(w for word, w in weights.items() if word in low)
        if sc > 0:
            scored.append((sc, i))
    scored.sort(key=lambda x: (-x[0], x[1]))
    windows: list[tuple[int, int]] = []
    for _, i in scored[:12]:
        a, b = max(0, i - 2), min(len(lines), i + 7)
        if any(not (b <= wa or a >= wb) for wa, wb in windows):
            continue
        windows.append((a, b))
        if len(windows) >= 5:
            break
    out: list[str] = []
    used = 0
    for a, b in windows:
        chunk = "\n".join(lines[a:b]).strip()
        if used + len(chunk) > max_chars:
            break
        out.append(chunk)
        used += len(chunk)
    return "\n…\n".join(out)


@tool(
    name="blender_api_docs",
    description=(
        "Search the official Blender Python API reference (offline, matches the installed Blender 5.x). Use it BEFORE "
        "writing bpy code you are not sure about, and whenever bpy raises AttributeError/TypeError (APIs changed in "
        "Blender 4/5, e.g. Action.fcurves → action layers/channelbags). Query with class, attribute or operator names, "
        "e.g. 'Action fcurves channelbag', 'bpy.ops.object.modifier_apply', 'keyframe_insert'."
    ),
    group="blender",
    risk="safe",
    timeout=30,
    parameters={
        "query": {"type": "string", "description": "Class/attribute/operator names or keywords", "required": True},
        "max_results": {"type": "integer", "description": "How many doc pages to return (default 3)"},
    },
    keywords=["blender", "bpy", "api", "docs", "documentation", "dokümantasyon", "fcurves", "operator"],
)
def blender_api_docs(query: str, max_results: int = 3, ctx: ToolContext | None = None) -> str:
    import math

    d = _docs_dir()
    index = _doc_index()
    if not d or not index:
        return (
            "❌ Blender API docs not found on this machine. Set `capabilities.blender_api_docs_dir` in config, "
            "or inspect live with blender_exec_python (e.g. print(dir(bpy.types.Action)))."
        )
    raw_words = [w for w in re.split(r"[^A-Za-z0-9_.]+", query or "") if len(w) >= 3]
    word_set: set[str] = set()
    for rw in raw_words:
        for part in [rw, *rw.split(".")]:
            if len(part) >= 3 and part.lower() not in ("bpy", "types", "ops"):
                word_set.add(part.lower())
    words = sorted(word_set)
    if not words:
        return "❌ Give at least one class, attribute or operator name to search for."
    budget = int(getattr(ctx, "output_budget_chars", 0) or 0) or 12000
    budget = max(3000, min(budget - 500, 14000))

    n_docs = len(index)
    df = {w: sum(1 for _, _, body_low in index if w in body_low) for w in words}
    idf = {w: math.log((n_docs + 1) / (1 + df[w])) + 0.1 for w in words}
    scored: list[tuple[float, Path]] = []
    for f, stem, body_low in index:
        score = 0.0
        for w in words:
            name_hit = 30 if (stem == w or stem.endswith("." + w)) else (8 if w in stem else 0)
            cnt = min(body_low.count(w), 10)
            score += idf[w] * (name_hit + cnt)
        if score > 0:
            scored.append((score, f))
    if not scored:
        return f"No matches for '{query}' in the Blender API docs ({d})."
    scored.sort(key=lambda x: x[0], reverse=True)
    top = scored[: max(1, min(6, int(max_results or 3)))]
    per_page = budget // len(top)
    parts = [f"📘 Blender API docs ({_version_line(d) or d.name}) — top matches for '{query}':"]
    for _, f in top:
        text = f.read_text(encoding="utf-8", errors="replace")
        parts.append(f"\n=== {f.stem} ===\n{_snippets(text, idf, per_page)}")
    others = ", ".join(f.stem for _, f in scored[len(top) : len(top) + 8])
    if others:
        parts.append(f"\nOther related pages: {others}")
    return "\n".join(parts)
