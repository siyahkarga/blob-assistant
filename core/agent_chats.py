"""
Blob Assistant — other coding agents' chats in their own sidebar section, imported only when you ask.

Each agent keeps its chats in its own files. Importing reads the list once (title, folder, time) and keeps it in
Blob Assistant; the chats themselves stay where they are and are never changed, copied or moved. Opening one reads
it from the agent's files at that moment; continuing one opens the agent itself in a terminal.

Another agent is one more entry in AGENTS with its own readers (core/claude_code.py, core/agent_readers.py).
"""

from __future__ import annotations

import os
import platform
import shlex
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core import agent_readers as rd
from core import claude_code


def _claude_list() -> list[dict[str, Any]]:
    return [
        {"id": x["id"], "title": x["title"], "cwd": x["cwd"], "mtime": x["mtime"], "pinned": bool(x.get("pinned"))}
        for x in claude_code.list_sessions()
    ]


# label, the command that continues a chat (and its arguments), and the readers
AGENTS: dict[str, dict[str, Any]] = {
    "claude_code": {"label": "Claude Code", "exe": "claude", "args": lambda cid: ["--resume", cid],
                    "available": lambda: claude_code.projects_root().is_dir(), "list": _claude_list,
                    "transcript": claude_code.transcript, "image": claude_code.image},
    "codex": {"label": "Codex", "exe": "codex", "args": lambda cid: ["resume", cid],
              "available": rd.codex_available, "list": rd.codex_list, "transcript": rd.codex_transcript,
              "image": rd.codex_image},
    "antigravity": {"label": "Antigravity", "exe": "agy", "args": lambda cid: ["--conversation", cid],
                    "available": rd.antigravity_available, "list": rd.antigravity_list,
                    "transcript": rd.antigravity_transcript},
    "opencode": {"label": "OpenCode", "exe": "opencode", "args": lambda cid: ["-s", cid],
                 "available": rd.opencode_available, "list": rd.opencode_list, "transcript": rd.opencode_transcript},
}


def available(agent: str) -> bool:
    try:
        return bool(AGENTS[agent]["available"]())
    except (KeyError, OSError):
        return False


def list_chats(agent: str) -> list[dict[str, Any]]:
    """[{id, title, cwd, mtime}], newest first."""
    try:
        items = AGENTS[agent]["list"]()
    except (KeyError, OSError):
        return []
    return sorted(items, key=lambda x: x.get("mtime") or 0, reverse=True)


def transcript(agent: str, cid: str, limit: int = 300) -> dict[str, Any] | None:
    try:
        return AGENTS[agent]["transcript"](cid, limit)
    except (KeyError, OSError):
        return None


def image(agent: str, cid: str, ref: str, n: int) -> tuple[bytes, str] | None:
    """A picture shown in a chat (one you attached, or one a tool gave back); `ref` names where it is stored."""
    reader = AGENTS.get(agent, {}).get("image")
    if not reader:
        return None
    try:
        return reader(cid, ref, n)
    except (OSError, ValueError):
        return None


def resume_args(agent: str, cid: str) -> list[str]:
    return list(AGENTS[agent]["args"](cid)) if agent in AGENTS else []


def base_folder(cwd: str) -> str:
    """The project folder a chat belongs to (a chat in one of its worktrees counts as the project's)."""
    c = (cwd or "").rstrip("/")
    for marker in ("/.claude/worktrees/", "/.git/worktrees/"):
        if marker in c + "/":
            c = (c + "/").split(marker, 1)[0]
    return c


def snapshot(agent: str) -> dict[str, Any]:
    """What importing keeps: every chat with its folder, and whether that folder is still there."""
    items = []
    exists: dict[str, bool] = {}
    for it in list_chats(agent):
        base = base_folder(it["cwd"])
        if base not in exists:
            exists[base] = bool(base) and Path(base).is_dir()
        items.append({**it, "base": base, "folder_exists": exists[base]})
    return {"imported_at": datetime.now(timezone.utc).isoformat(), "items": items}


