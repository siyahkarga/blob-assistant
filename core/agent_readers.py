"""
Blob Assistant — readers for Codex, Antigravity and OpenCode chats (Claude Code's reader is core/claude_code.py).

Each reader only reads the agent's own storage: databases are opened read-only and never written. A reader gives the
chat list (id, title, folder, last used) and one chat's messages (your words and the agent's replies, with tool calls
as short notes). Agents change their storage between versions, so every reader checks what is there and gives up
quietly (an empty list) rather than failing.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import quote, unquote, urlparse

from core.claude_code import _clean_prompt as clean_user_text

_NOISE = ("<environment_context>", "<user_instructions>", "# AGENTS.md instructions", "<permissions instructions>",
          "<turn_aborted>", "<user_shell_command>")


def _ro(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(f"file:{quote(str(path))}?mode=ro", uri=True, timeout=5)
    con.row_factory = sqlite3.Row
    return con


def _tables(con: sqlite3.Connection) -> set[str]:
    return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')")}


def _one_line(text: str, n: int = 90) -> str:
    for line in (text or "").splitlines():
        line = line.strip()
        if line:
            return line[:n]
    return ""


def _json(raw: Any) -> dict[str, Any]:
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", "replace")
    try:
        v = json.loads(raw or "{}")
    except (ValueError, TypeError):
        return {}
    return v if isinstance(v, dict) else {}


class _Talk:
    """The last `limit` messages; tool calls are folded into the reply they belong to."""

    def __init__(self, limit: int):
        self.msgs: deque = deque(maxlen=max(10, min(int(limit), 2000)))
        self.total = 0

    def user(self, text: str, ts: Any = "") -> None:
        text = clean_user_text((text or "").strip())
        if not text or text.startswith(_NOISE):
            return
        self.msgs.append({"role": "user", "text": text[:20000], "ts": ts})
        self.total += 1

    def reply(self, text: str = "", tools: Iterable[str] = (), ts: Any = "", merge: bool = False) -> None:
        text = (text or "").strip()
        tools = [t for t in tools if t]
        if not text and not tools:
            return
        last = self.msgs[-1] if self.msgs else None
        # tool calls join the reply around them; a reply's text joins tool calls that came just before it
        if last and last["role"] == "assistant" and (merge or not text or not last["text"]):
            if text:
                last["text"] = (last["text"] + "\n\n" + text).strip()[:20000]
            last["tools"] += tools
            return
        self.msgs.append({"role": "assistant", "text": text[:20000], "tools": tools, "ts": ts})
        self.total += 1

    def result(self, cid: str, title: str, cwd: str) -> dict[str, Any]:
        items = list(self.msgs)
        return {"id": cid, "title": title, "cwd": cwd, "messages": items, "omitted": max(0, self.total - len(items))}


# ── Codex ───────────────────────────────────────────────────────────────────────────────────────────────────────

def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser()


def _latest_db(home: Path, prefix: str) -> Path | None:
    best, num = None, -1
    for f in home.glob(f"{prefix}_*.sqlite"):
        m = re.fullmatch(rf"{prefix}_(\d+)\.sqlite", f.name)
        if m and int(m.group(1)) > num:
            best, num = f, int(m.group(1))
    return best


def codex_available() -> bool:
    h = codex_home()
    return _latest_db(h, "state") is not None or (h / "sessions").is_dir()


def _codex_names(home: Path) -> dict[str, str]:
    names: dict[str, str] = {}
    try:
        with open(home / "session_index.jsonl", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                o = _json(line)
                if o.get("id") and o.get("thread_name"):
                    names[o["id"]] = o["thread_name"]
    except OSError:
        pass
    return names


def _codex_rollout_head(path: Path) -> dict[str, Any] | None:
    meta: dict[str, Any] = {}
    try:
        with open(path, "rb") as fh:
            head = fh.read(512 * 1024)
    except OSError:
        return None
    for raw in head.split(b"\n"):
        o = _json(raw)
        p = o.get("payload") if isinstance(o.get("payload"), dict) else {}
        if o.get("type") == "session_meta":
            meta.setdefault("id", p.get("id"))
            meta.setdefault("cwd", p.get("cwd") or "")
        elif o.get("type") == "event_msg" and p.get("type") == "user_message" and not meta.get("first"):
            text = str(p.get("message") or "")
            if text and not text.startswith(_NOISE):
                meta["first"] = text
        if meta.get("id") and meta.get("first"):
            break
    return meta if meta.get("id") else None


def codex_list() -> list[dict[str, Any]]:
    home = codex_home()
    names = _codex_names(home)
    out: list[dict[str, Any]] = []
    db = _latest_db(home, "state")
    if db:
        con = _ro(db)
        try:
            if "threads" not in _tables(con):
                return out
            rows = [dict(r) for r in con.execute("SELECT * FROM threads")]
        finally:
            con.close()
        for d in rows:
            if str(d.get("source") or "").startswith("{"):
                continue  # helpers a chat started by itself (reviews, sub-agents)
            if d.get("archived"):
                continue
            title = d.get("name") or names.get(d["id"]) or _codex_user(d.get("title") or d.get("first_user_message") or "")
            when = (d.get("updated_at_ms") or 0) / 1000 or float(d.get("updated_at") or 0)
            out.append({"id": d["id"], "title": _one_line(title), "cwd": d.get("cwd") or "", "mtime": when})
        return out
    for f in (home / "sessions").glob("**/rollout-*.jsonl"):  # older Codex: one file per chat
        meta = _codex_rollout_head(f)
        if meta:
            title = names.get(meta["id"]) or meta.get("first") or ""
            out.append({"id": meta["id"], "title": _one_line(title), "cwd": meta.get("cwd", ""), "mtime": f.stat().st_mtime})
    return out


_CODEX_ASK = re.compile(r"^## My request(?: for [^:\n]+)?:[ \t]*$", re.M)
_QA_TAG = re.compile(r"</?send_user_message_question_reply>")


def _codex_user(text: str) -> str:
    """Your words out of Codex's wrapper; attached files become one short line."""
    t = _QA_TAG.sub("", text or "").strip()
    m = _CODEX_ASK.search(t)
    if m:
        head, ask = t[:m.start()], t[m.end():]
        files = [m.group(1).strip() for m in re.finditer(r"^## (.+?): ", head, re.M)]
        t = ask.strip()
        if files:
            t = "📎 " + ", ".join(files) + ("\n\n" + t if t else "")
    return t


