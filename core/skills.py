"""
Blob Assistant — Agent Skills (SKILL.md, the open format shared by Claude Code, Codex, OpenCode, pi, Hermes …).

A skill is a folder with a `SKILL.md`:

    ---
    name: release-notes            # lowercase letters, digits and hyphens, at most 64 characters
    description: Write release notes from the git log. Use when the user asks for a changelog or release notes.
    ---
    # Release notes
    1. Run `git log --oneline <last-tag>..HEAD` …

plus any helper files next to it (scripts/, references/, templates …).

Only each skill's name and description go into the system prompt. The model calls `load_skill(name)` to read the full
instructions when a task matches, and the user can invoke one directly by starting a message with `/<name>`.

Where skills are found (the first folder with a given name wins):
  1. the project:  <project>/.agents/skills/<name>/SKILL.md, <project>/.claude/skills/<name>/SKILL.md
  2. the user:     ~/.my_assistant/skills/<name>/SKILL.md, ~/.agents/skills/<name>/SKILL.md
  3. extra folders from `skills.extra_dirs`
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from config.settings import settings

log = logging.getLogger("my_assistant.skills")

NAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$")
_FRONT_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", re.S)


@dataclass
class Skill:
    name: str
    description: str
    path: Path  # the SKILL.md
    source: str  # project | user | extra
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def folder(self) -> Path:
        return self.path.parent

    def body(self) -> str:
        text = self.path.read_text(encoding="utf-8", errors="replace")
        m = _FRONT_RE.match(text)
        return (m.group(2) if m else text).strip()

    def files(self, limit: int = 40) -> list[str]:
        out: list[str] = []
        for p in sorted(self.folder.rglob("*")):
            if p.is_file() and p != self.path and not any(part.startswith(".") for part in p.relative_to(self.folder).parts):
                out.append(str(p.relative_to(self.folder)))
                if len(out) >= limit:
                    break
        return out

    def public(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "source": self.source,
            "path": str(self.path),
            "folder": str(self.folder),
        }


def user_skills_dir() -> Path:
    p = Path(settings.get("skills.user_dir", "~/.my_assistant/skills")).expanduser()
    return p


def _search_dirs(workspace_dir: str = "") -> list[tuple[Path, str]]:
    dirs: list[tuple[Path, str]] = []
    if workspace_dir:
        ws = Path(workspace_dir).expanduser()
        dirs += [(ws / ".agents" / "skills", "project"), (ws / ".claude" / "skills", "project")]
    dirs += [(user_skills_dir(), "user"), (Path("~/.agents/skills").expanduser(), "user")]
    for extra in settings.get("skills.extra_dirs", []) or []:
        if extra:
            dirs.append((Path(str(extra)).expanduser(), "extra"))
    return dirs


def parse_skill_file(path: Path, source: str = "user") -> Skill | None:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    m = _FRONT_RE.match(text)
    if not m:
        return None
    try:
        front = yaml.safe_load(m.group(1)) or {}
    except Exception as exc:
        log.info("Skipping %s: bad frontmatter (%s)", path, exc)
        return None
    if not isinstance(front, dict):
        return None
    name = str(front.get("name") or path.parent.name).strip()
    desc = " ".join(str(front.get("description") or "").split())
    if not NAME_RE.match(name) or not desc:
        log.info("Skipping %s: needs a valid `name` and a `description`", path)
        return None
    return Skill(name=name, description=desc[:1024], path=path, source=source, meta=front)


_cache: dict[str, tuple[float, list[Skill]]] = {}


def discover(workspace_dir: str = "", *, max_age_s: float = 5.0) -> list[Skill]:
    key = str(workspace_dir or "")
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < max_age_s:
        return hit[1]
    found: dict[str, Skill] = {}
    for base, source in _search_dirs(workspace_dir):
        if not base.is_dir():
            continue
        try:
            entries = sorted(base.iterdir())
        except OSError:
            continue
        for d in entries:
            sk = d / "SKILL.md"
            if d.is_dir() and sk.is_file():
                s = parse_skill_file(sk, source)
                if s and s.name not in found:
                    found[s.name] = s
    skills = sorted(found.values(), key=lambda s: s.name)
    _cache[key] = (time.monotonic(), skills)
    return skills


def get(name: str, workspace_dir: str = "") -> Skill | None:
    n = (name or "").strip().lstrip("/").lower()
    for s in discover(workspace_dir):
        if s.name == n:
            return s
    return None


def prompt_section(workspace_dir: str = "", *, is_local: bool = False) -> str:
    skills = discover(workspace_dir)
    if not skills:
        return ""
    limit, cap = (15, 140) if is_local else (40, 260)
    lines = [
        "## Skills",
        "Skills are saved procedures. When a task matches one, call `load_skill(name)` FIRST and follow its "
        "instructions (it also lists the skill's helper files).",
    ]
    for s in skills[:limit]:
        d = s.description if len(s.description) <= cap else s.description[: cap - 1] + "…"
        lines.append(f"- `{s.name}`: {d}")
    if len(skills) > limit:
        lines.append(f"- … and {len(skills) - limit} more (`load_skill` with an exact name).")
    return "\n".join(lines)


def save_skill(
    name: str, description: str, instructions: str, *, scope: str = "user", workspace_dir: str = "", overwrite: bool = False
) -> Skill:
    n = (name or "").strip().lower()
    if not NAME_RE.match(n):
        raise ValueError("name must be lowercase letters, digits and hyphens (at most 64 characters), e.g. `release-notes`")
    desc = " ".join((description or "").split())
    if not desc:
        raise ValueError("description is required: say what the skill does and when to use it")
    if scope == "project":
        if not workspace_dir:
            raise ValueError("no project folder in this chat; save the skill with scope='user'")
        base = Path(workspace_dir).expanduser() / ".agents" / "skills"
    else:
        base = user_skills_dir()
    folder = base / n
    path = folder / "SKILL.md"
    if path.exists() and not overwrite:
        raise ValueError(f"a skill named `{n}` already exists at {path}; pass overwrite=true to replace it")
    folder.mkdir(parents=True, exist_ok=True)
    front = yaml.safe_dump({"name": n, "description": desc[:1024]}, allow_unicode=True, sort_keys=False).strip()
    path.write_text(f"---\n{front}\n---\n\n{(instructions or '').strip()}\n", encoding="utf-8")
    _cache.clear()
    s = parse_skill_file(path, "project" if scope == "project" else "user")
    if not s:
        raise ValueError("the skill was written but could not be read back")
    return s


def match_invocation(text: str, workspace_dir: str = "") -> tuple[Skill, str] | None:
    """`/<skill-name> rest of the message` → (skill, rest)."""
    raw = (text or "").strip()
    if not raw.startswith("/"):
        return None
    head, _, rest = raw[1:].partition(" ")
    s = get(head, workspace_dir)
    return (s, rest.strip()) if s else None
