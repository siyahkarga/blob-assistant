"""
Blob Assistant — Shared helpers for the file-editing tools.

  - `locate_edit_target`: exact match first, then tolerant fallbacks for the mistakes models make most
    often (copied `  12: ` line-number prefixes from read_file, CRLF files, trailing whitespace,
    wrong indentation, collapsed whitespace). A fallback is only used when it matches exactly ONE place.
  - `quick_syntax_check`: fast post-edit syntax check so a broken edit is reported immediately.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Callable

_LINE_NO_PREFIX = re.compile(r"^\s*\d+: ?")


def strip_line_number_prefixes(text: str) -> str | None:
    """If every non-empty line starts with a read_file `  12: ` prefix, return the text without them."""
    lines = text.split("\n")
    non_empty = [ln for ln in lines if ln.strip()]
    if not non_empty or not all(_LINE_NO_PREFIX.match(ln) for ln in non_empty):
        return None
    return "\n".join(_LINE_NO_PREFIX.sub("", ln, count=1) if ln.strip() else ln for ln in lines)


def _line_windows(file_lines: list[str], target_lines: list[str], norm: Callable[[str], str]) -> list[int]:
    n, m = len(file_lines), len(target_lines)
    if m == 0 or m > n:
        return []
    t_norm = [norm(t) for t in target_lines]
    hits: list[int] = []
    first = t_norm[0]
    for i in range(n - m + 1):
        if norm(file_lines[i]) != first:
            continue
        if all(norm(file_lines[i + k]) == t_norm[k] for k in range(1, m)):
            hits.append(i)
            if len(hits) > 5:
                break
    return hits


def _leading_ws(s: str) -> str:
    return s[: len(s) - len(s.lstrip())]


def _reindent(replacement: str, target_first: str, file_first: str) -> str:
    """Shift the replacement's indentation by the difference between the target and the matched file text."""
    t_ind, f_ind = _leading_ws(target_first), _leading_ws(file_first)
    if t_ind == f_ind:
        return replacement
    out = []
    for ln in replacement.split("\n"):
        if not ln.strip():
            out.append(ln)
        elif ln.startswith(t_ind):
            out.append(f_ind + ln[len(t_ind):])
        else:
            out.append(f_ind + ln.lstrip())
    return "\n".join(out)


def locate_edit_target(text: str, target: str, replacement: str) -> dict:
    """
    Find where `target` is in `text`.

    Returns a dict:
      {"status": "ok", "start": int, "end": int, "replacement": str, "strategy": str}
      {"status": "ambiguous", "lines": [int, ...], "strategy": str}
      {"status": "not_found"}
    """
    occ = text.count(target) if target else 0
    if occ == 1:
        i = text.index(target)
        return {"status": "ok", "start": i, "end": i + len(target), "replacement": replacement, "strategy": "exact"}
    if occ > 1:
        lines, pos = [], 0
        for _ in range(min(occ, 10)):
            i = text.find(target, pos)
            if i < 0:
                break
            lines.append(text.count("\n", 0, i) + 1)
            pos = i + len(target)
        return {"status": "ambiguous", "lines": lines, "strategy": "exact", "count": occ}

    candidates: list[tuple[str, str, str]] = []  # (strategy, target, replacement)
    if "\r\n" in text and "\r\n" not in target:
        candidates.append(("crlf", target.replace("\n", "\r\n"), replacement.replace("\n", "\r\n")))
    stripped = strip_line_number_prefixes(target)
    if stripped is not None:
        rep_stripped = strip_line_number_prefixes(replacement)
        candidates.append(("line-number-prefix", stripped, rep_stripped if rep_stripped is not None else replacement))
    for strat, t2, r2 in candidates:
        c2 = text.count(t2)
        if c2 == 1:
            i = text.index(t2)
            return {"status": "ok", "start": i, "end": i + len(t2), "replacement": r2, "strategy": strat}

    # Line-based tolerant matching (works on the prefix-stripped target when that applied)
    base_target = stripped if stripped is not None else target
    base_repl = (strip_line_number_prefixes(replacement) if stripped is not None else None) or replacement
    file_lines = text.split("\n")
    t_lines = base_target.replace("\r\n", "\n").split("\n")
    while t_lines and not t_lines[0].strip():
        t_lines.pop(0)
    while t_lines and not t_lines[-1].strip():
        t_lines.pop()
    if not t_lines:
        return {"status": "not_found"}

    strategies: list[tuple[str, Callable[[str], str], bool]] = [
        ("trailing-whitespace", lambda s: s.rstrip(), False),
        ("indentation", lambda s: s.strip(), True),
        ("whitespace", lambda s: re.sub(r"\s+", " ", s.strip()), True),
    ]
    for strat, norm, reindent in strategies:
        hits = _line_windows(file_lines, t_lines, norm)
        if len(hits) == 1:
            i = hits[0]
            m = len(t_lines)
            start = sum(len(ln) + 1 for ln in file_lines[:i])
            matched = "\n".join(file_lines[i : i + m])
            end = start + len(matched)
            rep = base_repl.replace("\r\n", "\n")
            if reindent:
                first_t = next((ln for ln in t_lines if ln.strip()), "")
                first_f = next((ln for ln in file_lines[i : i + m] if ln.strip()), "")
                rep = _reindent(rep, first_t, first_f)
            if file_lines[i].endswith("\r"):
                rep = rep.replace("\n", "\r\n")
            return {"status": "ok", "start": start, "end": end, "replacement": rep, "strategy": strat}
        if len(hits) > 1:
            return {"status": "ambiguous", "lines": [h + 1 for h in hits], "strategy": strat, "count": len(hits)}
    return {"status": "not_found"}


