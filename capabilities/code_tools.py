"""
Blob Assistant — Full Software-Engineering Agent Toolset (Claude Code / Antigravity Grade).

Provides atomic multi-hunk editing, globbing, regex code grep with context, AST/symbol
file outlines, safe file operations, Git inspection, background process/dev-server
management, and 1-call syntax/test verification.
"""

from __future__ import annotations

import ast
import asyncio
from collections import deque
import difflib
import fnmatch
import json
import logging
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import time
from typing import Any
import uuid

from capabilities import sandbox as _sbx
from capabilities.registry import ToolContext, tool
from capabilities.system_tools import (
    _SKIP_BINARY_EXTS,
    _SKIP_SEARCH_DIRS,
    _is_broad_root,
    _is_path_allowed,
    _resolve_path,
)
from config.settings import settings

log = logging.getLogger("my_assistant.code_tools")


# ── Helper: Find closest lines when a patch target fails to match ─────────
def _suggest_near_matches(text: str, target: str, max_suggestions: int = 3) -> str:
    target_lines = [ln.strip() for ln in (target or "").splitlines() if ln.strip()]
    if not target_lines:
        return ""
    needle = target_lines[0]
    src_lines = text.splitlines()
    scored: list[tuple[float, int, str]] = []
    for idx, line in enumerate(src_lines, 1):
        s = line.strip()
        if not s:
            continue
        ratio = difflib.SequenceMatcher(None, needle[:120], s[:120]).ratio()
        if ratio >= 0.48:
            scored.append((ratio, idx, line[:140]))
    scored.sort(key=lambda x: x[0], reverse=True)
    if not scored:
        return ""
    hints = [f"  L{ln}: {txt}" for _, ln, txt in scored[:max_suggestions]]
    return "\nYakın eşleşen satırlar:\n" + "\n".join(hints)


# ── 1. Atomic Multi-Hunk File Editor ──────────────────────────────────────
@tool(
    name="multi_edit_file",
    description=(
        "Apply several text replacements to ONE file atomically (all succeed or nothing is written) and return a "
        "unified diff. Each edit is {\"target\": exact existing text, \"replacement\": new text, \"replace_all\": false}. "
        "Edits are applied in order, each on the result of the previous one. Every `target` must be unique unless "
        "replace_all is true. Copy targets from the current file without read_file line-number prefixes. "
        "The file is syntax-checked after writing."
    ),
    group="files",
    risk="moderate",
    parameters={
        "path": {"type": "string", "description": "File to edit", "required": True},
        "edits": {
            "type": "array",
            "description": "List of edits: [{\"target\": \"old text\", \"replacement\": \"new text\", \"replace_all\": false}]",
            "items": {
                "type": "object",
                "properties": {
                    "target": {"type": "string"},
                    "replacement": {"type": "string"},
                    "replace_all": {"type": "boolean"},
                },
                "required": ["target", "replacement"],
            },
            "required": True,
        },
        "dry_run": {"type": "boolean", "description": "If true, only return the diff preview without writing"},
    },
    keywords=["düzenle", "edit", "multi", "patch", "değiştir", "refactor", "kod", "fix"],
)
def multi_edit_file(
    path: str,
    edits: list[dict[str, Any]],
    dry_run: bool = False,
    ctx: ToolContext | None = None,
) -> str:
    from capabilities.edit_support import locate_edit_target, quick_syntax_check

    p = _resolve_path(path)
    if not _is_path_allowed(p, ctx.workspace_dir if ctx else ""):
        return f"🚫 Path is outside the allowed roots: {p}"
    if not p.exists() or not p.is_file():
        return f"❌ File not found: {p}"
    if isinstance(edits, dict):
        edits = [edits]
    if not isinstance(edits, list) or not edits:
        return "❌ `edits` must be a non-empty list of {\"target\", \"replacement\"} objects."

    original = p.read_text(encoding="utf-8")
    working = original
    applied_counts: list[str] = []
    fuzzy_notes: list[str] = []

    for i, item in enumerate(edits, 1):
        if not isinstance(item, dict):
            return f"❌ Edit #{i} is invalid: each edit must be an object with `target` and `replacement`."
        target = item.get("target", item.get("old_string", item.get("old_text")))
        replacement = item.get("replacement", item.get("new_string", item.get("new_text")))
        if target is None or replacement is None:
            return f"❌ Edit #{i} is invalid: it needs `target` and `replacement` (nothing was written)."
        target, replacement = str(target), str(replacement)
        replace_all = str(item.get("replace_all", False)).strip().lower() in ("true", "1", "yes")
        if not target:
            return f"❌ Edit #{i}: `target` must not be empty (nothing was written)."
        if replace_all:
            occ = working.count(target)
            if occ == 0:
                near = _suggest_near_matches(working, target)
                return (
                    f"❌ Edit #{i}/{len(edits)} failed — `target` not found in `{p.name}` "
                    f"(nothing was written to disk).{near}"
                )
            working = working.replace(target, replacement)
            applied_counts.append(f"#{i} ({occ}x)")
            continue
        loc = locate_edit_target(working, target, replacement)
        if loc["status"] == "not_found":
            near = _suggest_near_matches(working, target)
            return (
                f"❌ Edit #{i}/{len(edits)} failed — `target` not found in `{p.name}` "
                f"(nothing was written to disk).{near}"
            )
        if loc["status"] == "ambiguous":
            lines = ", ".join(f"L{n}" for n in loc.get("lines", []))
            return (
                f"❌ Edit #{i}/{len(edits)} failed — `target` matches several places in `{p.name}` ({lines}). "
                "Add more context lines or set replace_all=true (nothing was written to disk)."
            )
        working = working[: loc["start"]] + loc["replacement"] + working[loc["end"] :]
        applied_counts.append(f"#{i}")
        if loc["strategy"] != "exact":
            fuzzy_notes.append(f"#{i}:{loc['strategy']}")

    diff_lines = list(
        difflib.unified_diff(
            original.splitlines(),
            working.splitlines(),
            fromfile=f"a/{p.name}",
            tofile=f"b/{p.name}",
            lineterm="",
            n=2,
        )
    )
    diff_preview = "\n".join(diff_lines[:140])
    if len(diff_lines) > 140:
        diff_preview += f"\n... (+{len(diff_lines) - 140} more diff lines)"

    if not dry_run:
        p.write_text(working, encoding="utf-8")

    mode_lbl = "DRY-RUN (not written)" if dry_run else "Updated"
    fuzzy = f" | tolerant matches: {', '.join(fuzzy_notes)} — verify the diff" if fuzzy_notes else ""
    out = (
        f"✅ {mode_lbl}: {p} | Hunks: {', '.join(applied_counts)}{fuzzy}\n"
        f"```diff\n{diff_preview or '(no changes)'}\n```"
    )
    if not dry_run:
        check = quick_syntax_check(p)
        if check:
            out += f"\n{check}"
    return out


