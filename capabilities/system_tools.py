"""
Blob Assistant — System, File, Code Editing & Shell Tools (Agent capability).
"""

from __future__ import annotations

import asyncio
from collections import deque
import os
import re
import signal
import time
from pathlib import Path
from typing import Any

from capabilities.registry import ToolContext, tool
from config.settings import settings


def _resolve_path(path_str: str) -> Path:
    """Resolve a model-supplied path; relative paths are anchored at the active project folder."""
    from capabilities.registry import CURRENT_WORKSPACE

    ws = CURRENT_WORKSPACE.get()
    base = Path(ws).expanduser() if ws else Path.home()
    raw = str(path_str or "").strip()
    if not raw:
        return base.resolve()
    p = Path(raw).expanduser()
    if not p.is_absolute():
        p = base / p
    return p.resolve()


def _is_path_allowed(path: Path, workspace_dir: str = "") -> bool:
    allowed = list(settings.get("capabilities.allowed_paths", ["~"]))
    if workspace_dir:
        allowed.append(workspace_dir)
    for root in allowed:
        try:
            path.relative_to(Path(root).expanduser().resolve())
            return True
        except ValueError:
            continue
    return False


def is_dangerous_shell_command(command: str) -> bool:
    patterns = settings.get("capabilities.approval_required_patterns", [])
    for pat in patterns:
        if re.search(pat, command, flags=re.IGNORECASE):
            return True
    return False


@tool(
    name="list_dir",
    description="List the files and sub-folders of one folder (with sizes). Use glob_files to search recursively.",
    group="files",
    parameters={"path": {"type": "string", "description": "Folder path (default: active project folder, or ~)"}},
    keywords=["dosya", "klasör", "listele", "dir", "ls"],
)
def list_dir(path: str = "") -> str:
    p = _resolve_path(path)
    if not p.exists():
        return f"❌ Bulunamadı: {p}"
    if not p.is_dir():
        return f"❌ Klasör değil: {p}"

    entries: list[tuple[bool, bool, str, str]] = []
    try:
        with os.scandir(p) as it:
            for entry in it:
                name = entry.name
                is_hidden = name.startswith(".")
                try:
                    is_link = entry.is_symlink()
                    if entry.is_dir(follow_symlinks=True):
                        icon = "📁" if not is_link else "🔗📁"
                        entries.append((is_hidden, False, name.lower(), f"  {icon} {name}/"))
                    else:
                        sz = entry.stat(follow_symlinks=True).st_size
                        human = f"{sz / 1024:.1f} KB" if sz >= 1024 else f"{sz} B"
                        icon = "📄" if not is_link else "🔗📄"
                        entries.append((is_hidden, True, name.lower(), f"  {icon} {name} ({human})"))
                except OSError:
                    # Broken symlink or unreadable permission entry — never crash list_dir!
                    target_note = ""
                    try:
                        if entry.is_symlink():
                            target_note = f" -> {os.readlink(entry.path)} (broken symlink)"
                    except OSError:
                        target_note = " (unreadable)"
                    entries.append((is_hidden, True, name.lower(), f"  🔗 {name}{target_note}"))
    except PermissionError:
        return f"🚫 Klasör okuma izni yok: {p}"

    entries.sort(key=lambda t: (t[0], t[1], t[2]))
    limit = 200
    lines = [f"📂 {p} ({len(entries)} öğe)"]
    lines.extend(row[3] for row in entries[:limit])
    if len(entries) > limit:
        lines.append(f"  … (+{len(entries) - limit} öğe daha)")
    return "\n".join(lines)


