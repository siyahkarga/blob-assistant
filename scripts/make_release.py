#!/usr/bin/env python3
"""
Blob Assistant — build the public (GitHub) release tree from this working copy.

  * Copies ONLY an explicit allow-list of program files (no project folders, notes, designs,
    databases, caches or agent artifacts).
  * Fails if anything personal is found: your home/user name, private paths, your owner name,
    private persona ids, API keys/tokens, private-key blocks — or extra persona files.
  * Optionally initialises a git repository with a version tag (it never pushes).

Usage:
  python scripts/make_release.py                       # → <data_dir>/../release/blob-assistant
  python scripts/make_release.py --out /path/to/dir --git
  python scripts/make_release.py --check-only          # only scan this working copy
"""

from __future__ import annotations

import argparse
import getpass
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config.settings import settings  # noqa: E402
from core.version import __version__  # noqa: E402

INCLUDE = [
    "main.py",
    "requirements.txt",
    "README.md",
    "LICENSE",
    "CHANGELOG.md",
    "install.sh",
    "install.ps1",
    ".gitignore",
    "capabilities",
    "channels",
    "config",
    "core",
    "memory",
    "voice",
    "web",
    "integrations",
    "docs",
    "scripts",
    "tests",
]
EXCLUDE_NAMES = {"__pycache__", ".pytest_cache", "local_config.yaml", ".DS_Store"}
EXCLUDE_SUFFIXES = {".pyc", ".pyo", ".sqlite3", ".sqlite3-wal", ".sqlite3-shm", ".log", ".key", ".blend", ".blend1"}
TEXT_SUFFIXES = {
    ".py", ".js", ".html", ".css", ".json", ".yaml", ".yml", ".md", ".sh", ".ps1", ".txt", ".toml", ".svg", ".desktop", "",
}
ALLOWED_PERSONAS = {"ass.yaml", "age.yaml"}

SECRET_PATTERNS = [
    r"sk-ant-[A-Za-z0-9_-]{20,}",
    r"sk-proj-[A-Za-z0-9_-]{20,}",
    r"sk-or-v1-[A-Za-z0-9]{20,}",
    r"\bsk-[A-Za-z0-9]{32,}",
    r"AIza[0-9A-Za-z_-]{30,}",
    r"ghp_[A-Za-z0-9]{30,}",
    r"github_pat_[A-Za-z0-9_]{20,}",
    r"xai-[A-Za-z0-9]{30,}",
    r"gsk_[A-Za-z0-9]{30,}",
    r"hf_[A-Za-z0-9]{30,}",
    r"AKIA[0-9A-Z]{16}",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    r"\b\d{9,10}:AA[0-9A-Za-z_-]{30,}",  # Telegram bot token
]


def personal_patterns() -> list[str]:
    pats = []
    user = getpass.getuser()
    home_name = Path.home().name
    for name in {user, home_name}:
        if name and len(name) >= 4:
            pats.append(re.escape(name))
    owner = str(settings.get("app.owner_name", "") or "").strip()
    if owner and owner.lower() not in ("user", "owner") and len(owner) >= 3:
        pats.append(rf"\b{re.escape(owner)}\b")
    # Extra private words (project names …) from ~/.my_assistant/config.yaml → release.forbidden_terms
    for extra in settings.get("release.forbidden_terms", []) or []:
        if str(extra).strip():
            pats.append(re.escape(str(extra).strip()))
    # Your private personas (files in ~/.my_assistant/personas that are not built-in): their commands/ids
    for pfile in (Path.home() / ".my_assistant" / "personas").glob("*.yaml"):
        if pfile.name not in ALLOWED_PERSONAS:
            pid = re.escape(pfile.stem)
            pats += [rf"(?<![\w/.-])/{pid}\b", rf"\bpersona[:_]{pid}\b", rf"[\"']{pid}[\"']"]
    return pats