# ── 2. Fast Glob File Finder ──────────────────────────────────────────────
@tool(
    name="glob_files",
    description=(
        "Find files by name with a glob pattern (`**/*.py`, `src/**/*.ts`, `*test*`). Fast; skips node_modules, .git, "
        "venvs and build folders. Use it to discover project structure before reading files."
    ),
    group="files",
    parameters={
        "root": {"type": "string", "description": "Folder to search (default: active project folder)", "required": False},
        "pattern": {"type": "string", "description": "Glob pattern, e.g. '**/*.py', '*.js', '*test*'", "required": True},
        "max_results": {"type": "integer", "description": "Max results (default 120)"},
    },
    keywords=["glob", "dosya bul", "find", "listele", "uzantı", "proje"],
)
def glob_files(
    pattern: str,
    root: str = "",
    max_results: int = 120,
    ctx: ToolContext | None = None,
) -> str:
    base_str = (root or "").strip() or (ctx.workspace_dir if ctx and ctx.workspace_dir else ".")
    base = _resolve_path(base_str)
    if not base.exists() or not base.is_dir():
        return f"❌ Klasör bulunamadı: {base}"

    pat = (pattern or "*").strip()
    pat_norm = pat.lstrip("./")
    has_slash = "/" in pat_norm
    limit = max(1, min(300, int(max_results or 120)))
    depth_limit = 5 if _is_broad_root(base) else 12
    deadline = time.monotonic() + 6.0
    allow_hidden = base.name.startswith(".") or pat_norm.startswith(".")

    matches: list[tuple[float, str, int]] = []
    queue: deque[tuple[Path, int]] = deque([(base, 0)])
    timed_out = False
    scanned = 0

    while queue and len(matches) < limit:
        if time.monotonic() >= deadline:
            timed_out = True
            break
        cur, depth = queue.popleft()
        try:
            with os.scandir(cur) as it:
                subdirs: list[Path] = []
                for entry in it:
                    scanned += 1
                    if (scanned & 63) == 0 and time.monotonic() >= deadline:
                        timed_out = True
                        break
                    name = entry.name
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if depth < depth_limit:
                                if name in _SKIP_SEARCH_DIRS:
                                    continue
                                if name.startswith(".") and not allow_hidden and name != ".github":
                                    continue
                                subdirs.append(Path(entry.path))
                            continue
                        if not entry.is_file(follow_symlinks=False):
                            continue
                    except OSError:
                        continue

                    rel = os.path.relpath(entry.path, base).replace(os.sep, "/")
                    matched = False
                    if has_slash:
                        if fnmatch.fnmatch(rel, pat_norm) or (
                            pat_norm.startswith("**/") and fnmatch.fnmatch(rel, pat_norm[3:])
                        ):
                            matched = True
                    else:
                        if fnmatch.fnmatch(name, pat_norm) or fnmatch.fnmatch(name.lower(), pat_norm.lower()):
                            matched = True

                    if matched:
                        try:
                            st = entry.stat(follow_symlinks=False)
                            matches.append((st.st_mtime, rel, st.st_size))
                        except OSError:
                            matches.append((0.0, rel, 0))
                        if len(matches) >= limit:
                            break
                if timed_out or len(matches) >= limit:
                    break
                subdirs.sort(key=lambda d: d.name.lower())
                for sd in subdirs:
                    queue.append((sd, depth + 1))
        except OSError:
            continue

    if not matches:
        note = " (süre doldu — daha dar klasör belirt)" if timed_out else ""
        return f"Eşleşen dosya yok: `{pattern}` (kök: `{base}`){note}"

    matches.sort(key=lambda x: x[1])
    lines = [f"🗂️ Glob `{pattern}` in `{base}` ({len(matches)} dosya):"]
    for _, rel, sz in matches:
        human = f"{sz / 1024:.1f} KB" if sz >= 1024 else f"{sz} B"
        lines.append(f"  {rel} ({human})")
    if timed_out:
        lines.append("⏱️ Tarama bütçesi (6s) doldu; kısmi sonuçlar listelendi.")
    return "\n".join(lines)


