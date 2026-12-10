"""
Blob Assistant — Persistent Per-Project Memory (`PROJECT.md`).

Every Agent project keeps a human-readable, editable `PROJECT.md` file inside its
workspace directory. It stores core project facts, conventions, architecture, and
the latest completed work so that:
  - `/clear` clears bulky chat history WITHOUT losing project context.
  - Opening a brand-new chat inside the same project immediately knows what the
    project is and what was done last.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

from config.settings import settings

log = logging.getLogger("my_assistant.project_memory")

PROJECT_MD_FILENAME = "PROJECT.md"

_EXISTING_PROJECT_MARKERS = {
    ".git",
    "CLAUDE.md",
    "AGENTS.md",
    "AGENT.md",
    "GEMINI.md",
    "KURAL.md",
    "README.md",
    "Cargo.toml",
    "package.json",
    "pyproject.toml",
    "setup.py",
    "Makefile",
    "CMakeLists.txt",
    "go.mod",
    ".claude",
    ".cursor",
    ".vscode",
}

_PRIORITY_AGENT_MDS = [
    "CLAUDE.md",
    "AGENTS.md",
    "AGENT.md",
    "GEMINI.md",
    "KURAL.md",
    "INSTRUCTIONS.md",
    "CURSOR.md",
    ".cursorrules",
    "COPILOT.md",
    "MEMORY.md",
]

_PRIORITY_DOC_MDS = [
    "README.md",
    "ARCHITECTURE.md",
    "DESIGN.md",
    "PLAN.md",
    "SPEC.md",
    "API.md",
    "LLM_API.md",
    "TODO.md",
    "ROADMAP.md",
]


def is_existing_external_project(ws: Path) -> bool:
    """
    True when `ws` already looks like an existing codebase / Git repo / Claude-Code or Antigravity
    workspace so Blob Assistant NEVER creates untracked `PROJECT.md` or `agent_log.txt` files inside it.
    """
    try:
        if not ws.exists() or not ws.is_dir():
            return False
        for marker in _EXISTING_PROJECT_MARKERS:
            if (ws / marker).exists():
                return True
        # Also treat any pre-populated directory (not under default scratch projects root) as external
        with os.scandir(ws) as it:
            for entry in it:
                if not entry.name.startswith("."):
                    return True
    except OSError:
        pass
    return False


def _sidecar_project_md_path(ws: Path) -> Path:
    """Clean, predictable per-project memory path (~/.my_assistant/projects/<name>/PROJECT.md, like Claude Code's ~/.claude/projects/) so external Git/code repos are NEVER dirtied."""
    base = Path.home() / ".my_assistant" / "projects"
    base.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", ws.name or "project").strip("_")[:48] or "project"
    folder = base / slug
    target = folder / PROJECT_MD_FILENAME
    if not target.exists():
        # One-time seamless check if an older sidecar existed in runs/project_memories
        old_base = Path(settings.get("app.data_dir", "")) / "project_memories"
        h = hashlib.sha1(str(ws).encode("utf-8"), usedforsecurity=False).hexdigest()[:10]
        legacy = old_base / f"{slug[:40]}_{h}" / PROJECT_MD_FILENAME
        folder.mkdir(parents=True, exist_ok=True)
        if legacy.is_file():
            try:
                target.write_text(legacy.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")
            except OSError:
                pass
    else:
        folder.mkdir(parents=True, exist_ok=True)
    return target


def project_md_path(workspace_dir: str | Path | None) -> Path | None:
    raw = str(workspace_dir or "").strip()
    if not raw:
        return None
    p = Path(raw).expanduser()
    if not p.exists():
        try:
            p.mkdir(parents=True, exist_ok=True)
        except Exception:
            return _sidecar_project_md_path(p)
    direct = p / PROJECT_MD_FILENAME
    if direct.is_file():
        return direct
    # If pointing at an existing external Git repo / Claude Code / Antigravity / populated folder without
    # its own PROJECT.md, keep Blob Assistant's PROJECT.md cleanly in data_dir sidecar (ZERO files added to repo!).
    if is_existing_external_project(p):
        return _sidecar_project_md_path(p.resolve())
    return direct


def discover_workspace_docs_and_git(
    workspace_dir: str | Path | None,
    *,
    max_total_chars: int = 6200,
) -> dict[str, Any]:
    """
    Non-invasively inspect an existing workspace for:
      1. Existing `.md` agent rules & project docs (`CLAUDE.md`, `AGENTS.md`, `GEMINI.md`, `README.md`, `docs/*.md`, etc.)
      2. Live Git repository status (branch, latest commit, dirty file count)
    Never writes or modifies any file in the workspace.
    """
    out: dict[str, Any] = {
        "is_git": False,
        "git_summary": "",
        "md_files": [],
        "docs_prompt_block": "",
    }
    raw = str(workspace_dir or "").strip()
    if not raw:
        return out
    ws = Path(raw).expanduser()
    if not ws.exists() or not ws.is_dir():
        return out

    # 1. Discover existing .md & agent instruction files (case-insensitive matching on root + docs/)
    root_entries: dict[str, Path] = {}
    all_md_rel: list[str] = []
    try:
        with os.scandir(ws) as it:
            for entry in it:
                try:
                    if not entry.is_file(follow_symlinks=True):
                        continue
                except OSError:
                    continue
                low = entry.name.lower()
                if low.endswith(".md") or low in (".cursorrules",):
                    root_entries[low] = Path(entry.path)
                    all_md_rel.append(entry.name)
    except OSError:
        pass

    docs_dir = ws / "docs"
    if docs_dir.is_dir():
        try:
            with os.scandir(docs_dir) as it:
                for entry in it:
                    try:
                        if entry.is_file(follow_symlinks=True) and entry.name.lower().endswith(".md"):
                            all_md_rel.append(f"docs/{entry.name}")
                    except OSError:
                        continue
        except OSError:
            pass

    all_md_rel = sorted(set(all_md_rel), key=lambda s: s.lower())
    out["md_files"] = all_md_rel

    # Pick highest-priority docs to inline into context (skipping PROJECT.md since it's injected separately)
    selected: list[Path] = []
    seen_low: set[str] = {PROJECT_MD_FILENAME.lower()}
    for name in _PRIORITY_AGENT_MDS + _PRIORITY_DOC_MDS:
        lk = name.lower()
        if lk in root_entries and lk not in seen_low:
            selected.append(root_entries[lk])
            seen_low.add(lk)
    # If none of the canonical names exist, include up to 2 root *.md files
    if not selected:
        for rel in all_md_rel:
            if "/" not in rel and rel.lower() not in seen_low and rel.lower() in root_entries:
                selected.append(root_entries[rel.lower()])
                seen_low.add(rel.lower())
                if len(selected) >= 2:
                    break

    doc_blocks: list[str] = []
    used = 0
    for fp in selected[:4]:
        if used >= max_total_chars:
            break
        try:
            txt = fp.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        if not txt:
            continue
        budget = min(2400, max_total_chars - used)
        if budget < 200:
            break
        snippet = txt[:budget] + ("\n…(truncated — use `read_file` for full doc)" if len(txt) > budget else "")
        doc_blocks.append(f"### `{fp.name}`\n{snippet}")
        used += len(snippet)

    if doc_blocks or all_md_rel:
        parts = ["[EXISTING PROJECT DOCS & AGENT INSTRUCTIONS (.md)]"]
        if all_md_rel:
            parts.append("Discovered `.md` files: " + ", ".join(f"`{m}`" for m in all_md_rel[:24]))
        if doc_blocks:
            parts.append("\n\n".join(doc_blocks))
        out["docs_prompt_block"] = "\n".join(parts)

    # 2. Fast Git status summary (read-only, <=2s timeout)
    if (ws / ".git").exists():
        out["is_git"] = True
        try:
            br = subprocess.run(
                ["git", "rev-parse", "--abbrev-ref", "HEAD"],
                cwd=str(ws), capture_output=True, text=True, timeout=2,
            ).stdout.strip() or "HEAD"
            last_c = subprocess.run(
                ["git", "log", "-1", "--oneline"],
                cwd=str(ws), capture_output=True, text=True, timeout=2,
            ).stdout.strip()
            st = subprocess.run(
                ["git", "status", "--short"],
                cwd=str(ws), capture_output=True, text=True, timeout=2,
            ).stdout.splitlines()
            dirty_note = f"{len(st)} changed/untracked file(s)" if st else "clean working tree"
            lines = [
                f"[GIT REPOSITORY STATUS]",
                f"- Branch: `{br}` | Status: {dirty_note}",
            ]
            if last_c:
                lines.append(f"- Latest commit: `{last_c[:120]}`")
            lines.append("- Use `git_tool` (status/diff/log/blame) and `git_write` (add/commit/switch/branch/stash/pull/push) for version control.")
            out["git_summary"] = "\n".join(lines)
        except Exception:
            out["git_summary"] = "[GIT REPOSITORY STATUS]\n- Git repository detected (use `git_tool` / `git_write`)."

    return out


def default_project_md(project_name: str, workspace_dir: str) -> str:
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    title = (project_name or Path(workspace_dir).name or "Project").strip()
    return (
        f"# Project: {title}\n\n"
        f"- **Workspace:** `{workspace_dir}`\n"
        f"- **Updated:** {now}\n\n"
        "## Core Goals & Context\n"
        "- (Automatically updated as work progresses; you can edit this file directly.)\n\n"
        "## Key Decisions & Setup\n"
        "- None recorded yet.\n\n"
        "## Latest Completed Work\n"
        "- Project initialized.\n\n"
        "## Open Issues / Next Steps\n"
        "- None yet.\n"
    )


def ensure_project_md(workspace_dir: str | Path | None, project_name: str = "") -> Path | None:
    path = project_md_path(workspace_dir)
    if path is None:
        return None
    ws_label = str(Path(str(workspace_dir)).expanduser()) if workspace_dir else str(path.parent)
    if not path.exists():
        try:
            path.write_text(default_project_md(project_name, ws_label), encoding="utf-8")
        except Exception:
            try:
                fb = _sidecar_project_md_path(Path(ws_label))
                if not fb.exists():
                    fb.write_text(default_project_md(project_name, ws_label), encoding="utf-8")
                return fb
            except Exception as exc:
                log.warning("Could not create %s: %s", path, exc)
                return None
    return path


def read_project_md(workspace_dir: str | Path | None, *, max_chars: int = 6000) -> str:
    path = project_md_path(workspace_dir)
    if path is None or not path.exists():
        return ""
    try:
        txt = path.read_text(encoding="utf-8", errors="replace").strip()
        if len(txt) > max_chars:
            return txt[:max_chars] + "\n...(truncated — use `read_file` for full PROJECT.md)"
        return txt
    except Exception as exc:
        log.warning("Failed reading %s: %s", path, exc)
        return ""


def write_project_md(workspace_dir: str | Path, content: str) -> Path:
    path = project_md_path(workspace_dir)
    if path is None:
        raise ValueError("Invalid workspace_dir for PROJECT.md")
    try:
        path.write_text((content or "").rstrip() + "\n", encoding="utf-8")
        return path
    except OSError:
        fb = _sidecar_project_md_path(Path(str(workspace_dir)).expanduser())
        fb.write_text((content or "").rstrip() + "\n", encoding="utf-8")
        return fb


def _deterministic_merge(
    existing_md: str,
    *,
    project_name: str,
    workspace_dir: str,
    recent_messages: list[dict[str, Any]],
    tool_summary: str = "",
) -> str:
    """Fast zero-LLM fallback that keeps PROJECT.md accurate even if LLM is offline/standby."""
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    base = existing_md.strip() or default_project_md(project_name, workspace_dir)
    # Update timestamp line
    if re.search(r"^- \*\*Updated:\*\* .*$", base, flags=re.M):
        base = re.sub(r"^- \*\*Updated:\*\* .*$", f"- **Updated:** {now}", base, count=1, flags=re.M)

    # Collect substantive user requests for Core Goals & Context when still uninitialized
    user_reqs: list[str] = []
    for m in recent_messages:
        role = m.get("sender_role") or m.get("role")
        txt = str(m.get("content") or "").strip()
        if role == "user" and txt and not txt.startswith("/clear"):
            one_line = re.sub(r"\s+", " ", txt)[:360]
            if len(one_line) >= 24 and one_line not in user_reqs:
                user_reqs.append(one_line)

    placeholder_goal = "- (Automatically updated as work progresses; you can edit this file directly.)"
    if placeholder_goal in base and user_reqs:
        goals_block = "\n".join(f"- {u}" for u in user_reqs[-3:])
        base = base.replace(placeholder_goal, goals_block, 1)

    last_user = ""
    last_assistant = ""
    for m in reversed(recent_messages):
        role = m.get("sender_role") or m.get("role")
        txt = str(m.get("content") or "").strip()
        if not txt or txt.startswith("/clear"):
            continue
        if role == "assistant" and not last_assistant:
            last_assistant = re.sub(r"\s+", " ", txt)[:500]
        elif role == "user" and not last_user:
            last_user = re.sub(r"\s+", " ", txt)[:320]
        if last_user and last_assistant:
            break

    entry_lines = [f"- **[{now}]**"]
    if last_user:
        entry_lines.append(f"  - Request: {last_user}")
    if len(last_user) < 35 and user_reqs and user_reqs[-1] != last_user:
        entry_lines.append(f"  - Context: {user_reqs[-1]}")
    if tool_summary:
        entry_lines.append(f"  - Actions: {tool_summary[:300]}")
    if last_assistant:
        entry_lines.append(f"  - Outcome: {last_assistant}")
    entry = "\n".join(entry_lines)

    marker = "## Latest Completed Work"
    if marker in base:
        parts = base.split(marker, 1)
        after = parts[1]
        # Replace placeholder line if present
        after = after.replace("- Project initialized.", "").strip()
        # Keep only the most recent ~6 entries inside this section before next ## heading
        next_sec = re.search(r"\n##\s+", after)
        if next_sec:
            sec_body = after[: next_sec.start()].strip()
            rest = after[next_sec.start() :]
        else:
            sec_body = after.strip()
            rest = ""
        blocks = [b.strip() for b in re.split(r"(?=^- \*\*\[\d{4}-\d{2}-\d{2})", sec_body, flags=re.M) if b.strip()]
        blocks.insert(0, entry)
        blocks = blocks[:6]
        merged = f"{parts[0].rstrip()}\n\n{marker}\n" + "\n".join(blocks) + ("\n" + rest.lstrip("\n") if rest else "\n")
        return merged.strip() + "\n"
    return f"{base.rstrip()}\n\n{marker}\n{entry}\n"


async def update_project_md(
    *,
    workspace_dir: str | Path | None,
    project_name: str,
    recent_messages: list[dict[str, Any]],
    llm_backend=None,
    tool_summary: str = "",
    use_llm: bool = False,
) -> str:
    """
    Update `<workspace_dir>/PROJECT.md` with the latest project state.
    When `use_llm=True` (e.g. on `/clear`), asks the local LLM to cleanly consolidate
    `PROJECT.md` into a concise, high-signal markdown brief (with fast deterministic fallback).
    """
    path = ensure_project_md(workspace_dir, project_name=project_name)
    if path is None:
        return ""
    existing = read_project_md(workspace_dir, max_chars=8000)

    if use_llm and llm_backend is not None and recent_messages:
        convo_lines = []
        for m in recent_messages[-18:]:
            role = "USER" if (m.get("sender_role") or m.get("role")) == "user" else "AGENT"
            txt = str(m.get("content") or "").strip()
            if not txt or txt.startswith("/clear"):
                continue
            convo_lines.append(f"{role}: {txt[:700]}")
        if convo_lines:
            now = datetime.now().strftime("%Y-%m-%d %H:%M")
            prompt = [
                {
                    "role": "system",
                    "content": (
                        "You maintain a concise, high-signal `PROJECT.md` memory file for an autonomous AI agent project.\n"
                        "Merge the existing `PROJECT.md` with the recent chat transcript so a brand-new chat (or post-`/clear` chat) "
                        "immediately knows: Core Goals & Context, Key Decisions & Setup (paths, tools, parameters, constraints), "
                        "Latest Completed Work (what actually succeeded vs failed), and Open Issues / Next Steps.\n"
                        "Rules:\n"
                        "- Output ONLY valid Markdown for `PROJECT.md` (no code fences around the whole file, no preamble).\n"
                        "- Keep it concise and structured (under ~450 words).\n"
                        "- Never drop important existing project facts unless superseded.\n"
                        f"- Set `- **Updated:** {now}` at the top."
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        f"Project Name: {project_name}\nWorkspace: {path.parent}\n\n"
                        f"--- EXISTING PROJECT.md ---\n{existing}\n\n"
                        f"--- RECENT CHAT ---\n" + "\n".join(convo_lines)
                    ),
                },
            ]
            try:
                resp = await llm_backend.chat(prompt, tools=None, temperature=0.15)
                candidate = (resp.content or "").strip()
                # Strip accidental outer ```markdown ... ``` fence
                candidate = re.sub(r"^```(?:markdown|md)?\s*\n", "", candidate, flags=re.I)
                candidate = re.sub(r"\n```\s*$", "", candidate).strip()
                if len(candidate) >= 60 and "#" in candidate:
                    write_project_md(path.parent, candidate)
                    return candidate
            except Exception as exc:
                log.warning("LLM PROJECT.md consolidation failed, using deterministic merge: %s", exc)

    merged = _deterministic_merge(
        existing,
        project_name=project_name,
        workspace_dir=str(path.parent),
        recent_messages=recent_messages,
        tool_summary=tool_summary,
    )
    write_project_md(path.parent, merged)
    return merged