_CODEX_TOOL = {"commandExecution": "Bash", "fileChange": "Edit", "webSearch": "WebSearch", "imageView": "Image",
               "subAgentActivity": "Agent", "collabAgentToolCall": "Agent", "imageGeneration": "Image"}


def _codex_rollout_path(home: Path, tid: str) -> Path | None:
    db = _latest_db(home, "state")
    if db:
        con = _ro(db)
        try:
            row = con.execute("SELECT rollout_path FROM threads WHERE id=?", (tid,)).fetchone()
        except sqlite3.Error:
            row = None
        finally:
            con.close()
        if row and row[0] and Path(row[0]).is_file():
            return Path(row[0])
    for f in (home / "sessions").glob(f"**/rollout-*{tid}.jsonl"):
        return f
    return None


def codex_transcript(tid: str, limit: int = 300) -> dict[str, Any] | None:
    home = codex_home()
    meta = next((x for x in codex_list() if x["id"] == tid), None)
    if not meta:
        return None
    talk = _Talk(limit)
    hdb = _latest_db(home, "thread_history")
    rows = []
    if hdb:
        con = _ro(hdb)
        try:
            rows = con.execute(
                "SELECT item_type, item_json FROM thread_items WHERE thread_id=? ORDER BY rollout_ordinal, created_at_ms",
                (tid,),
            ).fetchall()
        except sqlite3.Error:
            rows = []
        finally:
            con.close()
    if rows:
        for typ, raw in rows:
            it = _json(raw)
            if typ == "userMessage":
                parts = [b.get("text", "") for b in it.get("content") or [] if isinstance(b, dict) and b.get("type") == "text"]
                talk.user(_codex_user("\n".join(parts)))
            elif typ == "agentMessage":
                talk.reply(it.get("text") or "")
            elif typ == "mcpToolCall":
                talk.reply(tools=[it.get("tool") or "MCP"])
            elif typ in _CODEX_TOOL:
                talk.reply(tools=[_CODEX_TOOL[typ]])
        return talk.result(tid, meta["title"], meta["cwd"])
    path = _codex_rollout_path(home, tid)
    if path:
        with open(path, "rb") as fh:
            for raw in fh:
                o = _json(raw)
                p = o.get("payload") if isinstance(o.get("payload"), dict) else {}
                if o.get("type") == "event_msg" and p.get("type") == "user_message":
                    talk.user(_codex_user(str(p.get("message") or "")))
                elif o.get("type") == "event_msg" and p.get("type") == "agent_message":
                    talk.reply(str(p.get("message") or ""))
                elif o.get("type") == "response_item" and p.get("type") in ("function_call", "custom_tool_call"):
                    talk.reply(tools=[p.get("name") or "tool"])
                elif o.get("type") == "response_item" and p.get("type") == "local_shell_call":
                    talk.reply(tools=["Bash"])
    return talk.result(tid, meta["title"], meta["cwd"])