# ── 3. Regex Code Grep with Context Lines & Glob Filter ───────────────────
@tool(
    name="grep_code",
    description=(
        "Search file contents with a regex or plain text and get `file:line` matches with surrounding lines. "
        "Use it to locate functions, symbols, error messages or settings before reading/editing. Filter by file type "
        "with include_glob ('*.py' or '*.js,*.html')."
    ),
    group="files",
    parameters={
        "pattern": {"type": "string", "description": "Regex (default) or plain text to search for", "required": True},
        "root": {"type": "string", "description": "Folder or single file to search (default: active project folder)", "required": False},
        "include_glob": {"type": "string", "description": "Optional file filter, e.g. '*.py' or '*.js,*.html'"},
        "regex": {"type": "boolean", "description": "Treat pattern as regex (default true)"},
        "case_sensitive": {"type": "boolean", "description": "Case-sensitive search (default false)"},
        "context_lines": {"type": "integer", "description": "Lines of context around each match (0-4, default 1)"},
        "max_results": {"type": "integer", "description": "Max matches (default 50)"},
    },
    keywords=["grep", "regex", "ara", "kod", "fonksiyon", "sembol", "bul"],
)
def grep_code(
    pattern: str,
    root: str = "",
    include_glob: str = "",
    regex: bool = True,
    case_sensitive: bool = False,
    context_lines: int = 1,
    max_results: int = 50,
    ctx: ToolContext | None = None,
) -> str:
    base_str = (root or "").strip() or (ctx.workspace_dir if ctx and ctx.workspace_dir else ".")
    base = _resolve_path(base_str)
    if not base.exists():
        return f"❌ Yol bulunamadı: {base}"
    if not (pattern or "").strip():
        return "❌ Arama deseni boş olamaz."

    flags = 0 if case_sensitive else re.IGNORECASE
    try:
        rx = re.compile(pattern if regex else re.escape(pattern), flags)
    except re.error as exc:
        return f"❌ Geçersiz regex: {exc}"

    globs = [g.strip() for g in (include_glob or "").split(",") if g.strip()]
    ctx_n = max(0, min(4, int(context_lines or 0)))
    limit = max(1, min(120, int(max_results or 50)))
    deadline = time.monotonic() + 8.0
    max_file_bytes = 512_000

    hits: list[str] = []
    files_checked = 0
    timed_out = False

    def _scan_one_file(fp: Path) -> None:
        nonlocal files_checked
        if fp.suffix.lower() in _SKIP_BINARY_EXTS:
            return
        if globs and not any(fnmatch.fnmatch(fp.name, g) for g in globs):
            return
        try:
            st = fp.stat()
            if st.st_size == 0 or st.st_size > max_file_bytes:
                return
            raw = fp.read_bytes()
            if b"\x00" in raw[:512]:
                return
            text = raw.decode("utf-8", errors="ignore")
        except OSError:
            return
        files_checked += 1
        if not rx.search(text):
            return
        src_lines = text.splitlines()
        rel = str(fp.relative_to(base)) if base.is_dir() else fp.name
        for idx, ln in enumerate(src_lines):
            if rx.search(ln):
                if ctx_n > 0:
                    s = max(0, idx - ctx_n)
                    e = min(len(src_lines), idx + ctx_n + 1)
                    blk = [f"--- {rel}:{idx + 1} ---"]
                    for j in range(s, e):
                        mark = ">" if j == idx else " "
                        blk.append(f"{mark}{j + 1:4d}: {src_lines[j][:160]}")
                    hits.append("\n".join(blk))
                else:
                    hits.append(f"{rel}:{idx + 1}: {ln.strip()[:160]}")
                if len(hits) >= limit:
                    return

    if base.is_file():
        _scan_one_file(base)
    else:
        depth_limit = 5 if _is_broad_root(base) else 12
        allow_hidden = base.name.startswith(".")
        queue: deque[tuple[Path, int]] = deque([(base, 0)])
        while queue and len(hits) < limit:
            if time.monotonic() >= deadline:
                timed_out = True
                break
            cur, depth = queue.popleft()
            try:
                with os.scandir(cur) as it:
                    subdirs: list[Path] = []
                    for entry in it:
                        if (files_checked & 31) == 0 and time.monotonic() >= deadline:
                            timed_out = True
                            break
                        name = entry.name
                        try:
                            if entry.is_symlink():
                                continue
                            if entry.is_dir(follow_symlinks=False):
                                if depth < depth_limit:
                                    if name in _SKIP_SEARCH_DIRS:
                                        continue
                                    if name.startswith(".") and not allow_hidden and name != ".github":
                                        continue
                                    subdirs.append(Path(entry.path))
                                continue
                            if entry.is_file(follow_symlinks=False):
                                _scan_one_file(Path(entry.path))
                                if len(hits) >= limit:
                                    break
                        except OSError:
                            continue
                    if timed_out or len(hits) >= limit:
                        break
                    subdirs.sort(key=lambda d: d.name.lower())
                    for sd in subdirs:
                        queue.append((sd, depth + 1))
            except OSError:
                continue

    if not hits:
        note = " (8s tarama süresi doldu)" if timed_out else ""
        return f"Eşleşme yok: `{pattern}` (kök: `{base}`, {files_checked} dosya tarandı){note}"

    out = f"🔎 Grep `{pattern}` ({len(hits)} eşleşme, {files_checked} dosya):\n" + "\n".join(hits)
    if timed_out:
        out += "\n⏱️ 8s süre bütçesi doldu — kısmi sonuçlar gösterildi."
    return out[:14000]


