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
import platform
import re
import base64
import threading
from collections import OrderedDict, deque
from datetime import datetime
from pathlib import Path
from typing import Any

from core.agent_tools import result_text, tool_item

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
_HEAD_SCAN_BYTES = 16 * 1024 * 1024
_HEAD_SCAN_LINES = 200
_MAX_META_LINE = 8 * 1024 * 1024
_TAIL_BYTES = 4 * 1024 * 1024
_CWD_RE = re.compile(rb'"cwd"\s*:\s*("(?:\\.|[^"\\])*")')
_TS_RE = re.compile(rb'"timestamp"\s*:\s*"([^"]+)"')
_FRAC_RE = re.compile(r"(\.\d{6})\d+")
_cache: dict[str, dict[str, Any]] = {}
_lock = threading.Lock()


def projects_root() -> Path:
    base = os.environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude")
    return Path(base).expanduser() / "projects"


def desktop_sessions_root() -> Path:
    """Where Claude Desktop keeps local Claude Code session metadata (`isStarred` / pinned, title), read-only."""
    if os.environ.get("CLAUDE_DESKTOP_DIR"):
        return Path(os.environ["CLAUDE_DESKTOP_DIR"]).expanduser() / "claude-code-sessions"
    if os.environ.get("CLAUDE_CONFIG_DIR"):
        # Isolated config dir (e.g. tests or custom profile): never mix in the default Desktop profile
        return Path(os.environ["CLAUDE_CONFIG_DIR"]).expanduser() / "claude-code-sessions"
    system = platform.system()
    if system == "Darwin":
        return Path.home() / "Library" / "Application Support" / "Claude" / "claude-code-sessions"
    if system == "Windows":
        appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(appdata) / "Claude" / "claude-code-sessions"
    xdg = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(xdg).expanduser() / "Claude" / "claude-code-sessions"