# ── OpenCode ────────────────────────────────────────────────────────────────────────────────────────────────────

def opencode_db() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base).expanduser() / "opencode" / "opencode.db"


def opencode_available() -> bool:
    return opencode_db().is_file()


def _oc_untitled(title: str | None) -> bool:
    t = (title or "").strip()
    return not t or t.lower().startswith("new session")


def _oc_first_user(con: sqlite3.Connection, sid: str, v2: bool) -> str:
    if v2:
        row = con.execute("SELECT data FROM session_message WHERE session_id=? AND type='user' ORDER BY seq LIMIT 1", (sid,)).fetchone()
        if row:
            d = _json(row[0])
            return str(d.get("text") or (d.get("metadata") or {}).get("displayText") or "")
        return ""
    for (mid, raw) in con.execute("SELECT id, data FROM message WHERE session_id=? ORDER BY time_created, id", (sid,)):
        if _json(raw).get("role") != "user":
            continue
        for (praw,) in con.execute("SELECT data FROM part WHERE message_id=? ORDER BY id", (mid,)):
            p = _json(praw)
            if p.get("type") == "text" and not p.get("synthetic") and p.get("text"):
                return str(p["text"])
        break
    return ""


def opencode_list() -> list[dict[str, Any]]:
    db = opencode_db()
    if not db.is_file():
        return []
    out: list[dict[str, Any]] = []
    con = _ro(db)
    try:
        tables = _tables(con)
        seen: set[str] = set()
        for table, v2 in (("session_v2", True), ("session", False)):
            if table not in tables or (not v2 and "message" not in tables) or (v2 and "session_message" not in tables):
                continue
            q = f"SELECT id, title, directory, time_updated FROM {table} WHERE parent_id IS NULL AND time_archived IS NULL"
            for sid, title, directory, updated in con.execute(q).fetchall():
                if sid in seen:
                    continue
                seen.add(sid)
                if _oc_untitled(title):
                    title = _oc_first_user(con, sid, v2)
                    if not title:
                        continue  # an empty chat
                out.append({"id": sid, "title": _one_line(title), "cwd": directory or "", "mtime": (updated or 0) / 1000})
    except sqlite3.Error:
        return out
    finally:
        con.close()
    return out


def opencode_transcript(sid: str, limit: int = 300) -> dict[str, Any] | None:
    meta = next((x for x in opencode_list() if x["id"] == sid), None)
    if not meta:
        return None
    talk = _Talk(limit)
    con = _ro(opencode_db())
    try:
        tables = _tables(con)
        rows = []
        if "session_message" in tables:
            rows = con.execute("SELECT id, type, data FROM session_message WHERE session_id=? ORDER BY seq", (sid,)).fetchall()
        if rows:
            stored: dict[str, list[dict[str, Any]]] = {}
            if "session_part" in tables:
                for mid, praw in con.execute(
                    "SELECT message_id, data FROM session_part WHERE session_id=? ORDER BY message_id, ordinal", (sid,)
                ):
                    stored.setdefault(mid, []).append(_json(praw))
            for mid, typ, raw in rows:
                d = _json(raw)
                if typ == "user":
                    talk.user(str(d.get("text") or (d.get("metadata") or {}).get("displayText") or ""))
                elif typ == "assistant":
                    blocks = d.get("content") if isinstance(d.get("content"), list) and d.get("content") else stored.get(mid, [])
                    text = "\n".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
                    tools = [b.get("name", "") for b in blocks if isinstance(b, dict) and b.get("type") == "tool"]
                    talk.reply(text, tools)
        elif "message" in tables:
            parts: dict[str, list[dict[str, Any]]] = {}
            for mid, praw in con.execute("SELECT message_id, data FROM part WHERE session_id=? ORDER BY message_id, id", (sid,)):
                parts.setdefault(mid, []).append(_json(praw))
            for mid, raw in con.execute("SELECT id, data FROM message WHERE session_id=? ORDER BY time_created, id", (sid,)):
                role = _json(raw).get("role")
                ps = parts.get(mid, [])
                text = "\n".join(p.get("text", "") for p in ps if p.get("type") == "text" and not p.get("synthetic"))
                if role == "user":
                    talk.user(text)
                elif role == "assistant":
                    talk.reply(text, [p.get("tool", "") for p in ps if p.get("type") == "tool"])
    except sqlite3.Error:
        pass
    finally:
        con.close()
    return talk.result(sid, meta["title"], meta["cwd"])