@tool(
    name="read_file",
    description=(
        "Read a text or code file. Every returned line is prefixed with its line number (`  12: code`); the prefix is "
        "NOT part of the file. The header states the exact range returned (e.g. `lines 1-240 of 900`). Without "
        "start_line/end_line it returns as many lines from start_line as fit in the output budget and tells you how to "
        "continue (start_line=N). Read a file before editing it. For large files, locate the spot first with grep_code "
        "or get_file_outline, then read only that range. Relative paths are resolved against the active project folder."
    ),
    group="files",
    parameters={
        "path": {"type": "string", "description": "File path (absolute, ~/..., or relative to the project folder)", "required": True},
        "start_line": {"type": "integer", "description": "First line to return, 1-based (default 1)"},
        "end_line": {"type": "integer", "description": "Last line to return, inclusive (default: as many as fit)"},
    },
    keywords=["oku", "dosya", "kod", "read"],
)
def read_file(path: str, start_line: int = 1, end_line: int = 0, ctx: ToolContext | None = None) -> str:
    p = _resolve_path(path)
    if not p.exists():
        return f"❌ File not found: {p}"
    if p.is_dir():
        return f"❌ {p} is a directory, not a file. Use list_dir or glob_files."
    budget = int(getattr(ctx, "output_budget_chars", 0) or 0) or 18000
    budget = max(1500, budget - 400)
    text = p.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    total = len(lines)
    if total == 0:
        return f"📄 {p} — empty file (0 lines)"
    s = max(1, int(start_line or 1))
    if s > total:
        return f"❌ start_line={s} is past the end of the file ({total} lines)."
    e_req = int(end_line or 0) or min(total, s + 1999)
    e_req = min(total, max(s, e_req))
    rows: list[str] = []
    used = 0
    e = s - 1
    budget_hit = False
    for idx in range(s, e_req + 1):
        ln = lines[idx - 1]
        if len(ln) > 2000:
            ln = ln[:2000] + f" …[line cut, {len(lines[idx - 1])} chars]"
        row = f"{idx:4d}: {ln}"
        if rows and used + len(row) + 1 > budget:
            budget_hit = True
            break
        rows.append(row)
        used += len(row) + 1
        e = idx
    out = f"📄 {p} — lines {s}-{e} of {total}\n" + "\n".join(rows)
    if e < total:
        why = "output budget reached" if budget_hit else "range end"
        out += f"\n[{why}: {total - e} more line(s) after line {e}. Continue with read_file(path, start_line={e + 1}).]"
    return out


@tool(
    name="write_file",
    description=(
        "Create a new file or completely overwrite an existing one with `content`. Prefer patch_file/multi_edit_file "
        "to change part of an existing file (read it first). For very large files (more than ~300 lines) write the "
        "first part with write_file and add the rest with append_file, so a single tool call never gets cut off. "
        "Python/JSON/YAML/JS/shell files are syntax-checked automatically after writing."
    ),
    group="files",
    risk="moderate",
    parameters={
        "path": {"type": "string", "description": "File path (absolute, ~/..., or relative to the project folder)", "required": True},
        "content": {"type": "string", "description": "The complete file content", "required": True},
    },
    keywords=["yaz", "oluştur", "kaydet", "kod"],
)
def write_file(path: str, content: str, ctx: ToolContext | None = None) -> str:
    from capabilities.edit_support import quick_syntax_check

    p = _resolve_path(path)
    if not _is_path_allowed(p, ctx.workspace_dir if ctx else ""):
        return f"🚫 Path is outside the allowed roots: {p}"
    existed = p.exists()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    n_lines = content.count("\n") + (1 if content and not content.endswith("\n") else 0)
    msg = f"✅ {'Overwrote' if existed else 'Created'} {p} ({n_lines} lines, {len(content)} chars)"
    check = quick_syntax_check(p)
    return f"{msg}\n{check}" if check else msg


@tool(
    name="append_file",
    description=(
        "Append `content` to the end of a file (creates it if missing). Use it to build large files in chunks of "
        "~150-300 lines after an initial write_file. Content is appended exactly as given — include the newline you need."
    ),
    group="files",
    risk="moderate",
    parameters={
        "path": {"type": "string", "description": "File path", "required": True},
        "content": {"type": "string", "description": "Text to append at the end of the file", "required": True},
    },
    keywords=["ekle", "append", "yaz", "kod", "büyüt"],
)
def append_file(path: str, content: str, ctx: ToolContext | None = None) -> str:
    from capabilities.edit_support import quick_syntax_check

    p = _resolve_path(path)
    if not _is_path_allowed(p, ctx.workspace_dir if ctx else ""):
        return f"🚫 Path is outside the allowed roots: {p}"
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as fh:
        fh.write(content)
    total_lines = p.read_text(encoding="utf-8", errors="replace").count("\n")
    msg = f"✅ Appended to {p} (+{len(content)} chars, file now ~{total_lines} lines)"
    check = quick_syntax_check(p, partial_ok=True)
    return f"{msg}\n{check}" if check else msg