def _desktop_session_flags() -> dict[str, dict[str, Any]]:
    """Map CLI session UUID -> {pinned, title} from Claude Desktop's `local_*.json` files (read-only)."""
    root = desktop_sessions_root()
    if not root.is_dir():
        return {}
    out: dict[str, dict[str, Any]] = {}
    seen_real: set[str] = set()
    try:
        candidates = list(root.rglob("local_*.json"))
    except OSError:
        return {}
    for f in candidates:
        try:
            real = str(f.resolve())
        except OSError:
            continue
        if real in seen_real:
            continue
        seen_real.add(real)
        try:
            data = json.loads(f.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        cid = str(data.get("cliSessionId") or data.get("lastAssistantCliSessionId") or "").strip()
        if not is_session_id(cid):
            continue
        pinned = bool(data.get("isStarred")) and not bool(data.get("isArchived"))
        title = str(data.get("title") or "").strip()
        prev = out.get(cid)
        if prev is None:
            out[cid] = {"pinned": pinned, "title": title}
        else:
            prev["pinned"] = prev["pinned"] or pinned
            if not prev["title"] and title:
                prev["title"] = title
    return out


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


def _parse_iso_ts(raw: str) -> float:
    s = _FRAC_RE.sub(r"\1", (raw or "").strip())
    if not s:
        return 0.0
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(s).timestamp()
    except ValueError:
        return 0.0


def _line_bounds(mm: mmap.mmap, pos: int) -> tuple[int, int]:
    start = mm.rfind(b"\n", 0, pos) + 1
    end = mm.find(b"\n", pos)
    if end < 0:
        end = len(mm)
    return start, end


def _line_at(mm: mmap.mmap, pos: int) -> dict[str, Any] | None:
    start, end = _line_bounds(mm, pos)
    try:
        return json.loads(mm[start:end])
    except ValueError:
        return None


def _latest_in(mm: mmap.mmap, key: bytes, typ: str, field: str, lo: int, hi: int) -> str:
    while hi > lo:
        pos = mm.rfind(key, lo, hi)
        if pos < 0:
            return ""
        start, end = _line_bounds(mm, pos)
        try:
            obj = json.loads(mm[start:end])
        except ValueError:
            obj = None
        if obj and obj.get("type") == typ and isinstance(obj.get(field), str):
            return obj[field].strip()
        if start <= lo:
            break
        hi = start - 1
    return ""


def _latest(mm: mmap.mmap, key: bytes, typ: str, field: str, lo: int = 0) -> tuple[str, int]:
    """The value of the last `typ` line after byte `lo` (searching back from the end); ("", -1) when there is none."""
    hi = len(mm)
    while hi > lo:
        pos = mm.rfind(key, lo, hi)
        if pos < 0:
            return "", -1
        start, end = _line_bounds(mm, pos)
        try:
            obj = json.loads(mm[start:end])
        except ValueError:
            obj = None
        if obj and obj.get("type") == typ and isinstance(obj.get(field), str):
            return obj[field].strip(), pos
        if start <= lo:
            break
        hi = start - 1
    return "", -1


def _latest_cwd(mm: mmap.mmap, lo: int = 0) -> str:
    """Fallback when the chat starts with oversized lines: find the last line carrying a string `cwd`."""
    hi = len(mm)
    while hi > lo:
        pos = mm.rfind(b'"cwd"', lo, hi)
        if pos < 0:
            return ""
        start, end = _line_bounds(mm, pos)
        raw = mm[start:end]
        if len(raw) <= _MAX_META_LINE:
            try:
                obj = json.loads(raw)
            except ValueError:
                obj = None
            if obj and isinstance(obj.get("cwd"), str) and obj["cwd"].strip():
                return obj["cwd"].strip()
        else:
            m = _CWD_RE.search(raw)
            if m:
                try:
                    val = json.loads(m.group(1))
                    if isinstance(val, str) and val.strip():
                        return val.strip()
                except ValueError:
                    pass
        if start <= lo:
            break
        hi = start - 1
    return ""


def _latest_activity(mm: mmap.mmap, lo: int = 0) -> float:
    """Timestamp of the last actual user/assistant message after byte `lo` (ignores background metadata touches)."""
    hi = len(mm)
    while hi > lo:
        pos = mm.rfind(b'"timestamp"', lo, hi)
        if pos < 0:
            return 0.0
        start, end = _line_bounds(mm, pos)
        raw = mm[start:end]
        if len(raw) <= _MAX_META_LINE:
            try:
                obj = json.loads(raw)
            except ValueError:
                obj = None
            if (obj and obj.get("type") in ("user", "assistant")
                    and not obj.get("isSidechain") and not obj.get("isMeta")
                    and isinstance(obj.get("timestamp"), str)):
                ts = _parse_iso_ts(obj["timestamp"])
                if ts > 0:
                    return ts
        elif ((b'"type":"user"' in raw or b'"type":"assistant"' in raw)
              and b'"isSidechain":true' not in raw and b'"isMeta":true' not in raw):
            m = _TS_RE.search(raw)
            if m:
                ts = _parse_iso_ts(m.group(1).decode("ascii", "ignore"))
                if ts > 0:
                    return ts
        if start <= lo:
            break
        hi = start - 1
    return 0.0


def _read_meta(path: Path) -> dict[str, Any]:
    st = path.stat()
    meta: dict[str, Any] = {
        "id": path.stem,
        "file": str(path),
        "size": st.st_size,
        "file_mtime": st.st_mtime,
        "mtime": st.st_mtime,
        "cwd": "",
        "title": "",
        "first_prompt": "",
        "started": "",
    }
    if st.st_size == 0:
        return meta
    # Read full lines from the start rather than a fixed byte slice: a chat whose first message carries a pasted
    # screenshot can easily exceed 512 KiB on one line and used to lose its `cwd` (dropping the whole chat).
    read_bytes = 0
    with open(path, "rb") as fh:
        for _ in range(_HEAD_SCAN_LINES):
            raw = fh.readline()
            if not raw:
                break
            read_bytes += len(raw)
            if not raw.strip():
                continue
            if len(raw) > _MAX_META_LINE:
                if not meta["cwd"]:
                    m = _CWD_RE.search(raw)
                    if m:
                        try:
                            val = json.loads(m.group(1))
                            if isinstance(val, str):
                                meta["cwd"] = val
                        except ValueError:
                            pass
                if not meta["started"]:
                    m = _TS_RE.search(raw)
                    if m:
                        meta["started"] = m.group(1).decode("ascii", "ignore")
                if read_bytes >= _HEAD_SCAN_BYTES:
                    break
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
            if read_bytes >= _HEAD_SCAN_BYTES:
                break
    with open(path, "rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as mm:
        # Claude Code writes the title (and a moved folder) again near the end of the file whenever the chat is
        # used, so the last few MB are enough; the start covers a chat that was titled once and never reopened.
        # Claude Code also appends metadata (cost-state, last-prompt, etc.) to old chats in the background, so
        # the chat's "last used" time comes from its last real message rather than the file's mtime.
        tail = max(0, len(mm) - _TAIL_BYTES)
        custom, _ = _latest(mm, b'"customTitle"', "custom-title", "customTitle", tail)
        ai = "" if custom else _latest(mm, b'"aiTitle"', "ai-title", "aiTitle", tail)[0]
        moved, _ = _latest(mm, b'"relocatedCwd"', "relocated", "relocatedCwd", tail)
        if tail and not custom and not ai:
            head_end = min(len(mm), max(_HEAD_BYTES, read_bytes))
            custom = _latest_in(mm, b'"customTitle"', "custom-title", "customTitle", 0, head_end)
            ai = "" if custom else _latest_in(mm, b'"aiTitle"', "ai-title", "aiTitle", 0, head_end)
        if not moved and not meta["cwd"]:
            meta["cwd"] = _latest_cwd(mm, tail) or (tail and _latest_cwd(mm, 0) or "")
        last_ts = _latest_activity(mm, tail)
        if not last_ts and tail:
            last_ts = _latest_activity(mm, max(0, len(mm) - _HEAD_SCAN_BYTES))
    if moved:
        meta["cwd"] = moved
    meta["mtime"] = last_ts or _parse_iso_ts(meta["started"]) or st.st_mtime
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
        if not hit or hit["size"] != st.st_size or hit.get("file_mtime") != st.st_mtime:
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
    desktop = _desktop_session_flags()
    out.sort(key=lambda m: m["mtime"], reverse=True)
    res: list[dict[str, Any]] = []
    for m in out:
        item = {k: v for k, v in m.items() if k not in ("file", "file_mtime")}
        df = desktop.get(item["id"])
        if df:
            if df.get("pinned"):
                item["pinned"] = True
            if not item.get("title") and df.get("title"):
                item["title"] = df["title"][:90]
        res.append(item)
    return res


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


_IMG_NOTE = re.compile(r"\[Image(?:: source: [^\]\n]+| #\d+)\]\s*")
_TOOL_ID = re.compile(rb'"tool_use_id":"([^"]+)"')
_BIG_LINE = 400_000


def _line_images(obj: dict[str, Any]) -> tuple[list[int], dict[str, list[int]]]:
    """Picture numbers in one stored line: those you attached, and those each tool gave back (by tool call id)."""
    content = (obj.get("message") or {}).get("content")
    yours: list[int] = []
    by_tool: dict[str, list[int]] = {}
    n = 0
    for b in content if isinstance(content, list) else []:
        if not isinstance(b, dict):
            continue
        if b.get("type") == "image":
            yours.append(n)
            n += 1
        elif b.get("type") == "tool_result" and isinstance(b.get("content"), list):
            for c in b["content"]:
                if isinstance(c, dict) and c.get("type") == "image":
                    by_tool.setdefault(str(b.get("tool_use_id") or ""), []).append(n)
                    n += 1
    return yours, by_tool


def transcript(sid: str, limit: int = 300) -> dict[str, Any] | None:
    """The chat as you saw it: your messages (with the pictures you attached), Claude's replies, and each tool step
    with what it did and the start of its output; the last `limit` messages."""
    meta = find_session(sid)
    if not meta:
        return None
    msgs: deque = deque(maxlen=max(10, min(limit, 2000)))
    pending: OrderedDict[str, dict[str, Any]] = OrderedDict()  # tool call id → its step, until its result arrives
    total = 0

    def _remember(tid: str, item: dict[str, Any]) -> None:
        pending[tid] = item
        while len(pending) > 400:
            pending.popitem(last=False)

    with open(meta["file"], "rb") as fh:
        for raw in fh:
            if b'"type":"user"' not in raw and b'"type":"assistant"' not in raw:
                continue
            if b'"isSidechain":true' in raw:
                continue
            if len(raw) > _BIG_LINE and b'"tool_result"' in raw and b'"type":"image"' not in raw:
                # a large tool output: not read whole; its step only learns that the output was long
                for tid in _TOOL_ID.findall(raw):
                    item = pending.pop(tid.decode(), None)
                    if item is not None:
                        item["result"] = "…"
                continue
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
                content = (obj.get("message") or {}).get("content")
                uuid = str(obj.get("uuid") or "")
                yours, by_tool = _line_images(obj)
                if isinstance(content, list):
                    for b in content:
                        if isinstance(b, dict) and b.get("type") == "tool_result":
                            tid = str(b.get("tool_use_id") or "")
                            item = pending.pop(tid, None)
                            if item is None:
                                continue
                            out = result_text(b.get("content"))
                            if out:
                                item["result"] = out
                            if b.get("is_error"):
                                item["error"] = True
                            if by_tool.get(tid) and uuid:
                                item["images"] = [{"u": uuid, "n": n} for n in by_tool[tid][:8]]
                text = _user_text(obj)
                if yours:
                    text = _IMG_NOTE.sub("", text).strip()
                if not text and not yours:
                    continue
                msg = {"role": "user", "text": text[:20000], "ts": ts}
                if yours and uuid:
                    msg["images"] = [{"u": uuid, "n": n} for n in yours[:12]]
                msgs.append(msg)
                total += 1
            elif typ == "assistant":
                m = obj.get("message") or {}
                blocks = m.get("content") if isinstance(m.get("content"), list) else []
                text = "\n".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text").strip()
                tools = []
                for b in blocks:
                    if isinstance(b, dict) and b.get("type") == "tool_use":
                        item = tool_item(str(b.get("name") or ""), b.get("input"))
                        if b.get("id"):
                            _remember(str(b["id"]), item)
                        tools.append(item)
                if not text and not tools:
                    continue
                mid = m.get("id") or ""
                last = msgs[-1] if msgs else None
                # One reply is often stored as several lines (one per block): keep it as one message
                if last and last["role"] == "assistant" and mid and last.get("mid") == mid:
                    if text:
                        last["text"] = (last["text"] + "\n\n" + text).strip()[:20000]
                    last["tools"] += tools
                    continue
                if last and last["role"] == "assistant" and not text:
                    last["tools"] += tools  # steps with no words in between are one line, as in Claude's app
                    continue
                msgs.append({"role": "assistant", "text": text[:20000], "tools": tools, "ts": ts, "mid": mid})
                total += 1
    items = [{k: v for k, v in x.items() if k != "mid"} for x in msgs]
    return {
        "id": meta["id"],
        "title": meta["title"],
        "cwd": meta["cwd"],
        "messages": items,
        "omitted": max(0, total - len(items)),
    }


_IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}


def image(sid: str, uuid: str, n: int) -> tuple[bytes, str] | None:
    """Picture number `n` of one stored line of a chat (one you attached, or one a tool gave back)."""
    meta = find_session(sid)
    if not meta or not _UUID.match(uuid or "") or n < 0:
        return None
    key = f'"uuid":"{uuid}"'.encode()
    with open(meta["file"], "rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as mm:
        pos = mm.find(key)
        if pos < 0:
            return None
        start = mm.rfind(b"\n", 0, pos) + 1
        end = mm.find(b"\n", pos)
        try:
            obj = json.loads(mm[start: end if end >= 0 else len(mm)])
        except ValueError:
            return None
    content = (obj.get("message") or {}).get("content")
    found = []
    for b in content if isinstance(content, list) else []:
        if not isinstance(b, dict):
            continue
        if b.get("type") == "image":
            found.append(b)
        elif b.get("type") == "tool_result" and isinstance(b.get("content"), list):
            found += [c for c in b["content"] if isinstance(c, dict) and c.get("type") == "image"]
    if n >= len(found):
        return None
    src = found[n].get("source") or {}
    mtype = str(src.get("media_type") or "")
    if src.get("type") != "base64" or mtype not in _IMAGE_TYPES:
        return None
    try:
        return base64.b64decode(src.get("data") or ""), mtype
    except ValueError:
        return None
