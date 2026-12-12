"""
Blob Assistant — `schedule_task`: let the agent set up, list and remove scheduled tasks (core/scheduler.py).
Creating one always needs the user's approval; scheduled runs never approve anything on the user's behalf.
"""

from __future__ import annotations

from datetime import datetime

from capabilities.registry import ToolContext, tool
from core.models import ToolResult


def _fmt_ts(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M") if ts else "—"


@tool(
    name="schedule_task",
    description=(
        "Scheduled tasks: a prompt that runs by itself at set times in its own chat (e.g. 'every weekday at 9, "
        "summarize the news', 'every 2h check the build'). action=create needs name, prompt and schedule; the "
        "user approves it first. schedule: cron with 5 fields ('0 9 * * 1-5'), 'every 30m' / 'every 2h' / "
        "'every 1d' (at least 5 minutes), or 'once 2026-12-24 09:00' (local time). deliver: chat (default), or "
        "telegram / signal / whatsapp to also send the result to the user there. action=list shows them; "
        "action=delete / pause / resume take task_id."
    ),
    group="memory",
    risk="moderate",
    parameters={
        "action": {"type": "string", "description": "create | list | delete | pause | resume", "required": True},
        "name": {"type": "string", "description": "Short name, e.g. 'Morning news'"},
        "prompt": {"type": "string", "description": "What to do on each run, written as a complete instruction"},
        "schedule": {"type": "string", "description": "'0 9 * * 1-5', 'every 2h' or 'once 2026-12-24 09:00'"},
        "deliver": {"type": "string", "description": "chat | telegram | signal | whatsapp"},
        "task_id": {"type": "string", "description": "For delete / pause / resume"},
    },
    keywords=[
        "schedule", "zamanla", "zamanlayıcı", "zamanlayici", "timer", "her gün", "her sabah",
        "cron", "hatırlat", "remind", "every day", "periyodik", "tekrar", "dakika", "saat",
    ],
)
def schedule_task(
    action: str,
    name: str = "",
    prompt: str = "",
    schedule: str = "",
    deliver: str = "",
    task_id: str = "",
    ctx: ToolContext | None = None,
) -> ToolResult:
    from core import scheduler as sch

    db = getattr(ctx, "db", None) if ctx else None
    if db is None:
        return ToolResult.error("Scheduled tasks are not available here.")
    act = (action or "").strip().lower()
    if act == "list":
        tasks = db.list_scheduled_tasks()
        if not tasks:
            return ToolResult(text="No scheduled tasks.")
        lines = []
        for t in tasks:
            try:
                when = sch.describe(t["schedule"])
            except sch.ScheduleError:
                when = t["schedule"]
            state = "on" if t["enabled"] else "paused"
            lines.append(
                f"- {t['id']} · {t['name']} · {when} · {state} · next {_fmt_ts(t['next_run_ts'])} · "
                f"last {t['last_status'] or '—'} · deliver {t['deliver'] or 'chat'}"
            )
        return ToolResult(text="\n".join(lines))
    if act == "create":
        if not (prompt or "").strip() or not (schedule or "").strip():
            return ToolResult.error("create needs `prompt` and `schedule`.")
        try:
            s = sch.validate(schedule)
            nxt = sch.next_run(s)
        except sch.ScheduleError as exc:
            return ToolResult.error(f"Bad schedule: {exc}")
        if not nxt:
            return ToolResult.error("That time is already in the past.")
        d = (deliver or "").strip().lower()
        if d not in ("", "chat", *sch.CHANNELS):
            return ToolResult.error("deliver must be chat, telegram, signal or whatsapp.")
        t = db.add_scheduled_task(
            name=(name or prompt.strip().splitlines()[0])[:60],
            prompt=prompt.strip(),
            persona_id=getattr(ctx, "persona_id", "") or "age",
            schedule=s,
            deliver="" if d == "chat" else d,
            workspace_dir=getattr(ctx, "workspace_dir", "") or "",
            next_run_ts=nxt,
        )
        note = ""
        if t["deliver"] and not db.get_kv(f"owner_target:{t['deliver']}", ""):
            note = f" The user has not messaged Blob on {t['deliver']} yet; results go there after they do once."
        return ToolResult(
            text=f"✅ Scheduled `{t['name']}` ({t['id']}): {sch.describe(s)}, first run {_fmt_ts(nxt)}. "
            f"Runs appear in the chat '⏰ {t['name']}'.{note}"
        )
    if act in ("delete", "pause", "resume"):
        t = db.get_scheduled_task(task_id) if task_id else None
        if not t:
            return ToolResult.error("Give a valid task_id (action=list shows them).")
        if act == "delete":
            db.delete_scheduled_task(task_id)
            return ToolResult(text=f"Deleted scheduled task `{t['name']}`.")
        if act == "pause":
            db.update_scheduled_task(task_id, enabled=False)
            return ToolResult(text=f"Paused `{t['name']}`.")
        nxt = sch.next_run(t["schedule"])
        if not nxt:
            return ToolResult.error("This one-time task is over; create a new one.")
        db.update_scheduled_task(task_id, enabled=True, next_run_ts=nxt)
        return ToolResult(text=f"Resumed `{t['name']}`; next run {_fmt_ts(nxt)}.")
    return ToolResult.error("action must be create, list, delete, pause or resume.")
