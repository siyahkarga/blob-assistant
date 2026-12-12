"""
Blob Assistant — 3-Tier Encrypted Memory Store (SQLite + Vector + Hard Scope Isolation).

STRICT ISOLATION RULES:
  - Every message and learned fact has a mandatory `scope`:
      * `persona:ass`       — Assistant isolated memory
      * `persona:age`       — Agent isolated memory
      * `persona:<id>`      — any other (private) persona, hermetically isolated
      * `contact:<id>`      — Conversation & dossier for one unified external contact
      * `owner:profile`     — General owner work/daily preferences (only for personas allowed to see it; never contacts)
  - Queries NEVER cross scope boundaries unless explicitly permitted.
"""

from __future__ import annotations

import json
import logging
import math
import re
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


from config.settings import settings
from memory.crypto import FieldCipher

log = logging.getLogger("my_assistant.memory")

VALID_REPLY_MODES = ("off", "draft", "auto")


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _tokenize(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-zA-ZçğıöşüÇĞİÖŞÜ0-9]+", text.lower()) if len(w) >= 2}


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    denom = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    if denom == 0.0:
        return 0.0
    return float(dot / denom)


class MemoryDB:
    """Thread-safe SQLite store with at-rest Fernet encryption and strict scope partitioning."""

    def __init__(
        self,
        db_path: Path | str | None = None,
        encrypt: bool | None = None,
        encryption_key: str | None = None,
    ) -> None:
        self.db_path = Path(db_path) if db_path else settings.data_path("db", "memory.sqlite3")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        use_enc = settings.get("memory.encrypt_at_rest", True) if encrypt is None else encrypt
        self.cipher = FieldCipher(enabled=use_enc, key=encryption_key)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL;")
        # WAL + NORMAL: a commit no longer waits for the disk to confirm (fsync) — on a slow or busy disk that wait
        # froze the whole app for seconds. The database stays consistent; only a power cut can lose the last moments.
        self._conn.execute("PRAGMA synchronous=NORMAL;")
        self._conn.execute("PRAGMA busy_timeout=5000;")
        self._conn.execute("PRAGMA temp_store=MEMORY;")
        self._conn.execute("PRAGMA foreign_keys=ON;")
        self._init_schema()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS contacts (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'user',
                    reply_mode TEXT NOT NULL DEFAULT 'off',
                    reply_until REAL DEFAULT NULL,
                    lang TEXT NOT NULL DEFAULT '',
                    persona_override TEXT DEFAULT NULL,
                    profile_json TEXT NOT NULL DEFAULT '{}',
                    owner_style_json TEXT NOT NULL DEFAULT '{}',
                    notes TEXT NOT NULL DEFAULT '',
                    message_count INTEGER NOT NULL DEFAULT 0,
                    messages_since_profile INTEGER NOT NULL DEFAULT 0,
                    last_message_at REAL NOT NULL DEFAULT 0,
                    profile_updated_at TEXT DEFAULT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS contact_identities (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    contact_id TEXT NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
                    channel TEXT NOT NULL,
                    external_id TEXT NOT NULL,
                    display_name TEXT NOT NULL DEFAULT '',
                    UNIQUE(channel, external_id)
                );

                CREATE TABLE IF NOT EXISTS messages (
                    id TEXT PRIMARY KEY,
                    scope TEXT NOT NULL,
                    channel TEXT NOT NULL,
                    sender_role TEXT NOT NULL,
                    sender_name TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    lang TEXT DEFAULT '',
                    attachment_path TEXT DEFAULT NULL,
                    attachment_kind TEXT DEFAULT NULL,
                    embedding_json TEXT DEFAULT NULL,
                    meta_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    created_ts REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_messages_scope_ts ON messages(scope, created_ts DESC);

                -- Encrypted per-turn tool transcripts (real tool calls + results) replayed on later turns
                CREATE TABLE IF NOT EXISTS turn_transcripts (
                    message_id TEXT PRIMARY KEY,
                    scope TEXT NOT NULL,
                    data TEXT NOT NULL,
                    created_ts REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_turn_transcripts_scope ON turn_transcripts(scope);

                CREATE TABLE IF NOT EXISTS facts (
                    id TEXT PRIMARY KEY,
                    scope TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'general',
                    content TEXT NOT NULL,
                    confidence REAL NOT NULL DEFAULT 0.8,
                    pinned INTEGER NOT NULL DEFAULT 0,
                    embedding_json TEXT DEFAULT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_facts_scope ON facts(scope, pinned DESC, updated_at DESC);

                CREATE TABLE IF NOT EXISTS kv_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS drafts (
                    id TEXT PRIMARY KEY,
                    contact_id TEXT NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
                    channel TEXT NOT NULL,
                    external_id TEXT NOT NULL,
                    incoming_text TEXT NOT NULL,
                    draft_text TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT NOT NULL,
                    resolved_at TEXT DEFAULT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_drafts_status ON drafts(status, created_at DESC);

                CREATE TABLE IF NOT EXISTS approvals (
                    id TEXT PRIMARY KEY,
                    persona_id TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    args_json TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT NOT NULL,
                    resolved_at TEXT DEFAULT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    scope TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    detail_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    workspace_dir TEXT NOT NULL UNIQUE,
                    description TEXT NOT NULL DEFAULT '',
                    pinned INTEGER NOT NULL DEFAULT 0,
                    archived INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_projects_updated ON projects(updated_at DESC);

                CREATE TABLE IF NOT EXISTS chat_sessions (
                    id TEXT PRIMARY KEY,
                    persona_id TEXT NOT NULL,
                    project_id TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL DEFAULT 'New Chat',
                    workspace_dir TEXT NOT NULL DEFAULT '',
                    auto_workspace INTEGER NOT NULL DEFAULT 1,
                    pinned INTEGER NOT NULL DEFAULT 0,
                    archived INTEGER NOT NULL DEFAULT 0,
                    unread INTEGER NOT NULL DEFAULT 0,
                    model TEXT NOT NULL DEFAULT '',
                    backend TEXT NOT NULL DEFAULT '',
                    effort TEXT NOT NULL DEFAULT '',
                    permission_mode TEXT NOT NULL DEFAULT '',
                    harness_mode TEXT NOT NULL DEFAULT 'auto',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_chat_sessions_persona ON chat_sessions(persona_id, updated_at DESC);

                CREATE TABLE IF NOT EXISTS media_shares (
                    id TEXT PRIMARY KEY,
                    path TEXT NOT NULL UNIQUE,
                    filename TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'file',
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    source_project TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS checkpoints (
                    id TEXT PRIMARY KEY,
                    scope TEXT NOT NULL,
                    session_id TEXT NOT NULL DEFAULT '',
                    persona_id TEXT NOT NULL DEFAULT '',
                    message_id TEXT NOT NULL DEFAULT '',
                    workspace_dir TEXT NOT NULL,
                    commit_sha TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'turn',
                    label TEXT NOT NULL DEFAULT '',
                    created_ts REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_checkpoints_scope ON checkpoints(scope, created_ts DESC);

                CREATE TABLE IF NOT EXISTS scheduled_tasks (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    persona_id TEXT NOT NULL DEFAULT 'age',
                    schedule TEXT NOT NULL,
                    session_id TEXT NOT NULL DEFAULT '',
                    workspace_dir TEXT NOT NULL DEFAULT '',
                    deliver TEXT NOT NULL DEFAULT '',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    last_run_ts REAL NOT NULL DEFAULT 0,
                    next_run_ts REAL NOT NULL DEFAULT 0,
                    last_status TEXT NOT NULL DEFAULT '',
                    last_result TEXT NOT NULL DEFAULT '',
                    msg_format TEXT NOT NULL DEFAULT 'auto',
                    allow_stop INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            # Safe schema migrations for existing DBs
            stcols = {r["name"] for r in self._conn.execute("PRAGMA table_info(scheduled_tasks)").fetchall()}
            if "msg_format" not in stcols:
                self._conn.execute("ALTER TABLE scheduled_tasks ADD COLUMN msg_format TEXT NOT NULL DEFAULT 'auto'")
            if "allow_stop" not in stcols:
                self._conn.execute("ALTER TABLE scheduled_tasks ADD COLUMN allow_stop INTEGER NOT NULL DEFAULT 1")
            pcols = {r["name"] for r in self._conn.execute("PRAGMA table_info(projects)").fetchall()}
            if "pinned" not in pcols:
                self._conn.execute("ALTER TABLE projects ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0")
            if "archived" not in pcols:
                self._conn.execute("ALTER TABLE projects ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")
            cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(chat_sessions)").fetchall()}
            if "project_id" not in cols:
                self._conn.execute("ALTER TABLE chat_sessions ADD COLUMN project_id TEXT NOT NULL DEFAULT ''")
            if "pinned" not in cols:
                self._conn.execute("ALTER TABLE chat_sessions ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0")
            if "archived" not in cols:
                self._conn.execute("ALTER TABLE chat_sessions ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")
            if "unread" not in cols:
                self._conn.execute("ALTER TABLE chat_sessions ADD COLUMN unread INTEGER NOT NULL DEFAULT 0")
            if "model" not in cols:
                self._conn.execute("ALTER TABLE chat_sessions ADD COLUMN model TEXT NOT NULL DEFAULT ''")
            if "backend" not in cols:
                self._conn.execute("ALTER TABLE chat_sessions ADD COLUMN backend TEXT NOT NULL DEFAULT ''")
            if "effort" not in cols:
                self._conn.execute("ALTER TABLE chat_sessions ADD COLUMN effort TEXT NOT NULL DEFAULT ''")
            if "permission_mode" not in cols:
                self._conn.execute("ALTER TABLE chat_sessions ADD COLUMN permission_mode TEXT NOT NULL DEFAULT ''")
            if "harness_mode" not in cols:
                self._conn.execute("ALTER TABLE chat_sessions ADD COLUMN harness_mode TEXT NOT NULL DEFAULT 'auto'")
            # kind: 'chat' (normal) | 'side' (read-only side chat of `parent_session_id`)
            if "kind" not in cols:
                self._conn.execute("ALTER TABLE chat_sessions ADD COLUMN kind TEXT NOT NULL DEFAULT 'chat'")
            if "parent_session_id" not in cols:
                self._conn.execute("ALTER TABLE chat_sessions ADD COLUMN parent_session_id TEXT NOT NULL DEFAULT ''")
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_chat_sessions_project ON chat_sessions(project_id, updated_at DESC)")
            self._conn.commit()
            self._migrate_sessions_to_projects()

    # ── Scope helpers ──────────────────────────────────────────────

    @staticmethod
    def persona_scope(persona_id: str, session_id: str | None = None) -> str:
        sid = (session_id or "").strip()
        if not sid or sid == "default":
            return f"persona:{persona_id}"
        return f"persona:{persona_id}:s:{sid}"

    @staticmethod
    def contact_scope(contact_id: str) -> str:
        return f"contact:{contact_id}"

    @staticmethod
    def default_projects_root() -> Path:
        root = Path(settings.get("app.projects_dir", "~/Documents/BlobAssistant/projects")).expanduser()
        root.mkdir(parents=True, exist_ok=True)
        return root

    @staticmethod
    def slugify_project_name(text: str) -> str:
        tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
        clean = (text or "").translate(tr_map).lower()
        words = re.findall(r"[a-z0-9]+", clean)
        stop = {"bir", "ve", "ile", "da", "de", "bu", "su", "o", "icin", "gibi", "ya", "mi", "mu", "lutfen"}
        picked = [w for w in words if w not in stop][:5] or words[:5] or ["proje"]
        slug = "_".join(picked)[:48].strip("_") or "proje"
        day = datetime.now().strftime("%Y-%m-%d")
        return f"{day}_{slug}"

    # ── Projects, Multi-Session & Workspace Management ─────────────

    def _migrate_sessions_to_projects(self) -> None:
        """Group any legacy chat_sessions that have a workspace_dir into `projects` rows automatically."""
        touched_projects: set[str] = set()
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, workspace_dir, title FROM chat_sessions WHERE (project_id='' OR project_id IS NULL) AND workspace_dir!=''"
            ).fetchall()
            for r in rows:
                ws = str(r["workspace_dir"] or "").strip()
                if not ws:
                    continue
                proj = self.ensure_project_for_workspace(ws, name=Path(ws).name or r["title"] or "Project")
                if proj:
                    self._conn.execute("UPDATE chat_sessions SET project_id=? WHERE id=?", (proj["id"], r["id"]))
                    touched_projects.add(proj["id"])
            self._conn.commit()
        for pid in touched_projects:
            self.backfill_project_md_if_empty(pid)

    def backfill_project_md_if_empty(self, project_id: str) -> bool:
        """If `<workspace>/PROJECT.md` only has the blank placeholder, seed it from existing project chats."""
        from core.project_memory import _deterministic_merge, ensure_project_md, read_project_md, write_project_md

        proj = self.get_project(project_id)
        if not proj or not proj.get("workspace_dir"):
            return False
        ws = proj["workspace_dir"]
        ensure_project_md(ws, project_name=proj["name"])
        cur_md = read_project_md(ws, max_chars=8000)
        needs_work = ("- Project initialized." in cur_md) or (
            "- (Automatically updated as work progresses; you can edit this file directly.)" in cur_md
        )
        if not needs_work:
            return False
        sessions = self.list_sessions("age", limit=20, project_id=project_id)
        collected: list[dict[str, Any]] = []
        for s in reversed(sessions):
            msgs = self.get_recent_messages(self.persona_scope("age", s["id"]), limit=20)
            collected.extend(msgs)
        if not collected:
            return False
        merged = _deterministic_merge(
            cur_md,
            project_name=proj["name"],
            workspace_dir=ws,
            recent_messages=collected[-12:],
        )
        write_project_md(ws, merged)
        return True

    def get_last_workspace(self, persona_id: str = "age") -> str:
        return str(self.get_kv(f"last_workspace:{persona_id}", "") or "")

    def set_last_workspace(self, persona_id: str, workspace_dir: str) -> None:
        if workspace_dir:
            self.set_kv(f"last_workspace:{persona_id}", str(workspace_dir))
            if persona_id == "age":
                self.record_recent_project_dir(workspace_dir)

    def record_recent_project_dir(self, workspace_dir: str, max_items: int = 10) -> list[str]:
        raw = (workspace_dir or "").strip()
        if not raw:
            return self.get_recent_project_dirs_raw(max_items)
        try:
            resolved = str(Path(raw).expanduser().resolve())
        except Exception:
            resolved = raw
        cur = self.get_recent_project_dirs_raw(max_items * 2)
        updated = [resolved] + [p for p in cur if p != resolved]
        updated = updated[:max_items]
        self.set_kv("recent_project_dirs", updated)
        return updated

    def get_recent_project_dirs_raw(self, limit: int = 10) -> list[str]:
        saved = self.get_kv("recent_project_dirs", [])
        out: list[str] = []
        if isinstance(saved, list):
            for x in saved:
                s = str(x or "").strip()
                if s and s not in out:
                    out.append(s)
        # Seed from existing projects so the list is immediately useful even on first open
        with self._lock:
            rows = self._conn.execute(
                "SELECT workspace_dir FROM projects ORDER BY updated_at DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        for r in rows:
            ws = str(r["workspace_dir"] or "").strip()
            if ws and ws not in out:
                out.append(ws)
        return out[:limit]

    def get_recent_project_dirs(self, limit: int = 10) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for raw in self.get_recent_project_dirs_raw(limit=limit * 2):
            p = Path(raw).expanduser()
            if not p.is_dir():
                continue
            out.append(
                {
                    "path": str(p),
                    "name": p.name or str(p),
                    "parent": str(p.parent),
                    "exists": True,
                }
            )
            if len(out) >= limit:
                break
        return out

    def _has_project_md(self, workspace_dir: str) -> bool:
        if not workspace_dir:
            return False
        try:
            from core.project_memory import project_md_path

            pm = project_md_path(workspace_dir)
            return bool(pm and pm.is_file())
        except Exception:
            return bool((Path(workspace_dir) / "PROJECT.md").is_file())

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        ws = d.get("workspace_dir") or ""
        d["has_project_md"] = self._has_project_md(ws)
        d["pinned"] = bool(d.get("pinned"))
        d["archived"] = bool(d.get("archived"))
        return d

    def get_project_by_workspace(self, workspace_dir: str) -> dict[str, Any] | None:
        ws = (workspace_dir or "").strip()
        if not ws:
            return None
        resolved = str(Path(ws).expanduser().resolve())
        with self._lock:
            row = self._conn.execute("SELECT * FROM projects WHERE workspace_dir=?", (resolved,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["has_project_md"] = self._has_project_md(resolved)
        d["pinned"] = bool(d.get("pinned"))
        d["archived"] = bool(d.get("archived"))
        return d

    def ensure_project_for_workspace(
        self,
        workspace_dir: str,
        *,
        name: str = "",
        description: str = "",
    ) -> dict[str, Any]:
        from core.project_memory import ensure_project_md

        p = Path(workspace_dir).expanduser().resolve()
        p.mkdir(parents=True, exist_ok=True)
        ws = str(p)
        self.record_recent_project_dir(ws)
        existing = self.get_project_by_workspace(ws)
        if existing:
            ensure_project_md(ws, project_name=existing["name"])
            return existing
        pid = f"p_{uuid.uuid4().hex[:10]}"
        now = _utcnow()
        clean_name = (name or p.name or "Project").strip()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO projects(id, name, workspace_dir, description, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (pid, clean_name, ws, description.strip(), now, now),
            )
            self._conn.commit()
        ensure_project_md(ws, project_name=clean_name)
        return self.get_project(pid) or {}

    def create_project(
        self,
        name: str = "",
        *,
        workspace_dir: str = "",
        description: str = "",
    ) -> dict[str, Any]:
        ws = (workspace_dir or "").strip()
        clean_name = (name or "").strip()
        if not ws:
            root = self.default_projects_root()
            slug = self.slugify_project_name(clean_name or "project")
            cand = root / slug
            n = 2
            while cand.exists():
                cand = root / f"{slug}_{n}"
                n += 1
            cand.mkdir(parents=True, exist_ok=True)
            ws = str(cand)
        return self.ensure_project_for_workspace(ws, name=clean_name or Path(ws).name, description=description)

    def update_project(
        self,
        project_id: str,
        *,
        name: str | None = None,
        workspace_dir: str | None = None,
        description: str | None = None,
        pinned: bool | None = None,
        archived: bool | None = None,
    ) -> dict[str, Any] | None:
        cur = self.get_project(project_id)
        if not cur:
            return None
        new_name = cur["name"] if name is None else (name.strip() or cur["name"])
        new_desc = cur["description"] if description is None else description.strip()
        new_pinned = cur.get("pinned", False) if pinned is None else bool(pinned)
        new_archived = cur.get("archived", False) if archived is None else bool(archived)
        new_ws = cur["workspace_dir"]
        if workspace_dir is not None and workspace_dir.strip():
            p = Path(workspace_dir.strip()).expanduser().resolve()
            p.mkdir(parents=True, exist_ok=True)
            new_ws = str(p)
            self.record_recent_project_dir(new_ws)
            from core.project_memory import ensure_project_md

            ensure_project_md(new_ws, project_name=new_name)
        with self._lock:
            self._conn.execute(
                "UPDATE projects SET name=?, workspace_dir=?, description=?, pinned=?, archived=?, updated_at=? WHERE id=?",
                (new_name, new_ws, new_desc, 1 if new_pinned else 0, 1 if new_archived else 0, _utcnow(), project_id),
            )
            if new_ws != cur["workspace_dir"]:
                self._conn.execute(
                    "UPDATE chat_sessions SET workspace_dir=? WHERE project_id=?",
                    (new_ws, project_id),
                )
            self._conn.commit()
        return self.get_project(project_id)

    def touch_project(self, project_id: str) -> None:
        if not project_id:
            return
        with self._lock:
            self._conn.execute("UPDATE projects SET updated_at=? WHERE id=?", (_utcnow(), project_id))
            self._conn.commit()

    def delete_project(self, project_id: str) -> bool:
        cur = self.get_project(project_id)
        if not cur:
            return False
        with self._lock:
            sess_rows = self._conn.execute(
                "SELECT id, persona_id FROM chat_sessions WHERE project_id=?", (project_id,)
            ).fetchall()
            for r in sess_rows:
                scope = self.persona_scope(r["persona_id"], r["id"])
                self._conn.execute("DELETE FROM messages WHERE scope=?", (scope,))
            self._conn.execute("DELETE FROM chat_sessions WHERE project_id=?", (project_id,))
            self._conn.execute("DELETE FROM projects WHERE id=?", (project_id,))
            self._conn.commit()
        return True

    def list_projects(self, persona_id: str = "age", limit: int = 80) -> list[dict[str, Any]]:
        with self._lock:
            prows = self._conn.execute(
                "SELECT * FROM projects ORDER BY pinned DESC, updated_at DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
            srows = self._conn.execute(
                "SELECT * FROM chat_sessions WHERE persona_id=? AND kind!='side' ORDER BY pinned DESC, updated_at DESC LIMIT 200",
                (persona_id,),
            ).fetchall()
        sessions_by_proj: dict[str, list[dict[str, Any]]] = {}
        for r in srows:
            d = dict(r)
            d["auto_workspace"] = bool(d.get("auto_workspace"))
            d["pinned"] = bool(d.get("pinned"))
            d["archived"] = bool(d.get("archived"))
            d["unread"] = bool(d.get("unread"))
            d.setdefault("model", "")
            d.setdefault("backend", "")
            d.setdefault("effort", "")
            d.setdefault("permission_mode", "")
            d.setdefault("harness_mode", "auto")
            sessions_by_proj.setdefault(d.get("project_id") or "", []).append(d)
        out: list[dict[str, Any]] = []
        for pr in prows:
            pd = dict(pr)
            ws = pd.get("workspace_dir") or ""
            pd["has_project_md"] = self._has_project_md(ws)
            pd["pinned"] = bool(pd.get("pinned"))
            pd["archived"] = bool(pd.get("archived"))
            pd["sessions"] = sessions_by_proj.get(pd["id"], [])
            out.append(pd)
        return out

    def create_session(
        self,
        persona_id: str,
        *,
        title: str = "New Chat",
        workspace_dir: str = "",
        project_id: str = "",
        auto_workspace: bool | None = None,
        model: str = "",
        backend: str = "",
        effort: str = "",
        permission_mode: str = "",
        harness_mode: str = "auto",
    ) -> dict[str, Any]:
        sid = f"s_{uuid.uuid4().hex[:10]}"
        now = _utcnow()
        pid_clean = (project_id or "").strip()
        ws = (workspace_dir or "").strip()
        hm = (harness_mode or "auto").strip().lower()
        if hm not in ("auto", "freehand", "guided"):
            hm = "auto"
        if pid_clean:
            proj = self.get_project(pid_clean)
            if proj:
                ws = proj["workspace_dir"]
                auto_ws = False
                self.set_last_workspace(persona_id, ws)
                self.touch_project(pid_clean)
        if ws:
            p = Path(ws).expanduser().resolve()
            p.mkdir(parents=True, exist_ok=True)
            ws = str(p)
            auto_ws = False if auto_workspace is None else bool(auto_workspace)
            self.set_last_workspace(persona_id, ws)
            if not pid_clean:
                proj = self.ensure_project_for_workspace(ws, name=p.name or title)
                pid_clean = proj.get("id", "")
        else:
            auto_ws = True if auto_workspace is None else bool(auto_workspace)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO chat_sessions(id, persona_id, project_id, title, workspace_dir, auto_workspace, model, backend, effort, permission_mode, harness_mode, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    persona_id,
                    pid_clean,
                    title.strip() or "New Chat",
                    ws,
                    1 if auto_ws else 0,
                    (model or "").strip(),
                    (backend or "").strip(),
                    (effort or "").strip().lower(),
                    (permission_mode or "").strip().lower(),
                    hm,
                    now,
                    now,
                ),
            )
            self._conn.commit()
        return self.get_session(sid) or {}

    def get_or_create_side_session(self, parent_id: str) -> dict[str, Any] | None:
        """The read-only side chat attached to a main chat session (created on first use)."""
        parent = self.get_session(parent_id)
        if not parent or parent.get("kind") == "side":
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT id FROM chat_sessions WHERE parent_session_id=? AND kind='side' LIMIT 1", (parent_id,)
            ).fetchone()
        if row:
            return self.get_session(row["id"])
        side = self.create_session(
            parent["persona_id"],
            title=f"Side chat · {parent.get('title') or 'Chat'}",
            workspace_dir=parent.get("workspace_dir") or "",
            project_id=parent.get("project_id") or "",
            model=parent.get("model") or "",
            backend=parent.get("backend") or "",
            harness_mode=parent.get("harness_mode") or "auto",
        )
        with self._lock:
            self._conn.execute(
                "UPDATE chat_sessions SET kind='side', parent_session_id=?, auto_workspace=0 WHERE id=?", (parent_id, side["id"])
            )
            self._conn.commit()
        return self.get_session(side["id"])

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM chat_sessions WHERE id=?", (session_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["auto_workspace"] = bool(d.get("auto_workspace"))
        d["pinned"] = bool(d.get("pinned"))
        d["archived"] = bool(d.get("archived"))
        d["unread"] = bool(d.get("unread"))
        d.setdefault("project_id", "")
        d.setdefault("model", "")
        d.setdefault("backend", "")
        d.setdefault("effort", "")
        d.setdefault("permission_mode", "")
        d["harness_mode"] = (d.get("harness_mode") or "auto").strip().lower() or "auto"
        d["kind"] = d.get("kind") or "chat"
        d["parent_session_id"] = d.get("parent_session_id") or ""
        return d

    def list_sessions(self, persona_id: str, limit: int = 80, project_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if project_id:
                rows = self._conn.execute(
                    """
                    SELECT * FROM chat_sessions WHERE persona_id=? AND project_id=? AND kind!='side'
                    ORDER BY pinned DESC, updated_at DESC LIMIT ?
                    """,
                    (persona_id, project_id, int(limit)),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT * FROM chat_sessions WHERE persona_id=? AND kind!='side'
                    ORDER BY pinned DESC, updated_at DESC LIMIT ?
                    """,
                    (persona_id, int(limit)),
                ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["auto_workspace"] = bool(d.get("auto_workspace"))
            d["pinned"] = bool(d.get("pinned"))
            d["archived"] = bool(d.get("archived"))
            d["unread"] = bool(d.get("unread"))
            d.setdefault("project_id", "")
            d.setdefault("model", "")
            d.setdefault("backend", "")
            d.setdefault("effort", "")
            d.setdefault("permission_mode", "")
            d["harness_mode"] = (d.get("harness_mode") or "auto").strip().lower() or "auto"
            out.append(d)
        return out

    def update_session(
        self,
        session_id: str,
        *,
        title: str | None = None,
        workspace_dir: str | None = None,
        project_id: str | None = None,
        auto_workspace: bool | None = None,
        pinned: bool | None = None,
        archived: bool | None = None,
        unread: bool | None = None,
        model: str | None = None,
        backend: str | None = None,
        effort: str | None = None,
        permission_mode: str | None = None,
        harness_mode: str | None = None,
    ) -> dict[str, Any] | None:
        cur = self.get_session(session_id)
        if not cur:
            return None
        new_title = cur["title"] if title is None else (title.strip() or cur["title"])
        new_ws = cur["workspace_dir"]
        new_pid = cur.get("project_id", "") if project_id is None else project_id.strip()
        if project_id is not None and new_pid and workspace_dir is None:
            proj = self.get_project(new_pid)
            if proj and proj.get("workspace_dir"):
                new_ws = proj["workspace_dir"]
        elif project_id is not None and new_pid == "" and workspace_dir is None:
            new_ws = ""
            if auto_workspace is None:
                auto_workspace = False
        if workspace_dir is not None:
            ws = workspace_dir.strip()
            if ws:
                p = Path(ws).expanduser().resolve()
                p.mkdir(parents=True, exist_ok=True)
                new_ws = str(p)
                self.set_last_workspace(cur["persona_id"], new_ws)
                proj = self.ensure_project_for_workspace(new_ws, name=p.name or new_title)
                new_pid = proj.get("id", new_pid)
            else:
                new_ws = ""
        new_auto = cur["auto_workspace"] if auto_workspace is None else bool(auto_workspace)
        new_pinned = cur["pinned"] if pinned is None else bool(pinned)
        new_archived = cur["archived"] if archived is None else bool(archived)
        new_unread = cur["unread"] if unread is None else bool(unread)
        new_model = cur.get("model", "") if model is None else model.strip()
        new_backend = cur.get("backend", "") if backend is None else backend.strip()
        new_effort = cur.get("effort", "") if effort is None else effort.strip().lower()
        new_perm = cur.get("permission_mode", "") if permission_mode is None else permission_mode.strip().lower()
        if harness_mode is None:
            new_harness = cur.get("harness_mode", "auto") or "auto"
        else:
            cand_hm = harness_mode.strip().lower()
            new_harness = cand_hm if cand_hm in ("auto", "freehand", "guided") else (cur.get("harness_mode", "auto") or "auto")
        # Only bump `updated_at` when title/workspace/project changed — changing model/effort/perm/harness/unread should NOT reorder sidebar timestamps!
        bump_ts = (title is not None) or (workspace_dir is not None) or (project_id is not None)
        next_updated_at = _utcnow() if bump_ts else (cur.get("updated_at") or _utcnow())
        with self._lock:
            self._conn.execute(
                """
                UPDATE chat_sessions
                SET project_id=?, title=?, workspace_dir=?, auto_workspace=?,
                    pinned=?, archived=?, unread=?, model=?, backend=?, effort=?, permission_mode=?, harness_mode=?, updated_at=?
                WHERE id=?
                """,
                (
                    new_pid,
                    new_title,
                    new_ws,
                    1 if new_auto else 0,
                    1 if new_pinned else 0,
                    1 if new_archived else 0,
                    1 if new_unread else 0,
                    new_model,
                    new_backend,
                    new_effort,
                    new_perm,
                    new_harness,
                    next_updated_at,
                    session_id,
                ),
            )
            self._conn.commit()
        if new_pid and bump_ts:
            self.touch_project(new_pid)
        return self.get_session(session_id)

    def fork_session(self, session_id: str, *, new_title: str | None = None) -> dict[str, Any] | None:
        """Duplicate an existing chat session AND copy its encrypted messages into a new branch."""
        src = self.get_session(session_id)
        if not src:
            return None
        title = (new_title or f"{src['title']} (Fork)").strip()[:80]
        forked = self.create_session(
            src["persona_id"],
            title=title,
            workspace_dir=src.get("workspace_dir") or "",
            project_id=src.get("project_id") or "",
            auto_workspace=src.get("auto_workspace"),
            model=src.get("model") or "",
            backend=src.get("backend") or "",
            effort=src.get("effort") or "",
            permission_mode=src.get("permission_mode") or "",
            harness_mode=src.get("harness_mode") or "auto",
        )
        if not forked:
            return None
        src_scope = self.persona_scope(src["persona_id"], src["id"])
        dst_scope = self.persona_scope(forked["persona_id"], forked["id"])
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM messages WHERE scope=? ORDER BY created_ts ASC",
                (src_scope,),
            ).fetchall()
            for r in rows:
                self._conn.execute(
                    """
                    INSERT INTO messages(
                        id, scope, channel, sender_role, sender_name, content, lang,
                        attachment_path, attachment_kind, embedding_json, meta_json, created_at, created_ts
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"m_{uuid.uuid4().hex[:14]}",
                        dst_scope,
                        r["channel"],
                        r["sender_role"],
                        r["sender_name"],
                        r["content"],
                        r["lang"],
                        r["attachment_path"],
                        r["attachment_kind"],
                        r["embedding_json"],
                        r["meta_json"],
                        r["created_at"],
                        r["created_ts"],
                    ),
                )
            self._conn.commit()
        return forked

    def export_session_markdown(self, persona_id: str, session_id: str | None = None) -> tuple[str, str]:
        """Export a chat session as a clean Markdown transcript `(filename, content)`."""
        sess = self.get_session(session_id) if session_id else None
        title = (sess or {}).get("title") or f"{persona_id}_chat"
        scope = self.persona_scope(persona_id, session_id)
        msgs = self.get_recent_messages(scope, limit=500)
        lines = [f"# {title}", ""]
        if sess and sess.get("workspace_dir"):
            lines.append(f"- **Workspace:** `{sess['workspace_dir']}`")
        lines.append(f"- **Exported:** {_utcnow()}")
        lines.append(f"- **Messages:** {len(msgs)}")
        lines.append("")
        for m in msgs:
            who = "User" if m["sender_role"] == "user" else (m.get("sender_name") or "Assistant")
            ts = m.get("created_at") or ""
            lines.append(f"## {who} ({ts})")
            lines.append("")
            lines.append(m.get("content") or "")
            lines.append("")
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", title).strip("_")[:48] or "chat"
        return f"{slug}.md", "\n".join(lines).strip() + "\n"

    def count_scope_messages(self, scope: str) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS c FROM messages WHERE scope=?", (scope,)).fetchone()
            return int(row["c"]) if row else 0

    def touch_session(self, session_id: str) -> None:
        cur = self.get_session(session_id)
        with self._lock:
            self._conn.execute("UPDATE chat_sessions SET updated_at=? WHERE id=?", (_utcnow(), session_id))
            self._conn.commit()
        if cur and cur.get("project_id"):
            self.touch_project(cur["project_id"])

    def delete_session(self, session_id: str) -> bool:
        cur = self.get_session(session_id)
        if not cur:
            return False
        with self._lock:
            side_ids = [
                r["id"]
                for r in self._conn.execute(
                    "SELECT id FROM chat_sessions WHERE parent_session_id=? AND kind='side'", (session_id,)
                ).fetchall()
            ]
        for side_id in side_ids:
            self.delete_session(side_id)
        scope = self.persona_scope(cur["persona_id"], session_id)
        with self._lock:
            self._conn.execute("DELETE FROM messages WHERE scope=?", (scope,))
            self._conn.execute("DELETE FROM turn_transcripts WHERE scope=?", (scope,))
            self._conn.execute("DELETE FROM chat_sessions WHERE id=?", (session_id,))
            self._conn.commit()
        return True

    # ── KV state (active persona per channel, owner profile, auth) ─

    def set_kv(self, key: str, value: Any, encrypt: bool = False) -> None:
        raw = json.dumps(value, ensure_ascii=False)
        stored = self.cipher.encrypt(raw) if encrypt else raw
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO kv_state(key, value, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                """,
                (key, stored, _utcnow()),
            )
            self._conn.commit()

    def get_kv(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._conn.execute("SELECT value FROM kv_state WHERE key=?", (key,)).fetchone()
        if not row:
            return default
        raw = self.cipher.decrypt(row["value"])
        try:
            return json.loads(raw)
        except Exception:
            return default

    def delete_kv(self, key: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM kv_state WHERE key=?", (key,))
            self._conn.commit()

    # ── Encrypted Remote LLM Provider API Key Vault (Fernet AES+HMAC) ─

    def _read_provider_vault(self) -> dict[str, dict[str, Any]]:
        data = self.get_kv("remote_provider_vault", {})
        return data if isinstance(data, dict) else {}

    def get_provider_secret(self, provider_id: str) -> dict[str, Any] | None:
        pid = (provider_id or "").lower().strip()
        vault = self._read_provider_vault()
        rec = vault.get(pid)
        return dict(rec) if isinstance(rec, dict) else None

    def set_provider_secret(
        self,
        provider_id: str,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        models: list[dict[str, Any]] | None = None,
        oauth: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        pid = (provider_id or "").lower().strip()
        vault = self._read_provider_vault()
        cur = dict(vault.get(pid) or {})
        if oauth is not None:  # subscription sign-in tokens (core/subscriptions); {} removes them
            if oauth:
                cur["oauth"] = oauth
            else:
                cur.pop("oauth", None)
        if api_key is not None:
            cur["api_key"] = api_key.strip()
        if base_url is not None:
            cur["base_url"] = base_url.strip().rstrip("/")
        if models is not None:
            cur["models"] = models
        cur["updated_at"] = _utcnow()
        vault[pid] = cur
        # Always force encrypt=True so API keys are Fernet-encrypted at rest!
        self.set_kv("remote_provider_vault", vault, encrypt=True)
        return cur

    def update_provider_models_cache(self, provider_id: str, models: list[dict[str, Any]]) -> None:
        self.set_provider_secret(provider_id, models=models)

    def delete_provider_secret(self, provider_id: str) -> bool:
        pid = (provider_id or "").lower().strip()
        vault = self._read_provider_vault()
        if pid not in vault:
            return False
        del vault[pid]
        self.set_kv("remote_provider_vault", vault, encrypt=True)
        return True

    # ── Cross-Project Shareable Media Links (`mya-media://<id>/<name>`) ─

    def create_or_get_media_share(
        self,
        *,
        path: str,
        filename: str,
        kind: str = "file",
        size_bytes: int = 0,
        source_project: str = "",
    ) -> dict[str, Any]:
        norm = str(Path(path).expanduser().resolve())
        with self._lock:
            row = self._conn.execute("SELECT * FROM media_shares WHERE path=?", (norm,)).fetchone()
            if row:
                return dict(row)
            sid = f"m_{uuid.uuid4().hex[:8]}"
            now = _utcnow()
            self._conn.execute(
                """
                INSERT INTO media_shares(id, path, filename, kind, size_bytes, source_project, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (sid, norm, filename or Path(norm).name, kind, int(size_bytes or 0), source_project or "", now),
            )
            self._conn.commit()
            return self.get_media_share(sid) or {}

    def get_media_share(self, share_id: str) -> dict[str, Any] | None:
        sid = (share_id or "").strip()
        if not sid:
            return None
        with self._lock:
            row = self._conn.execute("SELECT * FROM media_shares WHERE id=?", (sid,)).fetchone()
        return dict(row) if row else None

    # ── Contacts & Cross-Channel Identity Unification ──────────────

    def upsert_contact(
        self,
        *,
        channel: str,
        external_id: str,
        name: str = "",
        role: str = "user",
        default_reply_mode: str = "off",
        lang: str = "",
        merge_by_name: bool = True,
    ) -> dict[str, Any]:
        """Find or create a unified contact for (channel, external_id)."""
        ext = external_id.strip()
        clean_name = (name or ext[-6:]).strip()
        with self._lock:
            row = self._conn.execute(
                "SELECT contact_id FROM contact_identities WHERE channel=? AND external_id=?",
                (channel, ext),
            ).fetchone()
            if row:
                cid = row["contact_id"]
                if name:
                    self._conn.execute(
                        "UPDATE contact_identities SET display_name=? WHERE channel=? AND external_id=?",
                        (name, channel, ext),
                    )
                    # Upgrade auto-generated short names to real names
                    existing = self._conn.execute("SELECT name FROM contacts WHERE id=?", (cid,)).fetchone()
                    if existing and (existing["name"] == ext[-6:] or existing["name"] == ext[-4:]):
                        self._conn.execute("UPDATE contacts SET name=? WHERE id=?", (name, cid))
                if lang:
                    self._conn.execute("UPDATE contacts SET lang=? WHERE id=?", (lang, cid))
                self._conn.commit()
                return self.get_contact(cid)  # type: ignore[return-value]

            # Check if a contact with the exact same phone/name already exists for cross-channel unification
            cid = None
            if ext.startswith("+"):
                same_phone = self._conn.execute(
                    "SELECT contact_id FROM contact_identities WHERE external_id=?",
                    (ext,),
                ).fetchone()
                if same_phone:
                    cid = same_phone["contact_id"]
            if cid is None and name and merge_by_name:
                same_name = self._conn.execute(
                    "SELECT id FROM contacts WHERE lower(name)=lower(?)",
                    (name.strip(),),
                ).fetchone()
                if same_name:
                    cid = same_name["id"]

            if cid is None:
                cid = f"c_{uuid.uuid4().hex[:12]}"
                mode = default_reply_mode if default_reply_mode in VALID_REPLY_MODES else "off"
                self._conn.execute(
                    """
                    INSERT INTO contacts(id, name, role, reply_mode, lang, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (cid, clean_name, role, mode, lang, _utcnow()),
                )

            self._conn.execute(
                """
                INSERT OR IGNORE INTO contact_identities(contact_id, channel, external_id, display_name)
                VALUES (?, ?, ?, ?)
                """,
                (cid, channel, ext, clean_name),
            )
            self._conn.commit()
            return self.get_contact(cid)  # type: ignore[return-value]

    def has_contact_identity(self, channel: str, external_id: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM contact_identities WHERE channel=? AND external_id=?", (channel, external_id.strip())
            ).fetchone()
        return row is not None

    def link_contact_identity(self, contact_id: str, channel: str, external_id: str, display_name: str = "") -> bool:
        with self._lock:
            exists = self._conn.execute("SELECT id FROM contacts WHERE id=?", (contact_id,)).fetchone()
            if not exists:
                return False
            self._conn.execute(
                """
                INSERT INTO contact_identities(contact_id, channel, external_id, display_name)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(channel, external_id) DO UPDATE SET contact_id=excluded.contact_id, display_name=excluded.display_name
                """,
                (contact_id, channel, external_id.strip(), display_name),
            )
            self._conn.commit()
            return True

    def _hydrate_contact(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        # Auto-expire timed reply mode
        reply_until = d.get("reply_until")
        if reply_until and d.get("reply_mode") in ("auto", "draft") and time.time() > float(reply_until):
            d["reply_mode"] = "off"
            d["reply_until"] = None
            with self._lock:
                self._conn.execute(
                    "UPDATE contacts SET reply_mode='off', reply_until=NULL WHERE id=?",
                    (d["id"],),
                )
                self._conn.commit()

        d["profile"] = json.loads(self.cipher.decrypt(d.pop("profile_json")) or "{}")
        d["owner_style"] = json.loads(self.cipher.decrypt(d.pop("owner_style_json")) or "{}")
        d["notes"] = self.cipher.decrypt(d.get("notes") or "")
        with self._lock:
            idents = self._conn.execute(
                "SELECT channel, external_id, display_name FROM contact_identities WHERE contact_id=?",
                (d["id"],),
            ).fetchall()
        d["identities"] = [dict(i) for i in idents]
        return d

    def get_contact(self, contact_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM contacts WHERE id=?", (contact_id,)).fetchone()
        return self._hydrate_contact(row) if row else None

    def find_contact(self, query: str) -> dict[str, Any] | None:
        q = query.strip()
        if not q:
            return None
        with self._lock:
            # Exact ID
            row = self._conn.execute("SELECT * FROM contacts WHERE id=?", (q,)).fetchone()
            if row:
                return self._hydrate_contact(row)
            # External ID
            ident = self._conn.execute(
                "SELECT contact_id FROM contact_identities WHERE external_id=?", (q,)
            ).fetchone()
            if ident:
                return self.get_contact(ident["contact_id"])
            # Case-insensitive exact then partial name match
            row = self._conn.execute("SELECT * FROM contacts WHERE lower(name)=lower(?)", (q,)).fetchone()
            if row:
                return self._hydrate_contact(row)
            row = self._conn.execute(
                "SELECT * FROM contacts WHERE lower(name) LIKE lower(?) ORDER BY message_count DESC LIMIT 1",
                (f"%{q}%",),
            ).fetchone()
            return self._hydrate_contact(row) if row else None

    def list_contacts(self, include_admin: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            if include_admin:
                rows = self._conn.execute(
                    "SELECT * FROM contacts ORDER BY last_message_at DESC, message_count DESC"
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM contacts WHERE role != 'admin' ORDER BY last_message_at DESC, created_at DESC"
                ).fetchall()
        return [self._hydrate_contact(r) for r in rows]

    def last_message_previews(self) -> dict[str, dict[str, Any]]:
        """The newest message of every contact, keyed by contact id (for the contact list)."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT m.* FROM messages m
                JOIN (SELECT scope, MAX(created_ts) AS ts FROM messages WHERE scope LIKE 'contact:%' GROUP BY scope) last
                  ON last.scope = m.scope AND last.ts = m.created_ts
                """
            ).fetchall()
        out: dict[str, dict[str, Any]] = {}
        for r in rows:
            m = self._hydrate_message(r)
            cid = m["scope"].split(":", 1)[1]
            out[cid] = {
                "text": (m["content"] or "")[:120],
                "role": m["sender_role"],
                "kind": m["attachment_kind"] or "",
                "ts": m["created_ts"],
            }
        return out

    def get_message(self, message_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM messages WHERE id=?", (message_id,)).fetchone()
        return self._hydrate_message(row) if row else None

    def delete_contact(self, contact_id: str) -> bool:
        """Remove a contact with its messages, notes, facts and drafts. Messages on the phone are not touched."""
        scope = self.contact_scope(contact_id)
        with self._lock:
            row = self._conn.execute("SELECT id FROM contacts WHERE id=?", (contact_id,)).fetchone()
            if not row:
                return False
            self._conn.execute("DELETE FROM messages WHERE scope=?", (scope,))
            self._conn.execute("DELETE FROM turn_transcripts WHERE scope=?", (scope,))
            self._conn.execute("DELETE FROM facts WHERE scope=?", (scope,))
            self._conn.execute("DELETE FROM drafts WHERE contact_id=?", (contact_id,))
            self._conn.execute("DELETE FROM contact_identities WHERE contact_id=?", (contact_id,))
            self._conn.execute("DELETE FROM contacts WHERE id=?", (contact_id,))
            self._conn.commit()
        return True

    @staticmethod
    def _identity_key(channel: str, external_id: str) -> str:
        import hashlib

        return hashlib.sha256(f"{channel}\x00{external_id}".encode("utf-8")).hexdigest()[:32]

    def ignore_identity(self, channel: str, external_id: str) -> None:
        """Remember (as a hash, not the number) that the owner removed this person, so imports skip them."""
        keys = set(self.get_kv("contacts_removed", []) or [])
        keys.add(self._identity_key(channel, external_id))
        self.set_kv("contacts_removed", sorted(keys))

    def unignore_identity(self, channel: str, external_id: str) -> None:
        keys = set(self.get_kv("contacts_removed", []) or [])
        keys.discard(self._identity_key(channel, external_id))
        self.set_kv("contacts_removed", sorted(keys))

    def is_identity_ignored(self, channel: str, external_id: str) -> bool:
        return self._identity_key(channel, external_id) in set(self.get_kv("contacts_removed", []) or [])

    def set_contact_reply_mode(
        self,
        contact_id_or_name: str,
        mode: str,
        duration_minutes: int | None = None,
    ) -> dict[str, Any] | None:
        if mode not in VALID_REPLY_MODES:
            raise ValueError(f"Invalid reply_mode: {mode}. Must be one of {VALID_REPLY_MODES}")
        contact = self.find_contact(contact_id_or_name)
        if not contact:
            return None
        reply_until = (time.time() + duration_minutes * 60) if (duration_minutes and mode != "off") else None
        with self._lock:
            self._conn.execute(
                "UPDATE contacts SET reply_mode=?, reply_until=? WHERE id=?",
                (mode, reply_until, contact["id"]),
            )
            self._conn.commit()
        return self.get_contact(contact["id"])

    def update_contact(
        self,
        contact_id: str,
        *,
        name: str | None = None,
        lang: str | None = None,
        notes: str | None = None,
        profile: dict[str, Any] | None = None,
        owner_style: dict[str, Any] | None = None,
        role: str | None = None,
        reset_dirty: bool = False,
    ) -> dict[str, Any] | None:
        updates: list[str] = []
        params: list[Any] = []
        if name is not None:
            updates.append("name=?")
            params.append(name.strip())
        if lang is not None:
            updates.append("lang=?")
            params.append(lang.strip())
        if role is not None:
            updates.append("role=?")
            params.append(role)
        if notes is not None:
            updates.append("notes=?")
            params.append(self.cipher.encrypt(notes))
        if profile is not None:
            updates.append("profile_json=?")
            params.append(self.cipher.encrypt(json.dumps(profile, ensure_ascii=False)))
            updates.append("profile_updated_at=?")
            params.append(_utcnow())
        if owner_style is not None:
            updates.append("owner_style_json=?")
            params.append(self.cipher.encrypt(json.dumps(owner_style, ensure_ascii=False)))
        if reset_dirty:
            updates.append("messages_since_profile=0")
        if not updates:
            return self.get_contact(contact_id)
        params.append(contact_id)
        with self._lock:
            self._conn.execute(f"UPDATE contacts SET {', '.join(updates)} WHERE id=?", params)
            self._conn.commit()
        return self.get_contact(contact_id)

    def get_contacts_needing_profile(self, burst_threshold: int = 8, idle_seconds: int = 180) -> list[dict[str, Any]]:
        now = time.time()
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM contacts
                WHERE role != 'admin'
                  AND (
                    messages_since_profile >= ?
                    OR (messages_since_profile >= 3 AND last_message_at > 0 AND (? - last_message_at) >= ?)
                  )
                """,
                (burst_threshold, now, idle_seconds),
            ).fetchall()
        return [self._hydrate_contact(r) for r in rows]

    # ── Messages (Strictly Scoped & Encrypted) ─────────────────────

    def add_message(
        self,
        *,
        scope: str,
        channel: str,
        sender_role: str,
        content: str,
        sender_name: str = "",
        lang: str = "",
        attachment_path: str | None = None,
        attachment_kind: str | None = None,
        embedding: list[float] | None = None,
        meta: dict[str, Any] | None = None,
        created_ts: float | None = None,
    ) -> dict[str, Any]:
        msg_id = f"m_{uuid.uuid4().hex[:14]}"
        now_iso = _utcnow()
        now_ts = float(created_ts) if created_ts is not None else time.time()
        enc_content = self.cipher.encrypt(content)
        emb_json = json.dumps(embedding) if embedding else None
        meta_json = json.dumps(meta or {}, ensure_ascii=False)

        with self._lock:
            self._conn.execute(
                """
                INSERT INTO messages(
                    id, scope, channel, sender_role, sender_name, content, lang,
                    attachment_path, attachment_kind, embedding_json, meta_json, created_at, created_ts
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    msg_id,
                    scope,
                    channel,
                    sender_role,
                    sender_name,
                    enc_content,
                    lang,
                    attachment_path,
                    attachment_kind,
                    emb_json,
                    meta_json,
                    now_iso,
                    now_ts,
                ),
            )
            if scope.startswith("contact:"):
                cid = scope.split(":", 1)[1]
                self._conn.execute(
                    """
                    UPDATE contacts
                    SET message_count = message_count + 1,
                        messages_since_profile = messages_since_profile + 1,
                        last_message_at = ?
                    WHERE id = ?
                    """,
                    (now_ts, cid),
                )
            elif ":s:" in scope:
                sid = scope.split(":s:", 1)[1]
                if sid:
                    self._conn.execute(
                        "UPDATE chat_sessions SET updated_at=? WHERE id=?",
                        (now_iso, sid),
                    )
            self._conn.commit()

        return {
            "id": msg_id,
            "scope": scope,
            "channel": channel,
            "sender_role": sender_role,
            "sender_name": sender_name,
            "content": content,
            "lang": lang,
            "attachment_path": attachment_path,
            "attachment_kind": attachment_kind,
            "meta": meta or {},
            "created_at": now_iso,
            "created_ts": now_ts,
        }

    def _hydrate_message(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "scope": row["scope"],
            "channel": row["channel"],
            "sender_role": row["sender_role"],
            "sender_name": row["sender_name"],
            "content": self.cipher.decrypt(row["content"]),
            "lang": row["lang"],
            "attachment_path": row["attachment_path"],
            "attachment_kind": row["attachment_kind"],
            "meta": json.loads(row["meta_json"] or "{}"),
            "created_at": row["created_at"],
            "created_ts": row["created_ts"],
        }

    def get_recent_messages(self, scope: str, limit: int = 20) -> list[dict[str, Any]]:
        """Strictly retrieves messages belonging ONLY to `scope`."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM messages WHERE scope=? ORDER BY created_ts DESC LIMIT ?",
                (scope, limit),
            ).fetchall()
        rows.reverse()
        return [self._hydrate_message(r) for r in rows]

    def find_contact_id_by_identity(self, channel: str, external_id: str) -> str | None:
        ext = (external_id or "").strip()
        if not ext:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT contact_id FROM contact_identities WHERE channel=? AND external_id=? LIMIT 1",
                (channel, ext),
            ).fetchone()
            if not row:
                row = self._conn.execute(
                    "SELECT contact_id FROM contact_identities WHERE external_id=? LIMIT 1",
                    (ext,),
                ).fetchone()
        return str(row["contact_id"]) if row else None

    def update_contact_message_receipts(
        self, contact_id: str, signal_timestamps: list[int], status: str
    ) -> list[str]:
        """Upgrade outbound message receipt status (`sent` -> `delivered` -> `read`) by Signal timestamp."""
        rank = {"": 0, "sent": 1, "delivered": 2, "read": 3}
        target_rank = rank.get(status, 0)
        ts_set = {int(t) for t in signal_timestamps if t}
        if not target_rank or not ts_set:
            return []
        scope = self.contact_scope(contact_id)
        updated_ids: list[str] = []
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, meta_json FROM messages WHERE scope=? AND sender_role != 'contact' "
                "ORDER BY created_ts DESC LIMIT 200",
                (scope,),
            ).fetchall()
            for r in rows:
                try:
                    meta = json.loads(r["meta_json"] or "{}")
                except Exception:
                    meta = {}
                mts = int(meta.get("signal_ts") or 0)
                if mts not in ts_set:
                    continue
                cur_rank = rank.get(str(meta.get("status") or ""), 0)
                if target_rank > cur_rank:
                    meta["status"] = status
                    self._conn.execute(
                        "UPDATE messages SET meta_json=? WHERE id=?",
                        (json.dumps(meta, ensure_ascii=False), r["id"]),
                    )
                    updated_ids.append(r["id"])
            if updated_ids:
                self._conn.commit()
        return updated_ids

    def find_scheduled_task_for_signal_ts(self, contact_id: str, signal_ts: int) -> str | None:
        """Look up which scheduled task sent the outbound message matching `signal_ts`."""
        ts_val = int(signal_ts or 0)
        if not contact_id or not ts_val:
            return None
        scope = self.contact_scope(contact_id)
        with self._lock:
            rows = self._conn.execute(
                "SELECT meta_json FROM messages WHERE scope=? AND sender_role != 'contact' "
                "ORDER BY created_ts DESC LIMIT 200",
                (scope,),
            ).fetchall()
        for r in rows:
            try:
                meta = json.loads(r["meta_json"] or "{}")
            except Exception:
                continue
            if int(meta.get("signal_ts") or 0) == ts_val:
                tid = str(meta.get("scheduled_task_id") or "").strip()
                if tid:
                    return tid
        return None

    def clear_scope_messages(self, scope: str) -> int:
        with self._lock:
            cur = self._conn.execute("DELETE FROM messages WHERE scope=?", (scope,))
            self._conn.execute("DELETE FROM turn_transcripts WHERE scope=?", (scope,))
            self._conn.commit()
            return cur.rowcount

    def delete_messages_by_ids(self, scope: str, message_ids: list[str]) -> int:
        if not message_ids:
            return 0
        marks = ",".join("?" for _ in message_ids)
        with self._lock:
            cur = self._conn.execute(
                f"DELETE FROM messages WHERE scope=? AND id IN ({marks})", (scope, *message_ids)
            )
            self._conn.execute(
                f"DELETE FROM turn_transcripts WHERE scope=? AND message_id IN ({marks})", (scope, *message_ids)
            )
            self._conn.commit()
            return cur.rowcount

    def save_turn_transcript(self, message_id: str, scope: str, transcript: list[dict[str, Any]]) -> None:
        if not message_id or not transcript:
            return
        blob = self.cipher.encrypt(json.dumps(transcript, ensure_ascii=False))
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO turn_transcripts(message_id, scope, data, created_ts) VALUES (?, ?, ?, ?)",
                (message_id, scope, blob, time.time()),
            )
            self._conn.commit()

    def get_turn_transcripts(self, scope: str, message_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
        if not message_ids:
            return {}
        marks = ",".join("?" for _ in message_ids)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT message_id, data FROM turn_transcripts WHERE scope=? AND message_id IN ({marks})",
                (scope, *message_ids),
            ).fetchall()
        out: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            try:
                val = json.loads(self.cipher.decrypt(r["data"]))
                if isinstance(val, list):
                    out[r["message_id"]] = val
            except Exception:
                continue
        return out

    # ── Checkpoints (per-turn snapshots of a project folder; see core/checkpoints.py) ─

    def add_checkpoint(
        self,
        *,
        scope: str,
        workspace_dir: str,
        commit_sha: str,
        session_id: str = "",
        persona_id: str = "",
        message_id: str = "",
        kind: str = "turn",
        label: str = "",
    ) -> dict[str, Any]:
        row = {
            "id": f"cp_{uuid.uuid4().hex[:12]}",
            "scope": scope,
            "session_id": session_id or "",
            "persona_id": persona_id or "",
            "message_id": message_id or "",
            "workspace_dir": workspace_dir,
            "commit_sha": commit_sha,
            "kind": kind,
            "label": label[:300],
            "created_ts": time.time(),
        }
        with self._lock:
            self._conn.execute(
                "INSERT INTO checkpoints(id, scope, session_id, persona_id, message_id, workspace_dir, commit_sha, "
                "kind, label, created_ts) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    row["id"], scope, row["session_id"], row["persona_id"], row["message_id"], workspace_dir,
                    commit_sha, kind, self.cipher.encrypt(row["label"]), row["created_ts"],
                ),
            )
            self._conn.commit()
        return row

    def _checkpoint_row(self, r: sqlite3.Row) -> dict[str, Any]:
        d = dict(r)
        try:
            d["label"] = self.cipher.decrypt(d.get("label") or "")
        except Exception:
            d["label"] = ""
        return d

    def list_checkpoints(self, scope: str, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM checkpoints WHERE scope=? ORDER BY created_ts DESC LIMIT ?", (scope, int(limit))
            ).fetchall()
        return [self._checkpoint_row(r) for r in rows]

    def get_checkpoint(self, checkpoint_id: str) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM checkpoints WHERE id=?", (checkpoint_id,)).fetchone()
        return self._checkpoint_row(r) if r else None

    # ── Scheduled tasks (core/scheduler.py) ─

    _SCHED_FIELDS = (
        "name", "prompt", "persona_id", "schedule", "session_id", "workspace_dir", "deliver", "enabled",
        "last_run_ts", "next_run_ts", "last_status", "last_result", "msg_format", "allow_stop",
    )

    def _sched_row(self, r: sqlite3.Row) -> dict[str, Any]:
        d = dict(r)
        for k in ("prompt", "last_result"):
            try:
                d[k] = self.cipher.decrypt(d.get(k) or "")
            except Exception:
                d[k] = ""
        d["enabled"] = bool(d.get("enabled"))
        d["msg_format"] = str(d.get("msg_format") or "auto")
        d["allow_stop"] = bool(d.get("allow_stop", 1))
        return d

    def add_scheduled_task(self, **fields: Any) -> dict[str, Any]:
        now = _utcnow()
        row = {
            "id": f"st_{uuid.uuid4().hex[:10]}",
            "name": str(fields.get("name") or "Task")[:120],
            "prompt": str(fields.get("prompt") or ""),
            "persona_id": str(fields.get("persona_id") or "age"),
            "schedule": str(fields.get("schedule") or ""),
            "session_id": str(fields.get("session_id") or ""),
            "workspace_dir": str(fields.get("workspace_dir") or ""),
            "deliver": str(fields.get("deliver") or ""),
            "enabled": 1 if fields.get("enabled", True) else 0,
            "next_run_ts": float(fields.get("next_run_ts") or 0),
            "msg_format": str(fields.get("msg_format") or "auto")[:24],
            "allow_stop": 1 if fields.get("allow_stop", True) else 0,
        }
        with self._lock:
            self._conn.execute(
                "INSERT INTO scheduled_tasks(id, name, prompt, persona_id, schedule, session_id, workspace_dir, deliver, "
                "enabled, next_run_ts, msg_format, allow_stop, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    row["id"], row["name"], self.cipher.encrypt(row["prompt"]), row["persona_id"], row["schedule"],
                    row["session_id"], row["workspace_dir"], row["deliver"], row["enabled"], row["next_run_ts"],
                    row["msg_format"], row["allow_stop"], now, now,
                ),
            )
            self._conn.commit()
        return self.get_scheduled_task(row["id"]) or row

    def list_scheduled_tasks(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM scheduled_tasks ORDER BY created_at").fetchall()
        return [self._sched_row(r) for r in rows]

    def get_scheduled_task(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM scheduled_tasks WHERE id=?", (task_id,)).fetchone()
        return self._sched_row(r) if r else None

    def update_scheduled_task(self, task_id: str, **fields: Any) -> dict[str, Any] | None:
        sets: list[str] = []
        vals: list[Any] = []
        for k, v in fields.items():
            if k not in self._SCHED_FIELDS:
                continue
            if k in ("prompt", "last_result"):
                v = self.cipher.encrypt(str(v or ""))
            elif k in ("enabled", "allow_stop"):
                v = 1 if v else 0
            elif k == "msg_format":
                v = str(v or "auto")[:24]
            sets.append(f"{k}=?")
            vals.append(v)
        if not sets:
            return self.get_scheduled_task(task_id)
        sets.append("updated_at=?")
        vals.append(_utcnow())
        with self._lock:
            self._conn.execute(f"UPDATE scheduled_tasks SET {', '.join(sets)} WHERE id=?", (*vals, task_id))
            self._conn.commit()
        return self.get_scheduled_task(task_id)

    def delete_scheduled_task(self, task_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM scheduled_tasks WHERE id=?", (task_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def prune_checkpoints(self, older_than_ts: float) -> int:
        with self._lock:
            cur = self._conn.execute("DELETE FROM checkpoints WHERE created_ts < ?", (older_than_ts,))
            self._conn.commit()
            return cur.rowcount

    def delete_messages_from(self, scope: str, message_id: str) -> int:
        """Delete `message_id` and all subsequent messages within `scope` (for Edit & Resend)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT created_ts FROM messages WHERE id=? AND scope=?",
                (message_id, scope),
            ).fetchone()
            if not row:
                return 0
            ts = float(row["created_ts"])
            cur = self._conn.execute(
                "DELETE FROM messages WHERE scope=? AND (created_ts > ? OR id = ?)",
                (scope, ts, message_id),
            )
            self._conn.execute(
                "DELETE FROM turn_transcripts WHERE scope=? AND message_id NOT IN (SELECT id FROM messages WHERE scope=?)",
                (scope, scope),
            )
            self._conn.commit()
            return cur.rowcount

    def search_messages(
        self,
        scope: str,
        query: str,
        query_embedding: list[float] | None = None,
        top_k: int = 6,
    ) -> list[dict[str, Any]]:
        """Hybrid lexical + vector search strictly restricted to ONE `scope`."""
        q_tokens = _tokenize(query)
        q_lower = query.lower().strip()
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM messages WHERE scope=? ORDER BY created_ts DESC LIMIT 500",
                (scope,),
            ).fetchall()

        scored: list[tuple[float, dict[str, Any]]] = []
        now = time.time()
        for row in rows:
            msg = self._hydrate_message(row)
            text = msg["content"]
            lex_score = 0.0
            if q_lower and q_lower in text.lower():
                lex_score += 2.0
            t_tokens = _tokenize(text)
            if q_tokens and t_tokens:
                overlap = len(q_tokens & t_tokens)
                lex_score += overlap / math.sqrt(len(q_tokens) * len(t_tokens))

            vec_score = 0.0
            if query_embedding and row["embedding_json"]:
                try:
                    emb = json.loads(row["embedding_json"])
                    vec_score = max(0.0, _cosine(query_embedding, emb))
                except Exception:
                    pass

            combined = (0.65 * vec_score + 0.35 * lex_score) if query_embedding else lex_score
            if combined > 0.05:
                age_days = max(0.0, (now - msg["created_ts"]) / 86400.0)
                recency_boost = 1.0 / (1.0 + 0.02 * age_days)
                scored.append((combined * recency_boost, msg))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [m for _, m in scored[:top_k]]

    # ── Structured Facts (Strictly Scoped & Encrypted) ─────────────

    def add_fact(
        self,
        *,
        scope: str,
        content: str,
        category: str = "general",
        confidence: float = 0.85,
        pinned: bool = False,
        embedding: list[float] | None = None,
    ) -> dict[str, Any]:
        clean = content.strip()
        if not clean:
            raise ValueError("Fact content cannot be empty")
        # Deduplicate identical fact inside same scope
        existing = self.list_facts(scope, limit=200)
        for item in existing:
            if item["content"].strip().lower() == clean.lower():
                return item

        fact_id = f"f_{uuid.uuid4().hex[:12]}"
        now = _utcnow()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO facts(id, scope, category, content, confidence, pinned, embedding_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    fact_id,
                    scope,
                    category,
                    self.cipher.encrypt(clean),
                    confidence,
                    1 if pinned else 0,
                    json.dumps(embedding) if embedding else None,
                    now,
                    now,
                ),
            )
            self._conn.commit()
        return {
            "id": fact_id,
            "scope": scope,
            "category": category,
            "content": clean,
            "confidence": confidence,
            "pinned": pinned,
            "created_at": now,
            "updated_at": now,
        }

    def list_facts(self, scope: str, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM facts WHERE scope=? ORDER BY pinned DESC, updated_at DESC LIMIT ?",
                (scope, limit),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "scope": r["scope"],
                "category": r["category"],
                "content": self.cipher.decrypt(r["content"]),
                "confidence": r["confidence"],
                "pinned": bool(r["pinned"]),
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]

    def delete_fact(self, fact_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM facts WHERE id=?", (fact_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def search_facts(
        self,
        scope: str,
        query: str,
        query_embedding: list[float] | None = None,
        top_k: int = 8,
    ) -> list[dict[str, Any]]:
        """Hybrid search over facts strictly inside ONE `scope`."""
        q_tokens = _tokenize(query)
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM facts WHERE scope=? ORDER BY pinned DESC, updated_at DESC LIMIT 200",
                (scope,),
            ).fetchall()

        results: list[tuple[float, dict[str, Any]]] = []
        for r in rows:
            fact = {
                "id": r["id"],
                "scope": r["scope"],
                "category": r["category"],
                "content": self.cipher.decrypt(r["content"]),
                "confidence": r["confidence"],
                "pinned": bool(r["pinned"]),
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }
            score = 0.25 if fact["pinned"] else 0.0
            f_tokens = _tokenize(fact["content"])
            if q_tokens and f_tokens:
                score += len(q_tokens & f_tokens) / math.sqrt(len(q_tokens) * len(f_tokens))
            if query_embedding and r["embedding_json"]:
                try:
                    score += max(0.0, _cosine(query_embedding, json.loads(r["embedding_json"])))
                except Exception:
                    pass
            results.append((score, fact))
        results.sort(key=lambda p: p[0], reverse=True)
        return [f for _, f in results[:top_k]]

    # ── Owner Profile ──────────────────────────────────────────────

    def get_owner_profile(self) -> dict[str, Any]:
        return self.get_kv("owner_profile", default={}) or {}

    def update_owner_profile(self, profile: dict[str, Any]) -> None:
        self.set_kv("owner_profile", profile, encrypt=True)

    # ── Draft Queue (Copilot / Draft-Approval Mode) ────────────────

    def create_draft(
        self,
        *,
        contact_id: str,
        channel: str,
        external_id: str,
        incoming_text: str,
        draft_text: str,
    ) -> dict[str, Any]:
        did = f"d_{uuid.uuid4().hex[:12]}"
        now = _utcnow()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO drafts(id, contact_id, channel, external_id, incoming_text, draft_text, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (
                    did,
                    contact_id,
                    channel,
                    external_id,
                    self.cipher.encrypt(incoming_text),
                    self.cipher.encrypt(draft_text),
                    now,
                ),
            )
            self._conn.commit()
        return self.get_draft(did)  # type: ignore[return-value]

    def get_draft(self, draft_id: str) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM drafts WHERE id=?", (draft_id,)).fetchone()
        if not r:
            return None
        contact = self.get_contact(r["contact_id"])
        return {
            "id": r["id"],
            "contact_id": r["contact_id"],
            "contact_name": contact["name"] if contact else r["external_id"],
            "channel": r["channel"],
            "external_id": r["external_id"],
            "incoming_text": self.cipher.decrypt(r["incoming_text"]),
            "draft_text": self.cipher.decrypt(r["draft_text"]),
            "status": r["status"],
            "created_at": r["created_at"],
            "resolved_at": r["resolved_at"],
        }

    def list_drafts(self, status: str = "pending") -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id FROM drafts WHERE status=? ORDER BY created_at DESC LIMIT 50",
                (status,),
            ).fetchall()
        out = []
        for r in rows:
            d = self.get_draft(r["id"])
            if d:
                out.append(d)
        return out

    def resolve_draft(self, draft_id: str, status: str, edited_text: str | None = None) -> dict[str, Any] | None:
        with self._lock:
            if edited_text is not None:
                self._conn.execute(
                    "UPDATE drafts SET status=?, draft_text=?, resolved_at=? WHERE id=?",
                    (status, self.cipher.encrypt(edited_text), _utcnow(), draft_id),
                )
            else:
                self._conn.execute(
                    "UPDATE drafts SET status=?, resolved_at=? WHERE id=?",
                    (status, _utcnow(), draft_id),
                )
            self._conn.commit()
        return self.get_draft(draft_id)

    # ── Audit Log ──────────────────────────────────────────────────

    def log_audit(self, scope: str, event_type: str, summary: str, detail: dict[str, Any] | None = None) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO audit_log(scope, event_type, summary, detail_json, created_at) VALUES (?, ?, ?, ?, ?)",
                (scope, event_type, summary, json.dumps(detail or {}, ensure_ascii=False), _utcnow()),
            )
            self._conn.commit()

    def get_stats(self) -> dict[str, Any]:
        with self._lock:
            contacts = self._conn.execute("SELECT COUNT(*) FROM contacts WHERE role != 'admin'").fetchone()[0]
            messages = self._conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            facts = self._conn.execute("SELECT COUNT(*) FROM facts").fetchone()[0]
            pending_drafts = self._conn.execute("SELECT COUNT(*) FROM drafts WHERE status='pending'").fetchone()[0]
        return {
            "contacts": contacts,
            "messages": messages,
            "facts": facts,
            "pending_drafts": pending_drafts,
        }
