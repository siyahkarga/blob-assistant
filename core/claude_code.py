"""
Blob Assistant — your Claude Code chats inside your projects.

Claude Code keeps each chat as one JSON-lines file under ~/.claude/projects/<folder>/<session id>.jsonl (or under
$CLAUDE_CONFIG_DIR). This module only reads those files: it never changes, copies or moves them. For the sidebar it
needs a title, the folder the chat ran in and when it was last used; for that it reads the start of each file and
looks for the latest title, and remembers the answer until the file changes (chat files can be over a gigabyte).
"""

from __future__ import annotations

import json
import mmap
import os
import re
import threading
from collections import deque
from pathlib import Path
from typing import Any

_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
# Blocks Claude Code or the app adds to your message (not your words)
_CONTEXT = re.compile(
    r"<(system-reminder|artifact-view-context|preview-annotation-context|ide_selection|ide_opened_file|ide_diagnostics"
    r"|in-app-browser-context)"
    r"\b[^>]*>.*?</\1>",
    re.S,
)
_PASTE_TAG = re.compile(r"</?pasted_content\b[^>]*>")
_TAG = lambda name: re.compile(rf"<{name}>(.*?)</{name}>", re.S)  # noqa: E731
_CMD_NAME, _CMD_ARGS, _BASH_IN = _TAG("command-name"), _TAG("command-args"), _TAG("bash-input")
# Whole messages the system writes in your name: background-task notices, command output, interruptions
_NOT_YOURS = ("<task-notification", "<local-command", "Caveat:", "<bash-stdout", "<bash-stderr",
              "<user-prompt-submit-hook", "[Request interrupted", "<cross-session-message", "<side-sessions-event",
              "<ci-monitor-event", "<teammate-message", "<agent-notification", "<scheduled-task", "<channel-message")
_HEAD_BYTES = 512 * 1024
_TAIL_BYTES = 4 * 1024 * 1024
_cache: dict[str, dict[str, Any]] = {}
_lock = threading.Lock()


def projects_root() -> Path:
    base = os.environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude")
    return Path(base).expanduser() / "projects"


def is_session_id(sid: str) -> bool:
    return bool(_UUID.match(sid or ""))


def _clean_prompt(text: str) -> str:
    """Your own words in a user line: "" for lines the system wrote in your name."""
    t = _CONTEXT.sub("", text or "").strip()
    if not t or t.startswith(_NOT_YOURS):
        return ""
    if "<command-name>" in t:  # a slash command you typed
        name = (_CMD_NAME.search(t).group(1) if _CMD_NAME.search(t) else "").strip()
        args = (_CMD_ARGS.search(t).group(1) if _CMD_ARGS.search(t) else "").strip()
        return f"{name} {args}".strip()
    if t.startswith("<bash-input>"):  # a `!` shell command you ran
        m = _BASH_IN.search(t)
        return f"! {m.group(1).strip()}" if m else ""
    return _PASTE_TAG.sub("", t).strip()


def _user_text(msg: dict[str, Any]) -> str:
    content = (msg.get("message") or {}).get("content")
    if isinstance(content, str):
        return _clean_prompt(content)
    if isinstance(content, list):
        parts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
        return _clean_prompt("\n".join(p for p in parts if p))
    return ""


def _line_at(mm: mmap.mmap, pos: int) -> dict[str, Any] | None:
    start = mm.rfind(b"\n", 0, pos) + 1
    end = mm.find(b"\n", pos)
    if end < 0:
        end = len(mm)
    try:
        return json.loads(mm[start:end])
    except ValueError:
        return None


def _latest_in(mm: mmap.mmap, key: bytes, typ: str, field: str, lo: int, hi: int) -> str:
    while True:
        pos = mm.rfind(key, lo, hi)
        if pos < 0:
            return ""
        obj = _line_at(mm, pos)
        if obj and obj.get("type") == typ and isinstance(obj.get(field), str):
            return obj[field].strip()
        hi = pos


def _latest(mm: mmap.mmap, key: bytes, typ: str, field: str, lo: int = 0) -> tuple[str, int]:
    """The value of the last `typ` line after byte `lo` (searching back from the end); ("", -1) when there is none."""
    hi = len(mm)
    while True:
        pos = mm.rfind(key, lo, hi)
        if pos < 0:
            return "", -1
        obj = _line_at(mm, pos)
        if obj and obj.get("type") == typ and isinstance(obj.get(field), str):
            return obj[field].strip(), pos
        hi = pos