def quick_syntax_check(p: Path, *, partial_ok: bool = False) -> str:
    """
    Fast syntax check after an edit. Returns "" when the file type is not checked, otherwise a one-line
    status. `partial_ok` marks files that are still being written in chunks (append_file).
    """
    ext = p.suffix.lower()
    note = " (if you are still appending more chunks this may resolve itself)" if partial_ok else ""
    try:
        if ext == ".py":
            src = p.read_text(encoding="utf-8", errors="replace")
            try:
                compile(src, str(p), "exec")
                return "🔎 Syntax check: OK (python)"
            except SyntaxError as exc:
                return f"❌ Syntax check FAILED (python) at line {exc.lineno}: {exc.msg}{note}\n    {(exc.text or '').rstrip()}"
        if ext == ".json":
            try:
                json.loads(p.read_text(encoding="utf-8", errors="replace"))
                return "🔎 Syntax check: OK (json)"
            except json.JSONDecodeError as exc:
                return f"❌ Syntax check FAILED (json) at line {exc.lineno}: {exc.msg}{note}"
        if ext in (".yaml", ".yml"):
            import yaml

            try:
                yaml.safe_load(p.read_text(encoding="utf-8", errors="replace"))
                return "🔎 Syntax check: OK (yaml)"
            except yaml.YAMLError as exc:
                return f"❌ Syntax check FAILED (yaml): {str(exc)[:300]}{note}"
        if ext in (".js", ".mjs", ".cjs") and shutil.which("node"):
            r = subprocess.run(["node", "--check", str(p)], capture_output=True, text=True, timeout=10)
            if r.returncode == 0:
                return "🔎 Syntax check: OK (node --check)"
            err = (r.stderr or r.stdout or "").strip().splitlines()
            return "❌ Syntax check FAILED (node --check):" + note + "\n    " + "\n    ".join(err[:6])
        if ext in (".sh", ".bash") and shutil.which("bash"):
            r = subprocess.run(["bash", "-n", str(p)], capture_output=True, text=True, timeout=10)
            if r.returncode == 0:
                return "🔎 Syntax check: OK (bash -n)"
            return f"❌ Syntax check FAILED (bash -n):{note}\n    {(r.stderr or '').strip()[:400]}"
    except Exception as exc:  # never let the checker break the edit itself
        return f"(syntax check skipped: {type(exc).__name__})"
    return ""