@tool(
    name="patch_file",
    description=(
        "Replace ONE exact block of text in an existing file. `target` must be copied from the current file content "
        "(read it first) and must occur exactly once — include 2-3 surrounding lines to make it unique. Do NOT include "
        "the `  12: ` line-number prefixes shown by read_file. Small whitespace/indentation differences are tolerated "
        "when the match is still unique. For several changes in one file use multi_edit_file. The file is "
        "syntax-checked automatically after the edit."
    ),
    group="files",
    risk="moderate",
    parameters={
        "path": {"type": "string", "description": "File path", "required": True},
        "target": {"type": "string", "description": "Exact existing text to replace (unique in the file)", "required": True},
        "replacement": {"type": "string", "description": "New text that replaces `target`", "required": True},
    },
    keywords=["düzenle", "değiştir", "patch", "kod", "fix"],
)
def patch_file(path: str, target: str, replacement: str, ctx: ToolContext | None = None) -> str:
    from capabilities.edit_support import locate_edit_target, quick_syntax_check

    p = _resolve_path(path)
    if not _is_path_allowed(p, ctx.workspace_dir if ctx else ""):
        return f"🚫 Path is outside the allowed roots: {p}"
    if not p.exists():
        return f"❌ File not found: {p}"
    if not target:
        return "❌ `target` is empty. Copy the exact existing text you want to replace (or use write_file for a new file)."
    text = p.read_text(encoding="utf-8")
    loc = locate_edit_target(text, target, replacement)
    if loc["status"] == "not_found":
        try:
            from capabilities.code_tools import _suggest_near_matches

            near = _suggest_near_matches(text, target)
        except Exception:
            near = ""
        return (
            f"❌ `target` was not found in {p.name} (no change made). Re-read the exact lines with read_file and copy "
            f"them without the line-number prefix.{near}"
        )
    if loc["status"] == "ambiguous":
        lines = ", ".join(f"L{n}" for n in loc.get("lines", []))
        return (
            f"❌ Ambiguous match: `target` occurs {loc.get('count', len(loc.get('lines', [])))} times in `{p.name}` ({lines}). "
            "Nothing was changed — add more surrounding lines to make it unique, or use "
            "`multi_edit_file(..., replace_all=true)` to change every occurrence."
        )
    updated = text[: loc["start"]] + loc["replacement"] + text[loc["end"] :]
    p.write_text(updated, encoding="utf-8")
    line_no = text.count("\n", 0, loc["start"]) + 1
    how = "" if loc["strategy"] == "exact" else f" (matched with tolerant `{loc['strategy']}` matching — verify the result)"
    msg = f"✅ Updated {p.name} at line {line_no}{how}"
    check = quick_syntax_check(p)
    return f"{msg}\n{check}" if check else msg


_SKIP_SEARCH_DIRS = {
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "env",
    ".env",
    ".tox",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".cache",
    ".local",
    ".pyenv",
    ".cargo",
    ".rustup",
    ".gemini",
    ".npm",
    ".pnpm-store",
    ".yarn",
    ".conda",
    ".steam",
    ".wine",
    ".mozilla",
    ".thunderbird",
    ".config",
    "snap",
    "target",
    "dist",
    "build",
    "site-packages",
    "hf_cache",
    "checkpoints",
    "weights",
}

_SKIP_BINARY_EXTS = {
    ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".ico", ".tiff",
    ".mp4", ".mkv", ".avi", ".mov", ".webm", ".mp3", ".wav", ".flac", ".ogg",
    ".zip", ".tar", ".gz", ".bz2", ".xz", ".7z", ".rar",
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".so", ".dll", ".dylib", ".o", ".a", ".pyc", ".pyo", ".class", ".jar", ".wasm",
    ".bin", ".dat", ".pt", ".pth", ".ckpt", ".safetensors", ".gguf", ".onnx",
    ".blend", ".blend1", ".fbx", ".obj", ".glb", ".gltf",
    ".ttf", ".otf", ".woff", ".woff2",
    ".sqlite", ".db", ".db-wal", ".db-shm",
}


def _is_broad_root(base: Path) -> bool:
    try:
        home = Path.home().resolve()
        if base == home or base == Path("/"):
            return True
        parts = base.parts
        if len(parts) <= 2:
            return True
        if len(parts) <= 4 and parts[1] in ("media", "mnt", "home"):
            return True
    except Exception:
        pass
    return False