# ── 4. AST / Symbol File Outline ──────────────────────────────────────────
@tool(
    name="get_file_outline",
    description=(
        "List the classes, functions, methods, endpoints or HTML/CSS/Rust symbols of a code file with their line "
        "numbers. Use it on large files to find the right range, then read only that range with read_file."
    ),
    group="files",
    parameters={
        "path": {"type": "string", "description": "File to outline", "required": True},
    },
    keywords=["outline", "yapı", "sembol", "fonksiyonlar", "sınıflar", "ast", "kod"],
)
def get_file_outline(path: str) -> str:
    p = _resolve_path(path)
    if not p.exists() or not p.is_file():
        return f"❌ Dosya bulunamadı: {p}"
    text = p.read_text(encoding="utf-8", errors="replace")
    total_lines = len(text.splitlines())
    ext = p.suffix.lower()
    items: list[str] = []

    if ext == ".py":
        try:
            tree = ast.parse(text)
            for node in tree.body:
                if isinstance(node, ast.ClassDef):
                    end = getattr(node, "end_lineno", node.lineno)
                    items.append(f"L{node.lineno:4d}-{end:<4d}  class {node.name}")
                    for sub in node.body:
                        if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            send = getattr(sub, "end_lineno", sub.lineno)
                            kind = "async def" if isinstance(sub, ast.AsyncFunctionDef) else "def"
                            args = ", ".join(a.arg for a in sub.args.args[:6])
                            items.append(f"  L{sub.lineno:4d}-{send:<4d}  {kind} {sub.name}({args})")
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    end = getattr(node, "end_lineno", node.lineno)
                    kind = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
                    args = ", ".join(a.arg for a in node.args.args[:6])
                    dec = ""
                    if node.decorator_list:
                        try:
                            dec = f"  [@{ast.unparse(node.decorator_list[0])[:60]}]"
                        except Exception:
                            pass
                    items.append(f"L{node.lineno:4d}-{end:<4d}  {kind} {node.name}({args}){dec}")
        except SyntaxError as exc:
            items.append(f"⚠️ Python SyntaxError L{exc.lineno}: {exc.msg}")
    elif ext in (".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx"):
        rx_js_top = re.compile(
            r"^\s*(?:export\s+)?(?:default\s+)?(async\s+function|function|class|const\s+\w+\s*=\s*(?:async\s+)?\(?[^=]*?=>)\s*([A-Za-z0-9_$]*)"
        )
        rx_js_method = re.compile(
            r"^\s{2,4}(?:(?:async|static|get|set|private|public|protected)\s+)*([A-Za-z_$][A-Za-z0-9_$]*)\s*\([^;{]*\)\s*\{"
        )
        _JS_CTRL = {"if", "for", "while", "switch", "catch", "else", "try", "with", "return", "function"}
        for idx, ln in enumerate(text.splitlines(), 1):
            if rx_js_top.match(ln):
                items.append(f"L{idx:4d}  {ln.strip()[:110]}")
            else:
                mm = rx_js_method.match(ln)
                if mm and mm.group(1) not in _JS_CTRL:
                    items.append(f"  L{idx:4d}  {ln.strip()[:110]}")
    elif ext == ".rs":
        rx_rs = re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(fn|struct|enum|trait|impl|mod)\b")
        for idx, ln in enumerate(text.splitlines(), 1):
            if rx_rs.match(ln):
                items.append(f"L{idx:4d}  {ln.strip()[:110]}")
    elif ext in (".html", ".htm"):
        rx_id = re.compile(r"<(section|div|form|nav|header|aside|main|modal|canvas|table)\b[^>]*\bid=[\"']([^\"']+)[\"']", re.I)
        for idx, ln in enumerate(text.splitlines(), 1):
            for tag, eid in rx_id.findall(ln):
                items.append(f"L{idx:4d}  <{tag} id=\"{eid}\">")
    elif ext == ".css":
        rx_css = re.compile(r"^\s*([.#@][A-Za-z0-9_.\-: ,>+~()\[\]]+)\s*\{")
        for idx, ln in enumerate(text.splitlines(), 1):
            m = rx_css.match(ln)
            if m:
                items.append(f"L{idx:4d}  {m.group(1).strip()[:90]}")
    else:
        rx_hdr = re.compile(r"^(#{1,4}\s+.+|\[\w[^\]]*\])$")
        for idx, ln in enumerate(text.splitlines(), 1):
            if rx_hdr.match(ln.strip()):
                items.append(f"L{idx:4d}  {ln.strip()[:100]}")

    header = f"🧭 Outline `{p}` ({total_lines} satır, {len(items)} sembol):"
    if not items:
        return header + "\n  (sembol bulunamadı — `read_file` ile oku)"
    return header + "\n" + "\n".join(items[:240])


# ── 5. Safe File System Ops (mkdir / move / copy / delete / stat) ─────────
@tool(
    name="file_ops",
    description="Safe file/folder operations: mkdir, move (rename), copy, delete, stat.",
    group="files",
    risk="moderate",
    parameters={
        "action": {"type": "string", "description": "mkdir | move | copy | delete | stat", "required": True},
        "path": {"type": "string", "description": "Source file or folder", "required": True},
        "dest": {"type": "string", "description": "Destination path for move/copy"},
        "recursive": {"type": "boolean", "description": "true to delete/copy a non-empty folder"},
    },
    keywords=["taşı", "kopyala", "sil", "klasör oluştur", "mkdir", "rename", "move", "delete"],
)
def file_ops(
    action: str,
    path: str,
    dest: str = "",
    recursive: bool = False,
    ctx: ToolContext | None = None,
) -> str:
    act = (action or "").strip().lower()
    src = _resolve_path(path)
    ws = ctx.workspace_dir if ctx else ""

    if act == "stat":
        if not src.exists():
            return f"❌ Bulunamadı: {src}"
        st = src.stat()
        kind = "dir" if src.is_dir() else "file"
        extra = ""
        if src.is_file() and st.st_size < 5_000_000:
            try:
                extra = f", {len(src.read_text(encoding='utf-8', errors='ignore').splitlines())} satır"
            except Exception:
                pass
        return f"ℹ️ {src} ({kind}, {st.st_size} B{extra})"

    if not _is_path_allowed(src, ws):
        return f"🚫 İzin verilen kökler dışında: {src}"

    if act == "mkdir":
        src.mkdir(parents=True, exist_ok=True)
        return f"✅ Klasör hazır: {src}"

    if act in ("move", "copy"):
        if not dest.strip():
            return f"❌ `{act}` için `dest` parametresi zorunludur."
        dst = _resolve_path(dest)
        if not _is_path_allowed(dst, ws):
            return f"🚫 Hedef izin verilen kökler dışında: {dst}"
        if not src.exists():
            return f"❌ Kaynak bulunamadı: {src}"
        dst.parent.mkdir(parents=True, exist_ok=True)
        if act == "move":
            shutil.move(str(src), str(dst))
            return f"✅ Taşındı: {src} → {dst}"
        if src.is_dir():
            shutil.copytree(src, dst, dirs_exist_ok=True)
        else:
            shutil.copy2(src, dst)
        return f"✅ Kopyalandı: {src} → {dst}"

    if act == "delete":
        home = Path.home().resolve()
        protected = {Path("/"), home, Path(settings.get("app.data_dir", "~/.my_assistant/data")).expanduser().resolve()}
        protected |= {Path(str(p)).expanduser().resolve() for p in (settings.get("capabilities.allowed_paths", []) or [])}
        if src in protected or len(src.parts) <= 3:
            return f"🚫 Güvenlik koruması: kritik kök dizin silinemez ({src})"
        if not src.exists() and not src.is_symlink():
            return f"❌ Bulunamadı: {src}"
        if src.is_dir() and not src.is_symlink():
            if not recursive:
                try:
                    src.rmdir()
                    return f"✅ Boş klasör silindi: {src}"
                except OSError:
                    return f"❌ Klasör boş değil; silmek için `recursive=true` ver: {src}"
            shutil.rmtree(src)
            return f"✅ Klasör silindi: {src}"
        src.unlink()
        return f"✅ Silindi: {src}"

    return f"❌ Bilinmeyen `file_ops` aksiyonu: {action}"