def _read_meta(path: Path) -> dict[str, Any]:
    st = path.stat()
    meta: dict[str, Any] = {
        "id": path.stem,
        "file": str(path),
        "size": st.st_size,
        "mtime": st.st_mtime,
        "cwd": "",
        "title": "",
        "first_prompt": "",
        "started": "",
    }
    if st.st_size == 0:
        return meta
    with open(path, "rb") as fh:
        head = fh.read(_HEAD_BYTES)
    lines = head.split(b"\n")
    if len(head) == _HEAD_BYTES:
        lines = lines[:-1]  # the last one is cut off
    for raw in lines:
        if not raw.strip():
            continue
        try:
            obj = json.loads(raw)
        except ValueError:
            continue
        typ = obj.get("type")
        if not meta["cwd"] and isinstance(obj.get("cwd"), str):
            meta["cwd"] = obj["cwd"]
        if not meta["started"] and isinstance(obj.get("timestamp"), str):
            meta["started"] = obj["timestamp"]
        if (typ == "user" and not meta["first_prompt"] and not obj.get("isMeta") and not obj.get("isSidechain")
                and not obj.get("isCompactSummary")):
            meta["first_prompt"] = _user_text(obj)[:300]
        if meta["cwd"] and meta["first_prompt"] and meta["started"]:
            break
    with open(path, "rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as mm:
        # Claude Code writes the title (and a moved folder) again near the end of the file whenever the chat is
        # used, so the last few MB are enough; the start covers a chat that was titled once and never reopened
        tail = max(0, len(mm) - _TAIL_BYTES)
        custom, _ = _latest(mm, b'"customTitle"', "custom-title", "customTitle", tail)
        ai = "" if custom else _latest(mm, b'"aiTitle"', "ai-title", "aiTitle", tail)[0]
        moved, _ = _latest(mm, b'"relocatedCwd"', "relocated", "relocatedCwd", tail)
        if tail and not custom and not ai:
            head_end = min(len(mm), _HEAD_BYTES)
            custom = _latest_in(mm, b'"customTitle"', "custom-title", "customTitle", 0, head_end)
            ai = "" if custom else _latest_in(mm, b'"aiTitle"', "ai-title", "aiTitle", 0, head_end)
    if moved:
        meta["cwd"] = moved
    meta["title"] = custom or ai or (meta["first_prompt"].splitlines()[0][:90] if meta["first_prompt"] else "")
    return meta


def list_sessions() -> list[dict[str, Any]]:
    """Every Claude Code chat on this computer, newest first (no messages, just what the sidebar shows)."""
    root = projects_root()
    if not root.is_dir():
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for f in root.glob("*/*.jsonl"):
        if not is_session_id(f.stem):
            continue
        try:
            st = f.stat()
        except OSError:
            continue
        key = str(f)
        seen.add(key)
        with _lock:
            hit = _cache.get(key)
        if not hit or hit["size"] != st.st_size or hit["mtime"] != st.st_mtime:
            try:
                hit = _read_meta(f)
            except (OSError, ValueError):
                continue
            with _lock:
                _cache[key] = hit
        if hit.get("cwd"):
            out.append(hit)
    with _lock:
        for k in [k for k in _cache if k not in seen]:
            _cache.pop(k, None)
    out.sort(key=lambda m: m["mtime"], reverse=True)
    return [{k: v for k, v in m.items() if k != "file"} for m in out]


def find_session(sid: str) -> dict[str, Any] | None:
    if not is_session_id(sid):
        return None
    root = projects_root()
    for f in root.glob(f"*/{sid}.jsonl"):
        try:
            return {**_read_meta(f), "file": str(f)}
        except (OSError, ValueError):
            return None
    return None


def transcript(sid: str, limit: int = 300) -> dict[str, Any] | None:
    """The chat's own messages (yours and Claude's text; tool calls as short notes), the last `limit` of them."""
    meta = find_session(sid)
    if not meta:
        return None
    msgs: deque = deque(maxlen=max(10, min(limit, 2000)))
    total = 0
    with open(meta["file"], "rb") as fh:
        for raw in fh:
            if b'"type":"user"' not in raw and b'"type":"assistant"' not in raw:
                continue
            if b'"isSidechain":true' in raw:
                continue
            if len(raw) > 400_000 and b'"tool_result"' in raw:
                continue  # a large tool output: not a message
            try:
                obj = json.loads(raw)
            except ValueError:
                continue
            typ = obj.get("type")
            ts = obj.get("timestamp") or ""
            if typ == "user":
                if obj.get("isMeta"):
                    continue
                if obj.get("isCompactSummary"):
                    # Claude Code ran out of room and summarised the chat so far: a note, not your message
                    content = (obj.get("message") or {}).get("content")
                    text = content if isinstance(content, str) else "\n".join(
                        b.get("text", "") for b in content or [] if isinstance(b, dict) and b.get("type") == "text")
                    msgs.append({"role": "summary", "text": (text or "").strip()[:60000], "ts": ts})
                    continue
                text = _user_text(obj)
                if not text:
                    continue
                msgs.append({"role": "user", "text": text[:20000], "ts": ts})
                total += 1
            elif typ == "assistant":
                m = obj.get("message") or {}
                blocks = m.get("content") if isinstance(m.get("content"), list) else []
                text = "\n".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text").strip()
                tools = [b.get("name", "") for b in blocks if isinstance(b, dict) and b.get("type") == "tool_use"]
                if not text and not tools:
                    continue
                mid = m.get("id") or ""
                last = msgs[-1] if msgs else None
                # One reply is often stored as several lines (one per block): keep it as one message
                if last and last["role"] == "assistant" and mid and last.get("mid") == mid:
                    if text:
                        last["text"] = (last["text"] + "\n\n" + text).strip()[:20000]
                    last["tools"] += [t for t in tools if t]
                    continue
                if last and last["role"] == "assistant" and not text and not last["text"]:
                    last["tools"] += [t for t in tools if t]
                    continue
                msgs.append({"role": "assistant", "text": text[:20000], "tools": [t for t in tools if t], "ts": ts, "mid": mid})
                total += 1
    items = [{k: v for k, v in x.items() if k != "mid"} for x in msgs]
    return {
        "id": meta["id"],
        "title": meta["title"],
        "cwd": meta["cwd"],
        "messages": items,
        "omitted": max(0, total - len(items)),
    }
