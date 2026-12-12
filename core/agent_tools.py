"""
One tool call of another agent's chat (Claude Code, Codex, OpenCode, …) as the read-only chat view shows it:
what kind of step it was, its name, one line saying what it did (the command, the file, the search) and the start
of what came back. Shared by every agent reader, so the view groups steps the same way for all of them
("Ran 2 commands, read 3 files, and 2 more actions").
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

RESULT_CHARS = 1500
DETAIL_CHARS = 300

# The last part of a tool's name, lower case → the kind the view counts it as
_KINDS = {
    "command": ("bash", "shell", "local_shell", "local_shell_call", "exec_command", "commandexecution", "run_command",
                "powershell", "terminal", "run_in_terminal", "execute", "exec", "run"),
    "read": ("read", "view", "notebookread", "read_file", "readfile", "imageview", "image", "cat", "open_file"),
    "search": ("grep", "glob", "ls", "list", "find", "search", "codebase_search", "toolsearch", "list_dir",
               "search_files", "find_files", "list_files"),
    "edit": ("edit", "write", "multiedit", "notebookedit", "patch", "apply_patch", "filechange", "create_file",
             "str_replace", "str_replace_editor", "write_file", "edit_file", "replace"),
    "web": ("webfetch", "websearch", "fetch", "web_search", "web_fetch", "navigate", "browser"),
    "agent": ("agent", "task", "sendmessage", "send_message", "spawn_agent", "subagentactivity", "collabagenttoolcall"),
    "plan": ("todowrite", "update_plan", "todo", "todoread"),
}
_KIND_OF = {name: kind for kind, names in _KINDS.items() for name in names}

# Which argument says best what the step did, in order of preference
_DETAIL_KEYS = ("command", "cmd", "file_path", "filePath", "path", "notebook_path", "pattern", "query", "url",
                "description", "prompt", "to", "skill", "name", "title")


def _base(name: str) -> str:
    n = (name or "").strip()
    if n.startswith("mcp__"):
        n = n.split("__")[-1]
    return n.lower()


def display_name(name: str) -> str:
    """mcp__Claude_Browser__navigate → Claude_Browser · navigate; other names stay as they are."""
    n = (name or "").strip() or "tool"
    if n.startswith("mcp__"):
        bits = [b for b in n.split("__")[1:] if b]
        return " · ".join(bits) or n
    return n


def kind_of(name: str) -> str:
    n = (name or "").strip()
    if n.startswith("mcp__"):
        server = n.split("__")[1].lower() if n.count("__") >= 2 else ""
        if "browser" in server or "chrome" in server or "playwright" in server:
            return "browser"
    b = _base(name)
    if b in _KIND_OF:
        return _KIND_OF[b]
    if "memory" in b:
        return "memory"
    for kind, names in _KINDS.items():
        if any(b.startswith(x) for x in names if len(x) > 3):
            return kind
    return "other"


def _one_line(text: Any, n: int = DETAIL_CHARS) -> str:
    t = " ".join(str(text or "").split())
    return t if len(t) <= n else t[: n - 1] + "…"


def detail_of(inp: Any) -> str:
    """The one line that says what a step did: the command, the file, the pattern…"""
    if isinstance(inp, str):
        return _one_line(inp)
    if not isinstance(inp, dict):
        return ""
    for key in _DETAIL_KEYS:
        val = inp.get(key)
        if isinstance(val, (list, tuple)) and val and all(isinstance(v, str) for v in val):
            val = " ".join(val)
        if isinstance(val, str) and val.strip():
            return _one_line(val)
    for val in inp.values():
        if isinstance(val, str) and val.strip():
            return _one_line(val)
    return ""


def result_text(content: Any) -> str:
    """The start of what a step gave back (text only; pictures are shown apart)."""
    if content is None:
        return ""
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        bits = []
        for b in content:
            if isinstance(b, dict) and b.get("type") == "text":
                bits.append(str(b.get("text") or ""))
            elif isinstance(b, str):
                bits.append(b)
        text = "\n".join(bits)
    elif isinstance(content, dict):
        text = str(content.get("text") or content.get("output") or "") or json.dumps(content, ensure_ascii=False)[:RESULT_CHARS]
    else:
        text = str(content)
    text = text.strip()
    return text if len(text) <= RESULT_CHARS else text[:RESULT_CHARS].rstrip() + "\n…"


def tool_item(name: str, inp: Any = None, *, result: Any = None, error: bool = False, detail: str = "") -> dict[str, Any]:
    item: dict[str, Any] = {
        "name": display_name(name),
        "kind": kind_of(name),
        "detail": _one_line(detail) if detail else detail_of(inp),
    }
    out = result_text(result)
    if out:
        item["result"] = out
    if error:
        item["error"] = True
    return item


def iso_time(value: Any) -> str:
    """A time as ISO text: milliseconds or seconds since 1970, or text that already is a date."""
    if value in (None, ""):
        return ""
    if isinstance(value, (int, float)):
        v = float(value)
        if v > 1e14:  # microseconds
            v /= 1e6
        elif v > 1e11:  # milliseconds
            v /= 1e3
        try:
            return datetime.fromtimestamp(v, timezone.utc).isoformat().replace("+00:00", "Z")
        except (OverflowError, OSError, ValueError):
            return ""
    return str(value)