def find_exe(name: str) -> str:
    """An agent's command: on PATH, or where its installers / desktop apps put it (the app may start with a short PATH)."""
    exe = shutil.which(name)
    if exe:
        return exe
    home = Path.home()
    is_win = platform.system() == "Windows"
    is_mac = platform.system() == "Darwin"
    exts = (".exe", ".cmd", ".bat", "") if is_win else ("",)
    cands: list[Path] = []
    if is_win:
        appdata = Path(os.environ.get("APPDATA") or (home / "AppData" / "Roaming"))
        localapp = Path(os.environ.get("LOCALAPPDATA") or (home / "AppData" / "Local"))
        progfiles = Path(os.environ.get("ProgramFiles") or r"C:\Program Files")
        bases = [
            appdata / "npm",
            localapp / "pnpm",
            localapp / "Volta" / "bin",
            home / "scoop" / "shims",
            home / ".cargo" / "bin",
            home / ".local" / "bin",
            home / ".claude" / "local",
            home / f".{name}" / "local",
            home / f".{name}" / "bin",
            home / ".bun" / "bin",
            localapp / "Programs" / name,
            localapp / "Programs" / "nodejs",
            localapp / "Microsoft" / "WinGet" / "Links",
            progfiles / "nodejs",
        ]
        for b in bases:
            for ext in exts:
                cands.append(b / f"{name}{ext}")
        # Desktop-app & VS Code extension bundled CLIs (Windows)
        if name == "codex":
            cands.append(home / ".codex" / "plugins" / ".plugin-appserver" / "codex.exe")
            cands += sorted((home / ".vscode" / "extensions").glob("openai.chatgpt-*/bin/*/codex.exe"), reverse=True)
        elif name == "opencode":
            cands += sorted((appdata / "ai.opencode.desktop" / "cli").glob("*/opencode-cli.exe"), reverse=True)
            cands.append(localapp / "opencode" / "opencode-cli.exe")
            cands.append(home / ".opencode" / "bin" / "opencode-cli.exe")
        elif name == "claude":
            cands += sorted((appdata / "Claude" / "claude-code").glob("*/claude.exe"), reverse=True)
            cands += sorted((localapp / "Packages").glob("Claude_*/LocalCache/Roaming/Claude/claude-code/*/claude.exe"), reverse=True)
            cands += sorted((home / ".vscode" / "extensions").glob("anthropic.claude-code-*/resources/native-binary/claude.exe"), reverse=True)
    else:
        cands = [
            home / f".{name}/local/{name}",
            home / f".claude/local/{name}",
            home / f".local/bin/{name}",
            Path(f"/usr/local/bin/{name}"),
            Path(f"/opt/homebrew/bin/{name}"),
            home / f".npm-global/bin/{name}",
            home / f".bun/bin/{name}",
            home / f".cargo/bin/{name}",
            home / f".{name}/bin/{name}",
        ]
        cands += sorted(home.glob(f".nvm/versions/node/*/bin/{name}"), reverse=True)
        # Desktop-app & VS Code extension bundled CLIs (macOS / Linux)
        if name == "codex":
            cands.append(home / ".codex" / "plugins" / ".plugin-appserver" / "codex")
            cands += sorted((home / ".vscode" / "extensions").glob("openai.chatgpt-*/bin/*/codex"), reverse=True)
        elif name == "opencode":
            if is_mac:
                cands += sorted((home / "Library" / "Application Support" / "ai.opencode.desktop" / "cli").glob("*/opencode-cli"), reverse=True)
            else:
                xdg_cfg = Path(os.environ.get("XDG_CONFIG_HOME") or (home / ".config"))
                cands += sorted((xdg_cfg / "ai.opencode.desktop" / "cli").glob("*/opencode-cli"), reverse=True)
            cands.append(home / ".opencode" / "bin" / "opencode-cli")
        elif name == "claude":
            if is_mac:
                cands += sorted((home / "Library" / "Application Support" / "Claude" / "claude-code").glob("*/claude"), reverse=True)
            else:
                xdg_cfg = Path(os.environ.get("XDG_CONFIG_HOME") or (home / ".config"))
                cands += sorted((xdg_cfg / "Claude" / "claude-code").glob("*/claude"), reverse=True)
            cands += sorted((home / ".vscode" / "extensions").glob("anthropic.claude-code-*/resources/native-binary/claude"), reverse=True)
    for c in cands:
        try:
            if c.is_file():
                return str(c)
        except OSError:
            continue
    return ""


def resume_command(agent: str, item: dict[str, Any]) -> str:
    """The line to run yourself to continue the chat."""
    args = " ".join(shlex.quote(a) for a in resume_args(agent, item["id"]))
    cmd = f"{AGENTS[agent]['exe']} {args}"
    cwd = item.get("cwd") or ""
    return f"cd {shlex.quote(cwd)} && {cmd}" if cwd else cmd


def open_in_terminal(agent: str, item: dict[str, Any]) -> str:
    """Open this computer's terminal app in the chat's folder, continuing the chat in the agent; "" when started,
    else why not (the command can still be copied)."""
    cwd = item.get("cwd") or ""
    if not cwd or not Path(cwd).is_dir():
        return "the chat's folder no longer exists"
    exe = find_exe(AGENTS[agent]["exe"])
    if not exe:
        return f"{AGENTS[agent]['label']} (the `{AGENTS[agent]['exe']}` command) was not found on this computer"
    args = resume_args(agent, item["id"])
    system = platform.system()
    # a command installed with npm needs `node` from the same folder
    path_env = f"PATH={Path(exe).parent}{os.pathsep}{os.environ.get('PATH', '')}"
    try:
        if system == "Darwin":
            line = f"cd {shlex.quote(cwd)} && {shlex.quote(exe)} {' '.join(shlex.quote(a) for a in args)}"
            line = line.replace("\\", "\\\\").replace('"', '\\"')
            subprocess.Popen(["osascript", "-e", f'tell application "Terminal" to do script "{line}"',
                              "-e", 'tell application "Terminal" to activate'])
            return ""
        if system == "Windows":
            subprocess.Popen(["cmd", "/c", "start", "", "cmd", "/k", exe, *args], cwd=cwd)  # "" = window title
            return ""
        run = ["env", path_env, exe, *args]
        for term, targs in (
            ("gnome-terminal", ["--working-directory", cwd, "--", *run]),
            ("konsole", ["--workdir", cwd, "-e", *run]),
            ("xfce4-terminal", ["--working-directory", cwd, "-x", *run]),
            ("kitty", ["--directory", cwd, *run]),
            ("alacritty", ["--working-directory", cwd, "-e", *run]),
            ("x-terminal-emulator", ["-e", *run]),
        ):
            term_exe = shutil.which(term)
            if term_exe:
                subprocess.Popen([term_exe, *targs], cwd=cwd, start_new_session=True,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return ""
        return "no terminal app was found"
    except OSError as exc:
        return str(exc)