# ── Antigravity ─────────────────────────────────────────────────────────────────────────────────────────────────

def gemini_dir() -> Path:
    return Path.home() / ".gemini"


def _ag_stores() -> list[Path]:
    """The app's store first, then the command-line one (they share most conversations)."""
    out = []
    for name in ("antigravity", "antigravity-cli"):
        db = gemini_dir() / name / "conversation_summaries.db"
        if db.is_file():
            out.append(db)
    return out


def antigravity_available() -> bool:
    return bool(_ag_stores())


def _ag_when(s: str) -> float:
    s = re.sub(r"(\.\d{6})\d+", r"\1", (s or "").strip()).replace(" ", "T")
    try:
        return datetime.fromisoformat(s).timestamp()
    except ValueError:
        return 0.0


def _ag_folder(uris: str) -> str:
    try:
        lst = json.loads(uris or "[]")
    except ValueError:
        return ""
    for u in lst if isinstance(lst, list) else []:
        p = urlparse(str(u))
        if p.scheme == "file" and p.path:
            return unquote(p.path)
    return ""


def antigravity_list() -> list[dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for db in _ag_stores():
        con = _ro(db)
        try:
            if "conversation_summaries" not in _tables(con):
                continue
            rows = con.execute(
                "SELECT conversation_id, title, preview, last_modified_time, workspace_uris FROM conversation_summaries "
                "WHERE COALESCE(parent_conversation_id, '') = ''"
            ).fetchall()
        except sqlite3.Error:
            continue
        finally:
            con.close()
        for cid, title, preview, modified, uris in rows:
            when = _ag_when(modified)
            if cid in found:
                found[cid]["mtime"] = max(found[cid]["mtime"], when)
                continue
            name = _one_line(title or "") or _one_line(preview or "")
            found[cid] = {"id": cid, "title": name, "cwd": _ag_folder(uris), "mtime": when}
    return [x for x in found.values() if x["title"]]


def antigravity_transcript(cid: str, limit: int = 300) -> dict[str, Any] | None:
    meta = next((x for x in antigravity_list() if x["id"] == cid), None)
    if not meta:
        return None
    talk = _Talk(limit)
    for db in _ag_stores():
        con = _ro(db)
        try:
            rows = con.execute(
                "SELECT user_step_byte_offsets, agent_step_byte_offsets, user_body, agent_body FROM conversations_fts "
                "WHERE conversation_id=? AND CAST(chunk_index AS INTEGER) >= 0 ORDER BY CAST(chunk_index AS INTEGER)",
                (cid,),
            ).fetchall()
        except sqlite3.Error:
            rows = []
        finally:
            con.close()
        if not rows:
            continue
        # The search index keeps each chunk's text with the byte offset where every step starts
        steps: list[tuple[int, str, str]] = []
        for uoffs, aoffs, ubody, abody in rows:
            for offs, body, role in ((uoffs, ubody, "user"), (aoffs, abody, "assistant")):
                try:
                    marks = json.loads(offs.decode() if isinstance(offs, (bytes, bytearray)) else (offs or "[]"))
                except ValueError:
                    continue
                data = (body or "").encode("utf-8")
                for i, (step, start) in enumerate(marks):
                    end = marks[i + 1][1] if i + 1 < len(marks) else len(data)
                    steps.append((int(step), role, data[start:end].decode("utf-8", "replace")))
        for _, role, text in sorted(steps, key=lambda x: (x[0], x[1] != "user")):
            if role == "user":
                talk.user(text)
            else:
                talk.reply(text, merge=True)
        return talk.result(cid, meta["title"], meta["cwd"])
    return talk.result(cid, meta["title"], meta["cwd"])