# ── 6. Dedicated Git Inspection Tool ──────────────────────────────────────
@tool(
    name="git_tool",
    description="Inspect a git repository (read-only): status, diff, diff_staged, log, branch, show, blame.",
    group="shell",
    risk="safe",
    parameters={
        "action": {"type": "string", "description": "status | diff | diff_staged | log | branch | show | blame", "required": True},
        "cwd": {"type": "string", "description": "Repository folder (default: active project folder)"},
        "target": {"type": "string", "description": "Optional file path or commit hash (for diff/show/blame)"},
        "max_entries": {"type": "integer", "description": "Max commits for log (default 15)"},
    },
    keywords=["git", "diff", "commit", "status", "branch", "log", "blame", "değişiklik"],
)
def git_tool(
    action: str,
    cwd: str = "",
    target: str = "",
    max_entries: int = 15,
    ctx: ToolContext | None = None,
) -> str:
    work = _resolve_path(cwd) if cwd.strip() else (
        _resolve_path(ctx.workspace_dir) if ctx and ctx.workspace_dir else Path.cwd()
    )
    if not work.exists():
        return f"❌ Klasör yok: {work}"
    act = (action or "status").strip().lower()
    lim = max(1, min(60, int(max_entries or 15)))

    if act == "status":
        cmd = ["git", "status", "--short", "--branch"]
    elif act == "diff":
        cmd = ["git", "diff", "--stat"] if not target else ["git", "diff", "--", target]
    elif act == "diff_full":
        cmd = ["git", "diff"] + (["--", target] if target else [])
    elif act == "diff_staged":
        cmd = ["git", "diff", "--cached"] + (["--", target] if target else [])
    elif act == "log":
        cmd = ["git", "log", f"-n{lim}", "--oneline", "--decorate"] + (["--", target] if target else [])
    elif act == "branch":
        cmd = ["git", "branch", "-vv"]
    elif act == "show":
        cmd = ["git", "show", "--stat", target or "HEAD"]
    elif act == "blame":
        if not target:
            return "❌ `blame` için `target` dosya yolu gereklidir."
        cmd = ["git", "blame", "-L", "1,120", "--", target]
    elif act == "stash_list":
        cmd = ["git", "stash", "list"]
    else:
        return f"❌ Desteklenmeyen git aksiyonu: {action}"

    try:
        res = _sbx.run_command(cmd, cwd=str(work), timeout=20)
        out = (res.stdout or "").strip()
        err = (res.stderr or "").strip()
        body = out or err or "(çıktı yok)"
        return f"$ {' '.join(cmd)} (cwd={work}, rc={res.returncode})\n{body[:12000]}"
    except Exception as exc:
        return f"❌ Git hatası: {exc}"