def iter_files(base: Path):
    for item in INCLUDE:
        p = base / item
        if not p.exists():
            continue
        if p.is_file():
            yield p
            continue
        for f in sorted(p.rglob("*")):
            if f.is_file() and not any(part in EXCLUDE_NAMES for part in f.relative_to(base).parts):
                if f.suffix.lower() not in EXCLUDE_SUFFIXES:
                    yield f


def scan(base: Path) -> list[str]:
    problems: list[str] = []
    secret_re = re.compile("|".join(SECRET_PATTERNS))
    personal_re = re.compile("|".join(personal_patterns()), re.IGNORECASE)
    for f in iter_files(base):
        rel = f.relative_to(base)
        if rel.parts[:2] == ("config", "personas") and f.name not in ALLOWED_PERSONAS:
            problems.append(f"{rel}: private persona file must not be published")
        if f.suffix.lower() not in TEXT_SUFFIXES:
            continue
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            if secret_re.search(line):
                problems.append(f"{rel}:{lineno}: possible secret → {line.strip()[:100]}")
            m = personal_re.search(line)
            if m:
                problems.append(f"{rel}:{lineno}: personal data '{m.group(0)}' → {line.strip()[:100]}")
    return problems


def build(out: Path, with_git: bool, author: str = "") -> None:
    # An existing release repo keeps its history: the new version becomes the next commit on top of it
    kept_git: Path | None = None
    if out.exists() and (out / ".git").is_dir():
        kept_git = out.parent / f".{out.name}.git-keep"
        if kept_git.exists():
            shutil.rmtree(kept_git)
        shutil.move(str(out / ".git"), str(kept_git))
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    if kept_git is not None:
        shutil.move(str(kept_git), str(out / ".git"))
    count = 0
    for f in iter_files(ROOT):
        dst = out / f.relative_to(ROOT)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, dst)
        count += 1
    problems = scan(out)
    if problems:
        print(f"❌ Release blocked — {len(problems)} problem(s):")
        for p in problems[:200]:
            print("   ", p)
        for item in out.iterdir():  # never publishable; the git history (if any) stays
            if item.name != ".git":
                shutil.rmtree(item) if item.is_dir() else item.unlink()
        raise SystemExit(1)
    print(f"✅ Clean release tree with {count} files: {out}")
    if with_git:
        if not (out / ".git").is_dir():
            subprocess.run(["git", "init", "-q", "-b", "main"], cwd=out, check=True)
        subprocess.run(["git", "add", "-A"], cwd=out, check=True)
        ident: list[str] = []
        m = re.match(r"^\s*(.+?)\s*<([^>]+)>\s*$", author or "")
        if m:
            ident = ["-c", f"user.name={m.group(1)}", "-c", f"user.email={m.group(2)}"]
        subprocess.run(
            ["git", *ident, "commit", "-q", "-m", f"Blob Assistant v{__version__}"],
            cwd=out,
            check=True,
        )
        subprocess.run(["git", "tag", f"v{__version__}"], cwd=out, check=True)
        print(f"✅ committed with tag v{__version__} (not pushed)")


def main() -> None:
    ap = argparse.ArgumentParser(description="Build the public Blob Assistant release tree")
    ap.add_argument("--out", default="", help="output folder (default: <data_dir>/../release/blob-assistant)")
    ap.add_argument("--git", action="store_true", help="initialise a git repo + version tag in the output")
    ap.add_argument("--check-only", action="store_true", help="only scan the allow-listed files of this working copy")
    ap.add_argument("--author", default="", help='commit identity, e.g. "Name <id+user@users.noreply.github.com>"')
    args = ap.parse_args()
    if args.check_only:
        problems = scan(ROOT)
        if problems:
            print(f"❌ {len(problems)} problem(s):")
            for p in problems[:300]:
                print("   ", p)
            raise SystemExit(1)
        print("✅ No personal data or secrets in the files that would be published.")
        return
    out = Path(args.out).expanduser() if args.out else Path(settings.get("app.data_dir")).parent / "release" / "blob-assistant"
    build(out, args.git, args.author)


if __name__ == "__main__":
    main()
