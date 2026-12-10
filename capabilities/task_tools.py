"""
Blob Assistant — Persistent Session Task / Plan Tracker (`manage_tasks`).

Gives the Agent Claude-Code-grade multi-step progress tracking per chat session,
persisted in SQLite `kv_state` and streamed live to the WebApp UI (`task_list_update`).
"""

from __future__ import annotations

from typing import Any

from capabilities.registry import ToolContext, tool

_VALID_STATUSES = {"pending", "in_progress", "done", "error"}


def _kv_key(scope: str) -> str:
    return f"tasks:{scope or 'default'}"


def get_session_tasks(db, scope: str) -> list[dict[str, Any]]:
    if db is None:
        return []
    raw = db.get_kv(_kv_key(scope), [])
    return raw if isinstance(raw, list) else []


def _format_tasks(tasks: list[dict[str, Any]]) -> str:
    if not tasks:
        return "📋 Görev listesi boş."
    done_n = sum(1 for t in tasks if t.get("status") == "done")
    icons = {"done": "✅", "in_progress": "⏳", "pending": "○", "error": "❌"}
    lines = [f"📋 Görev Listesi ({done_n}/{len(tasks)} tamamlandı):"]
    for t in tasks:
        ico = icons.get(t.get("status", "pending"), "○")
        note = f" — {t['note']}" if t.get("note") else ""
        lines.append(f"  {ico} [{t.get('id')}] {t.get('title')}{note}")
    return "\n".join(lines)


@tool(
    name="manage_tasks",
    description=(
        "Keep a live task list (plan/checklist) for multi-step work; the user sees it as a progress bar. "
        "Create it at the start of any task with 3+ steps (`set`), mark exactly one step `in_progress` while you work "
        "on it, mark it `done` as soon as it is verified, `error` if you are blocked (with a note). The turn is not "
        "finished while steps are still pending. Actions: set | add | update | list | clear."
    ),
    group="files",
    risk="safe",
    parameters={
        "action": {"type": "string", "description": "set | add | update | list | clear", "required": True},
        "tasks": {
            "type": "array",
            "description": "For `set`: [{'id':'1', 'title':'...', 'status':'pending|in_progress|done|error', 'note':''}]",
        },
        "task_id": {"type": "string", "description": "Task id for `update`"},
        "title": {"type": "string", "description": "Task title for `add`/`update`"},
        "status": {"type": "string", "description": "pending | in_progress | done | error"},
        "note": {"type": "string", "description": "Short result or status note"},
    },
    keywords=["plan", "görev", "todo", "liste", "adım", "takip", "checklist", "tasks"],
)
async def manage_tasks(
    action: str,
    tasks: list[dict[str, Any]] | None = None,
    task_id: str = "",
    title: str = "",
    status: str = "",
    note: str = "",
    ctx: ToolContext | None = None,
) -> str:
    act = (action or "list").strip().lower()
    scope = ctx.scope if ctx else "default"
    db = ctx.db if ctx else None
    cur = list(get_session_tasks(db, scope))

    if act == "list":
        return _format_tasks(cur)

    if act == "clear":
        cur = []
    elif act == "set":
        if not isinstance(tasks, list):
            return "❌ `set` için `tasks` listesi gereklidir."
        normalized: list[dict[str, Any]] = []
        for idx, item in enumerate(tasks, 1):
            if isinstance(item, str):
                normalized.append({"id": str(idx), "title": item.strip(), "status": "pending", "note": ""})
            elif isinstance(item, dict):
                st = str(item.get("status") or "pending").strip().lower()
                if st not in _VALID_STATUSES:
                    st = "pending"
                normalized.append(
                    {
                        "id": str(item.get("id") or idx),
                        "title": str(item.get("title") or f"Step {idx}").strip()[:180],
                        "status": st,
                        "note": str(item.get("note") or "").strip()[:240],
                    }
                )
        cur = normalized[:30]
    elif act == "add":
        clean_title = (title or "").strip()
        if not clean_title:
            return "❌ `add` için `title` gereklidir."
        st = (status or "pending").strip().lower()
        if st not in _VALID_STATUSES:
            st = "pending"
        new_id = (task_id or "").strip() or str(len(cur) + 1)
        cur.append({"id": new_id, "title": clean_title[:180], "status": st, "note": (note or "").strip()[:240]})
    elif act == "update":
        tid = str(task_id or "").strip()
        hit = next((t for t in cur if str(t.get("id")) == tid), None)
        if not hit:
            return f"❌ Görev bulunamadı: id=`{tid}`\n" + _format_tasks(cur)
        if status.strip():
            st = status.strip().lower()
            if st in _VALID_STATUSES:
                hit["status"] = st
        if title.strip():
            hit["title"] = title.strip()[:180]
        if note.strip():
            hit["note"] = note.strip()[:240]
    else:
        return f"❌ Bilinmeyen `manage_tasks` aksiyonu: {action}"

    if db is not None:
        db.set_kv(_kv_key(scope), cur)

    if ctx and ctx.bus:
        if ":s:" in scope:
            sid = scope.split(":s:", 1)[1]
        elif "::" in scope:
            sid = scope.split("::", 1)[1]
        else:
            sid = "default"
        try:
            await ctx.bus.publish(
                "task_list_update",
                {
                    "persona_id": ctx.persona_id or "age",
                    "session_id": sid,
                    "tasks": cur,
                },
            )
        except Exception:
            pass

    return _format_tasks(cur)