# ── 6b. Controlled Git Version-Control Write Operations ───────────────────
@tool(
    name="git_write",
    description=(
        "Git versiyon kontrol yazma işlemlerini güvenli şekilde yürütür: "
        "init, add, commit, switch/checkout (yeni branch oluşturma dahil), stash, stash_pop, restore, fetch, pull, push. "
        "Yıkıcı işlemler (`push --force`, `reset --hard`) güvenlik gereği engellidir."
    ),
    group="shell",
    risk="moderate",
    parameters={
        "action": {
            "type": "string",
            "description": "init | add | commit | switch | checkout | branch_create | stash | stash_pop | restore | fetch | pull | push",
            "required": True,
        },
        "cwd": {"type": "string", "description": "Depo klasörü (boşsa aktif proje dizini)"},
        "target": {"type": "string", "description": "add/restore için dosya(lar), switch/branch_create için branch adı, push/pull için remote/branch"},
        "message": {"type": "string", "description": "commit veya stash açıklaması"},
        "create_branch": {"type": "boolean", "description": "switch/checkout ile yeni branch oluşturmak için True"},
    },
    keywords=["git commit", "git add", "git push", "git pull", "branch", "stash", "versiyon", "kaydet", "checkout"],
)
def git_write(
    action: str,
    cwd: str = "",
    target: str = "",
    message: str = "",
    create_branch: bool = False,
    ctx: ToolContext | None = None,
) -> str:
    from capabilities.secret_vault import secret_vault

    work = _resolve_path(cwd) if cwd.strip() else (
        _resolve_path(ctx.workspace_dir) if ctx and ctx.workspace_dir else Path.cwd()
    )
    if not work.exists():
        return f"❌ Klasör yok: {work}"
    act = (action or "").strip().lower()
    tgt = (target or "").strip()
    msg = (message or "").strip()

    # Block destructive flags inside target
    if any(bad in tgt.split() for bad in ("--force", "-f", "--hard", "--force-with-lease")):
        return "🚫 Güvenlik koruması: yıkıcı git bayrakları (`--force`, `--hard`) `git_write` ile engellidir."

    if act == "init":
        cmd = ["git", "init"]
    elif act == "add":
        if not tgt:
            return "❌ `add` için dosya yolu veya `.` belirt (`target`)."
        cmd = ["git", "add", "--"] + tgt.split()
    elif act == "commit":
        if not msg:
            return "❌ `commit` için açıklayıcı `message` zorunludur."
        cmd = ["git", "commit", "-m", msg]
    elif act == "branch_create":
        if not tgt:
            return "❌ `branch_create` için yeni branch adı (`target`) zorunludur."
        cmd = ["git", "checkout", "-b", tgt]
    elif act in ("switch", "checkout"):
        if not tgt:
            return f"❌ `{act}` için hedef branch adı (`target`) zorunludur."
        cmd = ["git", "checkout", "-b", tgt] if create_branch else ["git", "checkout", tgt]
    elif act == "stash":
        cmd = ["git", "stash", "push", "-m", msg] if msg else ["git", "stash", "push"]
    elif act == "stash_pop":
        cmd = ["git", "stash", "pop"]
    elif act == "restore":
        if not tgt:
            return "❌ `restore` için dosya yolu (`target`) zorunludur."
        cmd = ["git", "restore", "--"] + tgt.split()
    elif act == "fetch":
        cmd = ["git", "fetch"] + (tgt.split() if tgt else ["--all", "--prune"])
    elif act == "pull":
        cmd = ["git", "pull"] + (tgt.split() if tgt else [])
    elif act == "push":
        cmd = ["git", "push"] + (tgt.split() if tgt else [])
    else:
        return f"❌ Bilinmeyen `git_write` aksiyonu: {action}"

    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    sec_env = secret_vault.get_secret_env_map(ctx.db if ctx else None)
    if sec_env:
        env.update(sec_env)

    try:
        res = _sbx.run_command(cmd, cwd=str(work), env=env, timeout=45, db=ctx.db if ctx else None)
        out = secret_vault.redact_secrets((res.stdout or "").strip(), ctx.db if ctx else None)
        err = secret_vault.redact_secrets((res.stderr or "").strip(), ctx.db if ctx else None)
        combined = "\n".join(x for x in (out, err) if x) or "(çıktı yok)"
        status_ico = "✅" if res.returncode == 0 else "❌"
        hint = ""
        if res.returncode != 0 and any(w in combined.lower() for w in ("authentication", "permission denied", "could not read username")):
            hint = "\n💡 Uzak depo kimlik doğrulaması gerekiyor; token/şifre gerekirse `request_secret_input` kullan."
        return f"{status_ico} $ {' '.join(cmd)} (rc={res.returncode})\n{combined[:8000]}{hint}"
    except Exception as exc:
        return f"❌ Git yazma hatası: {exc}"


# ── 7. Background Process / Dev Server Manager ────────────────────────────
_BG_PROCS: dict[str, dict[str, Any]] = {}


def _cleanup_finished_procs() -> None:
    for rec in _BG_PROCS.values():
        proc = rec.get("proc")
        if proc is not None and rec.get("exit_code") is None:
            rc = proc.poll()
            if rc is not None:
                rec["exit_code"] = rc