@tool(
    name="search_files",
    description="Bir klasörde dosya adı veya dosya içeriği arar (hızlı BFS tarama, otomatik ağır dizin filtresi ve süre koruması ile).",
    group="files",
    parameters={
        "root": {"type": "string", "description": "Arama başlangıç klasörü (mümkünse proje/hedef klasörü ver)", "required": True},
        "pattern": {"type": "string", "description": "Aranacak metin veya desen", "required": True},
        "content_search": {"type": "boolean", "description": "True ise dosya içinde metin arar, False ise dosya adında arar"},
        "max_depth": {"type": "integer", "description": "Opsiyonel maksimum alt klasör derinliği"},
    },
    keywords=["ara", "grep", "bul", "kod", "dosya"],
)
def search_files(root: str, pattern: str, content_search: bool = True, max_depth: int = 0) -> str:
    base = _resolve_path(root)
    if not base.exists():
        return f"❌ Klasör yok: {base}"
    if not base.is_dir():
        return f"❌ Klasör değil: {base}"

    pat_low = (pattern or "").strip().lower()
    if not pat_low:
        return "❌ Arama deseni boş olamaz."

    broad = _is_broad_root(base)
    depth_limit = int(max_depth) if int(max_depth or 0) > 0 else (5 if broad else 10)
    time_budget_sec = 8.0
    deadline = time.monotonic() + time_budget_sec
    max_hits = 40
    max_files_scanned = 4500
    max_file_bytes = 384_000

    hits: list[str] = []
    files_scanned = 0
    dirs_scanned = 0
    timed_out = False
    capped_files = False
    allow_hidden_root = base.name.startswith(".")

    queue: deque[tuple[Path, int]] = deque([(base, 0)])
    while queue and len(hits) < max_hits:
        if time.monotonic() >= deadline:
            timed_out = True
            break
        cur_dir, depth = queue.popleft()
        dirs_scanned += 1
        try:
            with os.scandir(cur_dir) as it:
                subdirs: list[Path] = []
                for entry in it:
                    if (files_scanned & 31) == 0 and time.monotonic() >= deadline:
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
                                if name.startswith(".") and not allow_hidden_root and name != ".github":
                                    continue
                                subdirs.append(Path(entry.path))
                            continue
                        if not entry.is_file(follow_symlinks=False):
                            continue
                    except OSError:
                        continue

                    files_scanned += 1
                    if files_scanned > max_files_scanned:
                        capped_files = True
                        break

                    if not content_search:
                        if pat_low in name.lower():
                            hits.append(entry.path)
                            if len(hits) >= max_hits:
                                break
                        continue

                    ext = os.path.splitext(name)[1].lower()
                    if ext in _SKIP_BINARY_EXTS:
                        continue
                    try:
                        st = entry.stat(follow_symlinks=False)
                        if st.st_size == 0 or st.st_size > max_file_bytes:
                            continue
                        with open(entry.path, "rb") as fh:
                            raw = fh.read()
                        if b"\x00" in raw[:512]:
                            continue
                        text = raw.decode("utf-8", errors="ignore")
                    except OSError:
                        continue

                    if pat_low not in text.lower():
                        continue
                    for lno, line in enumerate(text.splitlines(), 1):
                        if pat_low in line.lower():
                            hits.append(f"{entry.path}:{lno}: {line.strip()[:140]}")
                            if len(hits) >= max_hits:
                                break
                if timed_out or capped_files or len(hits) >= max_hits:
                    break
                subdirs.sort(key=lambda d: d.name.lower())
                for sd in subdirs:
                    queue.append((sd, depth + 1))
        except OSError:
            continue

    notes: list[str] = []
    if timed_out:
        notes.append(
            f"⏱️ Tarama bütçesi ({time_budget_sec:.0f}s) doldu ({files_scanned} dosya, {dirs_scanned} klasör tarandı; "
            f"derinlik≤{depth_limit}). Daha hızlı sonuç için spesifik proje klasörünü `root` olarak ver."
        )
    elif capped_files:
        notes.append(
            f"ℹ️ Dosya tarama limiti ({max_files_scanned}) doldu. Daha dar bir `root` klasörü belirt."
        )

    if not hits:
        msg = f"Sonuç bulunamadı: '{pattern}' (kök: {base}, {files_scanned} dosya tarandı)"
        if notes:
            msg += "\n" + "\n".join(notes)
        return msg

    out = "\n".join(hits)
    if notes:
        out += "\n\n" + "\n".join(notes)
    return out


