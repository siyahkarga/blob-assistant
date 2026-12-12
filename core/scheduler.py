"""
Blob Assistant — scheduled tasks.

A scheduled task is a prompt that runs by itself at set times, in its own chat ("⏰ <name>"), with the Agent or the
Assistant. The answer stays in that chat and can also be sent to you on Telegram, Signal or WhatsApp.

Schedules (local time):
  * cron, 5 fields:        "0 9 * * 1-5"   (minute hour day-of-month month day-of-week; 0/7 = Sunday)
  * every N minutes/hours: "every 30m", "every 2h", "every 1d"
  * once:                  "once 2026-12-24 09:00"

Runs happen without anyone watching, so nothing is approved on your behalf: an action that needs approval waits for
you in the app (and is refused when it times out); the run's report says what was held.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime, timedelta
from typing import Any

log = logging.getLogger("my_assistant.scheduler")

_DOW_NAMES = {"sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6}
_MON_NAMES = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_EVERY_RE = re.compile(r"^every\s+(\d+)\s*(s|sec|secs|seconds?|m|min|mins|minutes?|h|hours?|d|days?)$", re.I)
_ONCE_RE = re.compile(r"^once\s+(\d{4}-\d{2}-\d{2})[ T](\d{1,2}):(\d{2})$", re.I)
MIN_INTERVAL_MIN = 5
MIN_MSG_INTERVAL_SEC = 15
MIN_AI_CONTACT_INTERVAL_SEC = 15
_UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400}
_UNIT_NAMES = {"s": "second", "m": "minute", "h": "hour", "d": "day"}


class ScheduleError(ValueError):
    pass


def _field(spec: str, lo: int, hi: int, names: dict[str, int] | None = None) -> set[int]:
    out: set[int] = set()
    for part in spec.split(","):
        part = part.strip().lower()
        if not part:
            raise ScheduleError(f"empty field in {spec!r}")
        step = 1
        if "/" in part:
            part, st = part.split("/", 1)
            if not st.isdigit() or int(st) < 1:
                raise ScheduleError(f"bad step in {spec!r}")
            step = int(st)
        if names:
            for k, v in names.items():
                part = part.replace(k, str(v))
        if part in ("*", ""):
            a, b = lo, hi
        elif "-" in part:
            x, y = part.split("-", 1)
            if not (x.isdigit() and y.isdigit()):
                raise ScheduleError(f"bad range in {spec!r}")
            a, b = int(x), int(y)
        elif part.isdigit():
            a = b = int(part)
            if step > 1:
                b = hi
        else:
            raise ScheduleError(f"bad value {part!r} in {spec!r}")
        if a < lo or b > hi or a > b:
            raise ScheduleError(f"{spec!r} is outside {lo}-{hi}")
        out.update(range(a, b + 1, step))
    return out


class Cron:
    def __init__(self, expr: str) -> None:
        parts = expr.split()
        if len(parts) != 5:
            raise ScheduleError("a cron schedule has 5 fields: minute hour day-of-month month day-of-week")
        self.minutes = _field(parts[0], 0, 59)
        self.hours = _field(parts[1], 0, 23)
        self.dom = _field(parts[2], 1, 31)
        self.months = _field(parts[3], 1, 12, _MON_NAMES)
        dow = _field(parts[4], 0, 7, _DOW_NAMES)
        self.dow = {0 if d == 7 else d for d in dow}
        self.dom_any = parts[2].strip() == "*"
        self.dow_any = parts[4].strip() == "*"

    def _day_ok(self, d: datetime) -> bool:
        if d.month not in self.months:
            return False
        cron_dow = (d.weekday() + 1) % 7  # Python Monday=0 → cron Monday=1, Sunday=0
        if self.dom_any and self.dow_any:
            return True
        if self.dom_any:
            return cron_dow in self.dow
        if self.dow_any:
            return d.day in self.dom
        return d.day in self.dom or cron_dow in self.dow  # classic cron: either matches

    def next_after(self, after: datetime) -> datetime:
        t = (after + timedelta(minutes=1)).replace(second=0, microsecond=0)
        for _ in range(366 * 2):
            if self._day_ok(t):
                for h in sorted(self.hours):
                    if h < t.hour:
                        continue
                    for m in sorted(self.minutes):
                        if h == t.hour and m < t.minute:
                            continue
                        return t.replace(hour=h, minute=m)
            t = (t + timedelta(days=1)).replace(hour=0, minute=0)
        raise ScheduleError("this schedule never runs")


def validate(schedule: str, *, min_seconds: int = MIN_INTERVAL_MIN * 60) -> str:
    s = " ".join((schedule or "").split())
    if not s:
        raise ScheduleError("schedule is empty")
    m = _EVERY_RE.match(s)
    if m:
        n, unit = int(m.group(1)), m.group(2)[0].lower()
        seconds = n * _UNIT_SECONDS[unit]
        if seconds < min_seconds:
            if min_seconds < 60:
                raise ScheduleError(f"the shortest interval is {min_seconds} seconds")
            raise ScheduleError(f"the shortest interval is {min_seconds // 60} minutes")
        return f"every {n}{unit}"
    if _ONCE_RE.match(s):
        return s.lower()
    Cron(s)
    return s


def next_run(schedule: str, after_ts: float | None = None, *, min_seconds: int = MIN_INTERVAL_MIN * 60) -> float:
    """Next run time (epoch seconds) strictly after `after_ts`; 0 when a one-shot schedule is over."""
    after = datetime.fromtimestamp(after_ts if after_ts is not None else time.time())
    s = validate(schedule, min_seconds=min_seconds)
    m = _EVERY_RE.match(s)
    if m:
        n, unit = int(m.group(1)), m.group(2)[0].lower()
        return (after + timedelta(seconds=n * _UNIT_SECONDS[unit])).timestamp()
    m = _ONCE_RE.match(s)
    if m:
        when = datetime.strptime(f"{m.group(1)} {int(m.group(2)):02d}:{m.group(3)}", "%Y-%m-%d %H:%M")
        return when.timestamp() if when > after else 0.0
    return Cron(s).next_after(after).timestamp()


def describe(schedule: str, *, min_seconds: int = MIN_MSG_INTERVAL_SEC) -> str:
    s = validate(schedule, min_seconds=min_seconds)
    m = _EVERY_RE.match(s)
    if m:
        n, unit = int(m.group(1)), m.group(2)[0].lower()
        return f"every {n} {_UNIT_NAMES[unit]}{'s' if n != 1 else ''}"
    if _ONCE_RE.match(s):
        return s.replace("once ", "once on ")
    parts = s.split()
    if parts[0].isdigit() and parts[1].isdigit() and parts[2] == "*" and parts[3] == "*":
        hhmm = f"{int(parts[1]):02d}:{int(parts[0]):02d}"
        if parts[4] == "*":
            return f"every day at {hhmm}"
        if parts[4] == "1-5":
            return f"weekdays at {hhmm}"
        names = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
        if parts[4].isdigit():
            return f"every {names[int(parts[4]) % 7]} at {hhmm}"
    return f"cron {s}"


CHANNELS = ("telegram", "signal", "whatsapp")
MESSAGE_RUNNER = "msg"  # a scheduled message: no model, the text goes out as written


def message_targets(task: dict[str, Any]) -> list[str]:
    d = str(task.get("deliver") or "")
    return [x for x in d.split(":", 1)[1].split(",") if x] if d.startswith("contacts:") else []


def is_contact_task(task: dict[str, Any]) -> bool:
    return bool(message_targets(task))


def min_seconds_for_task(task: dict[str, Any]) -> int:
    if task.get("persona_id") == MESSAGE_RUNNER:
        return MIN_MSG_INTERVAL_SEC
    if is_contact_task(task):
        return MIN_AI_CONTACT_INTERVAL_SEC
    return MIN_INTERVAL_MIN * 60


class Scheduler:
    """Runs due scheduled tasks inside the daemon (one run per task at a time)."""

    def __init__(self, runtime: Any) -> None:
        self.rt = runtime
        self._running: dict[str, asyncio.Task] = {}
        self._loop_task: asyncio.Task | None = None
        self._wake: asyncio.Event | None = None
        self._bus_hooked: bool = False

    def wake(self) -> None:
        if self._wake is not None:
            self._wake.set()

    async def _on_schedule_updated(self, event: dict[str, Any]) -> None:
        data = event.get("data") or {}
        if data.get("status") != "running":
            self.wake()

    def start(self) -> None:
        if self._wake is None:
            self._wake = asyncio.Event()
        bus = getattr(self.rt, "bus", None)
        if not self._bus_hooked and bus is not None and hasattr(bus, "on"):
            self._bus_hooked = True
            bus.on("schedule_updated", self._on_schedule_updated)
        if self._loop_task is None or self._loop_task.done():
            self._loop_task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._loop_task:
            self._loop_task.cancel()
        for t in list(self._running.values()):
            t.cancel()

    async def _loop(self) -> None:
        await asyncio.sleep(5)
        while True:
            wait_s = 15.0
            try:
                now = time.time()
                soonest = 0.0
                for task in self.rt.db.list_scheduled_tasks():
                    if not task["enabled"] or not task["next_run_ts"]:
                        continue
                    if task["next_run_ts"] > now:
                        if not soonest or task["next_run_ts"] < soonest:
                            soonest = task["next_run_ts"]
                        continue
                    if task["id"] in self._running:
                        continue
                    self.run_now(task["id"])
                if soonest:
                    wait_s = max(0.5, min(15.0, soonest - now))
            except asyncio.CancelledError:
                break
            except Exception as exc:
                log.warning("Scheduler tick failed: %s", exc)
            if self._wake is not None:
                self._wake.clear()
                try:
                    await asyncio.wait_for(self._wake.wait(), timeout=wait_s)
                except asyncio.TimeoutError:
                    pass
            else:
                await asyncio.sleep(wait_s)

    def run_now(self, task_id: str) -> bool:
        if task_id in self._running:
            return False
        t = asyncio.create_task(self._run(task_id))
        self._running[task_id] = t
        t.add_done_callback(lambda _t, k=task_id: self._running.pop(k, None))
        return True

    def is_running(self, task_id: str) -> bool:
        return task_id in self._running

    async def _ensure_session(self, task: dict[str, Any]) -> str:
        db = self.rt.db
        sid = task.get("session_id") or ""
        if sid and db.get_session(sid):
            return sid
        sess = db.create_session(
            task.get("persona_id") or "age",
            title=f"⏰ {task['name']}"[:60],
            workspace_dir=task.get("workspace_dir") or "",
            auto_workspace=False if task.get("workspace_dir") else None,
        )
        db.update_scheduled_task(task["id"], session_id=sess["id"])
        await self.rt.bus.publish("session_updated", {"persona_id": task.get("persona_id") or "age", "session": sess})
        return sess["id"]

    async def _run(self, task_id: str) -> None:
        db = self.rt.db
        task = db.get_scheduled_task(task_id)
        if not task:
            return
        started = time.time()
        # Next slot is computed from now, so a missed run (computer asleep) runs once, not many times
        min_sec = min_seconds_for_task(task)
        try:
            nxt = next_run(task["schedule"], started, min_seconds=min_sec)
        except ScheduleError:
            nxt = 0.0
        db.update_scheduled_task(task_id, last_run_ts=started, next_run_ts=nxt, last_status="running",
                                 enabled=bool(task["enabled"]) and nxt > 0)
        await self.rt.bus.publish("schedule_updated", {"id": task_id, "status": "running"})
        status, result = "ok", ""
        try:
            if task.get("persona_id") == MESSAGE_RUNNER:
                status, result = await self._send_timed_message(task)
                return
            contact_delivery = is_contact_task(task)
            sid = await self._ensure_session(task)
            # Contacts wall: dynamic contact tasks always run on the local Assistant ("ass")
            persona = self.rt.personas.get("ass" if contact_delivery else (task.get("persona_id") or "age"))
            if contact_delivery:
                names = []
                for cid in message_targets(task):
                    c = db.get_contact(cid)
                    if c:
                        names.append(c["name"])
                who = ", ".join(names) or "contact"
                header = (
                    f"[SCHEDULED AI MESSAGE to {who} — runs {describe(task['schedule'])}. "
                    "Use your tools (such as web_search) to gather real, fresh information for the instruction below. "
                    "Do NOT call send_message_to_contact or schedule_contact_message — the scheduler sends your final "
                    "reply directly to the recipient. Output ONLY the clean, natural message text to send (no meta "
                    "commentary, no placeholder text). Check earlier messages in this chat and do NOT repeat what you "
                    "already sent.]"
                )
            else:
                header = (
                    f"[SCHEDULED TASK \"{task['name']}\" — runs {describe(task['schedule'])}. It started by itself; the "
                    "user is probably not watching. Do the task completely, then reply with a short report of the "
                    "result. Do not ask questions; if something needs a decision, say so in the report.]"
                )
            run_id = await self.rt.start_chat_run(
                persona=persona,
                text=f"{header}\n\n{task['prompt']}",
                session_id=sid,
                permission_mode="auto",
                sender_name="⏰ Scheduler",
                user_meta={"scheduled_task": task_id},
            )
            if not run_id:
                status, result = "skipped", "Could not start (local GPU is off and the chat uses a local model)."
            else:
                deadline = time.time() + float(self.rt_setting("scheduler.max_run_minutes", 30)) * 60
                while time.time() < deadline and run_id in self.rt._live_runs:
                    await asyncio.sleep(2)
                if run_id in self.rt._live_runs:
                    status, result = "timeout", "The run took too long and is still going; see its chat."
                else:
                    scope = db.persona_scope(persona.id, sid)
                    last = [m for m in db.get_recent_messages(scope, limit=4) if m["sender_role"] != "user"]
                    result = (last[-1]["content"] if last else "") or "(no reply)"
                    meta = (last[-1].get("meta") or {}) if last else {}
                    if isinstance(meta, dict) and (meta.get("error") or meta.get("cancelled")):
                        status = "error"
                    elif contact_delivery and status == "ok" and result.strip() and result != "(no reply)":
                        send_status, send_report = await self._send_timed_message(
                            {**task, "prompt": result.strip()},
                            sender_role="agent",
                        )
                        if send_status != "ok":
                            status = "error"
                            result = f"{result.strip()}\n\n[{send_report}]"
        except asyncio.CancelledError:
            status, result = "cancelled", "Stopped."
            raise
        except Exception as exc:
            log.warning("Scheduled task %s failed: %s", task_id, exc)
            status, result = "error", f"{type(exc).__name__}: {exc}"
        finally:
            db.update_scheduled_task(task_id, last_status=status, last_result=result[:2000])
            await self.rt.bus.publish("schedule_updated", {"id": task_id, "status": status})
        if not is_contact_task(task) and task.get("persona_id") != MESSAGE_RUNNER:
            await self._deliver(task, status, result)

    async def _send_timed_message(self, task: dict[str, Any], *, sender_role: str = "owner") -> tuple[str, str]:
        """Send the task's text, exactly as written, to each contact in `deliver` ("contacts:<id>,<id>")."""
        from core.models import OutboundMessage

        ids = message_targets(task)
        sent, problems = 0, []
        for cid in ids:
            contact = self.rt.db.get_contact(cid)
            if not contact or not contact.get("identities"):
                problems.append(f"{cid}: contact no longer exists")
                continue
            ident = contact["identities"][0]
            why = self.rt.channels.send_problem(ident["channel"])
            if why:
                problems.append(f"{contact['name']}: {why}")
                continue
            ok = await self.rt.channels.send_outbound(
                OutboundMessage(channel=ident["channel"], target_external_id=ident["external_id"], text=task["prompt"]),
                contact_id=cid,
                sender_role=sender_role,
            )
            if ok:
                sent += 1
            else:
                problems.append(f"{contact['name']}: not sent")
        result = f"Sent to {sent} of {len(ids)}." + ("\n" + "\n".join(problems) if problems else "")
        return ("ok" if sent == len(ids) and ids else "error"), result

    def rt_setting(self, key: str, default: Any) -> Any:
        from config.settings import settings

        return settings.get(key, default)

    async def _deliver(self, task: dict[str, Any], status: str, result: str) -> None:
        ch = (task.get("deliver") or "").strip().lower()
        if ch not in CHANNELS:
            return
        target = self.rt.db.get_kv(f"owner_target:{ch}", "")
        if not target:
            log.info("Scheduled task %s: no %s chat with you known yet (send Blob a message there once)", task["id"], ch)
            self.rt.db.update_scheduled_task(
                task["id"], last_result=(result + f"\n\n(Not sent to {ch}: message Blob Assistant there once so it knows your chat.)")[:2000]
            )
            return
        from core.models import OutboundMessage

        icon = "⏰" if status == "ok" else "⚠️"
        text = f"{icon} {task['name']}\n\n{result}"[:3900]
        try:
            await self.rt.channels.send_outbound(OutboundMessage(channel=ch, target_external_id=str(target), text=text))
        except Exception as exc:
            log.warning("Scheduled task %s: sending to %s failed: %s", task["id"], ch, exc)