@tool(
    name="process_manager",
    description=(
        "Run long-lived processes in the background (dev servers, watchers, long builds: `npm run dev`, "
        "`python -m http.server`, `cargo run`) — start, list, read their latest log lines, and stop them. Use this "
        "instead of run_shell for anything that does not finish within ~2 minutes."
    ),
    group="shell",
    risk="moderate",
    parameters={
        "action": {"type": "string", "description": "start | list | logs | stop", "required": True},
        "command": {"type": "string", "description": "Command to start (action=start)"},
        "cwd": {"type": "string", "description": "Working directory (default: active project folder)"},
        "proc_id": {"type": "string", "description": "Process id for logs/stop"},
        "tail_lines": {"type": "integer", "description": "How many last log lines to return (default 80)"},
        "sandbox": {
            "type": "boolean",
            "description": "Run inside the sandbox (default true). false = full access, needs the user's approval.",
        },
    },
    keywords=["server", "sunucu", "dev server", "başlat", "durdur", "process", "arka plan", "log", "port"],
)
async def process_manager(
    action: str,
    command: str = "",
    cwd: str = "",
    proc_id: str = "",
    tail_lines: int = 80,
    sandbox: bool = True,
    ctx: ToolContext | None = None,
) -> str:
    from capabilities.secret_vault import secret_vault

    _cleanup_finished_procs()
    act = (action or "list").strip().lower()

    if act == "list":
        if not _BG_PROCS:
            return "📋 Yönetilen arka plan süreci yok."
        lines = ["📋 Yönetilen Arka Plan Süreçleri:"]
        for pid_k, rec in _BG_PROCS.items():
            rc = rec.get("exit_code")
            st = "🟢 RUNNING" if rc is None else f"⚪ EXITED ({rc})"
            age = int(time.monotonic() - rec["started_mono"])
            lines.append(f"  - `{pid_k}` (PID {rec['pid']}, {st}, {age}s) `{rec['command'][:90]}`")
        return "\n".join(lines)

    if act == "start":
        cmd = (command or "").strip()
        if not cmd:
            return "❌ `start` için `command` gereklidir."
        if cwd.strip():
            work_dir = str(_resolve_path(cwd))
        elif ctx and ctx.workspace_dir and Path(ctx.workspace_dir).exists():
            work_dir = str(Path(ctx.workspace_dir).resolve())
        else:
            work_dir = str(Path.home())

        pid_key = f"bg_{uuid.uuid4().hex[:6]}"
        log_path = settings.data_path("proc_logs", f"{pid_key}.log")
        log_path.parent.mkdir(parents=True, exist_ok=True)
        from capabilities import sandbox as sbx
        from capabilities.system_tools import _as_bool
        from core import contact_wall

        env = contact_wall.clean_env(os.environ.copy(), remote=sbx.current_is_remote())
        env["TMPDIR"] = settings.get("app.tmp_dir", str(Path.home() / ".my_assistant" / "tmp"))
        Path(env["TMPDIR"]).mkdir(parents=True, exist_ok=True)
        sec_env = secret_vault.get_secret_env_map(ctx.db if ctx else None)
        if sec_env:
            env.update(sec_env)

        ws_sb = str(Path(ctx.workspace_dir).resolve()) if (ctx and ctx.workspace_dir and Path(ctx.workspace_dir).is_dir()) else ""
        argv = sbx.build_argv(cmd, workspace_dir=ws_sb, work_dir=work_dir) if _as_bool(sandbox, True) else None
        log_fh = open(log_path, "wb")
        proc = subprocess.Popen(
            argv if argv else cmd,
            shell=not argv,
            cwd=work_dir,
            env=env,
            stdout=log_fh,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        if argv:
            sbx.track(proc.pid)
        try:
            from core.lifecycle import track

            track(proc.pid, kind="process", label=f"{pid_key}: {cmd[:50]}", cmd=cmd)
        except Exception:
            pass
        _BG_PROCS[pid_key] = {
            "proc": proc,
            "pid": proc.pid,
            "command": secret_vault.redact_secrets(cmd, ctx.db if ctx else None),
            "cwd": work_dir,
            "log_path": log_path,
            "log_fh": log_fh,
            "started_mono": time.monotonic(),
            "exit_code": None,
        }
        await asyncio.sleep(0.8)
        rc = proc.poll()
        _BG_PROCS[pid_key]["exit_code"] = rc
        preview = ""
        try:
            raw_log = log_path.read_text(encoding="utf-8", errors="replace")
            preview = secret_vault.redact_secrets(raw_log[-2500:], ctx.db if ctx else None)
        except Exception:
            pass
        st_txt = "🟢 Çalışıyor" if rc is None else f"⚠️ Hemen kapandı (exit={rc})"
        return (
            f"{st_txt} | `proc_id={pid_key}` | PID={proc.pid} | cwd=`{work_dir}`\n"
            f"İlk çıktı:\n```\n{preview or '(henüz çıktı yok)'}\n```"
        )

    if act == "logs":
        rec = _BG_PROCS.get((proc_id or "").strip())
        if not rec:
            return f"❌ Süreç bulunamadı: `{proc_id}` (mevcut: {', '.join(_BG_PROCS.keys()) or 'yok'})"
        rc = rec["proc"].poll()
        rec["exit_code"] = rc
        n_tail = max(5, min(300, int(tail_lines or 80)))
        try:
            all_lines = rec["log_path"].read_text(encoding="utf-8", errors="replace").splitlines()
            tail = "\n".join(all_lines[-n_tail:])
            tail = secret_vault.redact_secrets(tail, ctx.db if ctx else None)
        except Exception as exc:
            tail = f"(log okunamadı: {exc})"
        st = "RUNNING" if rc is None else f"EXITED({rc})"
        return f"📜 `{proc_id}` [{st}] son {n_tail} satır:\n```\n{tail[-8000:] or '(boş)'}\n```"

    if act == "stop":
        key = (proc_id or "").strip()
        rec = _BG_PROCS.get(key)
        if not rec:
            return f"❌ Süreç bulunamadı: `{proc_id}`"
        proc = rec["proc"]
        if proc.poll() is None:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                await asyncio.sleep(0.4)
                if proc.poll() is None:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except Exception:
                try:
                    proc.terminate()
                except Exception:
                    pass
        rec["exit_code"] = proc.poll()
        try:
            rec["log_fh"].close()
        except Exception:
            pass
        _BG_PROCS.pop(key, None)
        return f"⏹️ Durduruldu: `{key}` (PID {rec['pid']})"

    return f"❌ Bilinmeyen `process_manager` aksiyonu: {action}"


def stop_all_background_processes(timeout: float = 5.0) -> list[str]:
    """Stop every background process started with process_manager (used by the full shutdown)."""
    stopped: list[str] = []
    for key, info in list(_BG_PROCS.items()):
        proc = info.get("proc")
        if proc is None or proc.poll() is not None:
            continue
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except Exception:
            try:
                proc.terminate()
            except Exception:
                pass
        try:
            proc.wait(timeout=timeout)
        except Exception:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except Exception:
                pass
        stopped.append(f"{key}: {str(info.get('command') or '')[:60]}")
        try:
            fh = info.get("log_fh")
            if fh:
                fh.close()
        except Exception:
            pass
    return stopped


# ── 8. 1-Call Syntax, Build & Test Verifier ───────────────────────────────
@tool(
    name="verify_code",
    description=(
        "Verify a file or project in one step: syntax (Python, JS via node --check, JSON, YAML), Rust `cargo check`, "
        "or tests (unittest/pytest). Run it after changes and before telling the user something works."
    ),
    group="shell",
    risk="safe",
    timeout=90,
    parameters={
        "path": {"type": "string", "description": "File or project folder to verify", "required": True},
        "runner": {"type": "string", "description": "auto (default) | syntax | unittest | pytest | cargo"},
    },
    keywords=["verify", "doğrula", "test", "syntax", "compile", "check", "lint", "hata kontrol"],
)
def verify_code(path: str, runner: str = "auto") -> str:
    p = _resolve_path(path)
    if not p.exists():
        return f"❌ Yol bulunamadı: {p}"
    mode = (runner or "auto").strip().lower()
    env = os.environ.copy()
    env["TMPDIR"] = settings.get("app.tmp_dir", str(Path.home() / ".my_assistant" / "tmp"))
    Path(env["TMPDIR"]).mkdir(parents=True, exist_ok=True)

    # Single-file syntax verification
    if p.is_file() and mode in ("auto", "syntax"):
        ext = p.suffix.lower()
        if ext == ".py":
            try:
                src = p.read_text(encoding="utf-8")
                compile(src, str(p), "exec")
                return f"✅ Python sözdizimi geçerli: {p.name}"
            except SyntaxError as exc:
                return f"❌ Python SyntaxError ({p.name}:{exc.lineno}:{exc.offset}): {exc.msg}\n  {exc.text or ''}"
        if ext in (".js", ".mjs", ".cjs"):
            r = subprocess.run(["node", "--check", str(p)], capture_output=True, text=True, timeout=20)
            return f"✅ JS sözdizimi geçerli: {p.name}" if r.returncode == 0 else f"❌ JS SyntaxError:\n{(r.stderr or r.stdout)[:3000]}"
        if ext == ".json":
            try:
                json.loads(p.read_text(encoding="utf-8"))
                return f"✅ JSON geçerli: {p.name}"
            except Exception as exc:
                return f"❌ JSON hatası ({p.name}): {exc}"
        if ext in (".yaml", ".yml"):
            try:
                import yaml

                yaml.safe_load(p.read_text(encoding="utf-8"))
                return f"✅ YAML geçerli: {p.name}"
            except Exception as exc:
                return f"❌ YAML hatası ({p.name}): {exc}"

    # Rust cargo check
    if mode == "cargo" or (p.is_dir() and (p / "Cargo.toml").exists() and mode == "auto"):
        work = p if p.is_dir() else p.parent
        env.setdefault("CARGO_TARGET_DIR", str(settings.data_path("targets", "agent_check")))
        Path(env["CARGO_TARGET_DIR"]).mkdir(parents=True, exist_ok=True)
        r = _sbx.run_command(["cargo", "check"], cwd=str(work), env=env, timeout=80)
        out = ((r.stdout or "") + "\n" + (r.stderr or "")).strip()
        return f"{'✅' if r.returncode == 0 else '❌'} cargo check (rc={r.returncode}):\n{out[:5000]}"

    # Python tests
    py_exe = shutil.which("python3") or "python3"
    # Prefer the project's own virtualenv (.venv / venv) when testing a project
    _work = p if p.is_dir() else p.parent
    for cand in (_work / ".venv" / "bin" / "python", _work / "venv" / "bin" / "python", _work / ".venv" / "Scripts" / "python.exe"):
        if cand.is_file():
            py_exe = str(cand)
            break

    if mode == "pytest":
        work = p if p.is_dir() else p.parent
        cmd = [py_exe, "-m", "pytest", str(p), "-q"]
        r = _sbx.run_command(cmd, cwd=str(work), env=env, timeout=80)
        out = ((r.stdout or "") + "\n" + (r.stderr or "")).strip()
        return f"{'✅' if r.returncode == 0 else '❌'} pytest (rc={r.returncode}):\n{out[:6000]}"

    if mode == "unittest" or (p.is_file() and p.name.startswith("test_") and p.suffix == ".py"):
        work = p if p.is_dir() else p.parent.parent if p.parent.name == "tests" else p.parent
        cmd = [py_exe, "-m", "unittest", "discover", "-s", str(p)] if p.is_dir() else [py_exe, "-m", "unittest", "-v", str(p)]
        r = _sbx.run_command(cmd, cwd=str(work), env=env, timeout=80)
        out = ((r.stdout or "") + "\n" + (r.stderr or "")).strip()
        return f"{'✅' if r.returncode == 0 else '❌'} unittest (rc={r.returncode}):\n{out[:6000]}"

    # Directory syntax scan (all .py & .js files up to 80)
    if p.is_dir():
        errors: list[str] = []
        checked = 0
        for root_d, dirnames, filenames in os.walk(p):
            dirnames[:] = [d for d in dirnames if d not in _SKIP_SEARCH_DIRS and not d.startswith(".")]
            for fn in filenames:
                fp = Path(root_d) / fn
                if fp.suffix == ".py":
                    checked += 1
                    try:
                        compile(fp.read_text(encoding="utf-8"), str(fp), "exec")
                    except SyntaxError as exc:
                        errors.append(f"{fp.relative_to(p)}:{exc.lineno}: {exc.msg}")
                elif fp.suffix == ".js":
                    checked += 1
                    r = subprocess.run(["node", "--check", str(fp)], capture_output=True, text=True, timeout=15)
                    if r.returncode != 0:
                        errors.append(f"{fp.relative_to(p)}: {(r.stderr or '').strip()[:200]}")
                if checked >= 80:
                    break
            if checked >= 80:
                break
        if errors:
            return f"❌ {len(errors)} sözdizimi hatası ({checked} dosya kontrol edildi):\n" + "\n".join(errors[:25])
        return f"✅ {checked} kaynak dosyasının sözdizimi temiz: {p}"

    return f"ℹ️ Desteklenen doğrulayıcı bulunamadı: {p}"