@tool(
    name="run_shell",
    description=(
        "Run a bash command and return its exit code, stdout and stderr. Runs in the active project folder unless "
        "`cwd` is given. Hard timeout: 120 s — for servers, watchers or long builds use process_manager(action='start') "
        "instead. Prefer the dedicated tools for files (read_file, grep_code, glob_files, patch_file) over cat/sed/grep. "
        "Non-interactive only: pass flags like -y, never wait for input. Long output keeps its beginning and end; "
        "filter it (grep, tail, head) when you need a specific part. When the sandbox is on, only the project "
        "folder, temp folders and package caches are writable; set sandbox=false only if a command truly must "
        "write elsewhere (the user is asked to approve)."
    ),
    group="shell",
    risk="moderate",
    timeout=120,
    parameters={
        "command": {"type": "string", "description": "The bash command to run", "required": True},
        "cwd": {"type": "string", "description": "Working directory (default: active project folder)"},
        "sandbox": {
            "type": "boolean",
            "description": "Run inside the sandbox (default true). false = full access, needs the user's approval.",
        },
    },
    keywords=["komut", "shell", "terminal", "çalıştır", "bash", "git", "python", "kur"],
)
async def run_shell(command: str, cwd: str = "", sandbox: bool = True, ctx: ToolContext | None = None) -> str:
    from capabilities import sandbox as sbx
    from capabilities.secret_vault import secret_vault

    if cwd:
        work_dir = str(_resolve_path(cwd))
    elif ctx and ctx.workspace_dir and Path(ctx.workspace_dir).exists():
        work_dir = str(Path(ctx.workspace_dir).resolve())
    else:
        work_dir = str(Path.home())
    from core import contact_wall

    # Contacts wall: no app secrets or API keys in the command's environment (online models: no desktop session either)
    env = contact_wall.clean_env(os.environ.copy(), remote=sbx.current_is_remote())
    env["TMPDIR"] = settings.get("app.tmp_dir", "/tmp")
    # Inject blind-vault secrets directly into subprocess env (LLM never sees their values!)
    secret_env = secret_vault.get_secret_env_map(ctx.db if ctx else None)
    if secret_env:
        env.update(secret_env)

    ws_for_sandbox = str(Path(ctx.workspace_dir).resolve()) if (ctx and ctx.workspace_dir and Path(ctx.workspace_dir).is_dir()) else ""
    argv = sbx.build_argv(command, workspace_dir=ws_for_sandbox, work_dir=work_dir) if _as_bool(sandbox, True) else None
    if argv:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=work_dir,
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        sbx.track(proc.pid)
    else:
        proc = await asyncio.create_subprocess_shell(
            command,
            cwd=work_dir,
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
    try:
        stdout_b, stderr_b = await proc.communicate()
    except (asyncio.CancelledError, asyncio.TimeoutError):
        # Always terminate the entire process group on timeout/cancel so ZERO zombie processes leak!
        if proc.returncode is None:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                await asyncio.sleep(0.35)
                if proc.returncode is None:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=1.5)
            except Exception:
                pass
        raise
    out = secret_vault.redact_secrets(stdout_b.decode("utf-8", errors="replace").strip(), ctx.db if ctx else None)
    err = secret_vault.redact_secrets(stderr_b.decode("utf-8", errors="replace").strip(), ctx.db if ctx else None)
    safe_cmd = secret_vault.redact_secrets(command, ctx.db if ctx else None)
    if ctx and ctx.db is not None:
        ctx.db.log_audit(ctx.scope, "shell", safe_cmd[:200], {"rc": proc.returncode, "cwd": work_dir, "sandbox": bool(argv)})
    budget = int(getattr(ctx, "output_budget_chars", 0) or 0) or 18000
    budget = max(2000, budget - 300)
    # stderr usually holds the actual error: give it up to 40% of the budget, keep head AND tail of each stream
    err_cap = min(len(err), int(budget * 0.4)) if err else 0
    out_cap = max(800, budget - err_cap)
    combined = []
    if out:
        combined.append(_head_tail(out, out_cap))
    if err:
        combined.append(f"[STDERR]\n{_head_tail(err, max(600, err_cap))}")
    body = "\n".join(combined) or "(no output)"
    if argv and proc.returncode != 0 and sbx.looks_blocked(err):
        body += "\n" + sbx.SANDBOX_HINT
    return f"$ {safe_cmd}\n[exit={proc.returncode}]\n{body}"


def _as_bool(val: Any, default: bool = True) -> bool:
    if isinstance(val, bool):
        return val
    if val is None or val == "":
        return default
    return str(val).strip().lower() not in ("false", "0", "no", "off")


def _head_tail(text: str, cap: int) -> str:
    """Keep the beginning and the end of long command output with an explicit marker."""
    if len(text) <= cap:
        return text
    head = int(cap * 0.45)
    tail = cap - head
    omitted = len(text) - head - tail
    return f"{text[:head]}\n[... {omitted} characters omitted from the middle — filter the output (grep/tail/head) to see them ...]\n{text[-tail:]}"
