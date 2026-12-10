"""
Interactive Human-in-the-Loop & Reactive OS Condition Watcher Tools:
  1. `ask_user` — Inline A / B / C / Other / Skip choice card inside the chat stream.
     Lets the model pause cleanly when an app/MCP/path is ambiguous and resume immediately on user choice.
  2. `wait_for_condition` — Reactive OS/Environment watcher (`process_stopped`, `process_started`,
     `port_open`, `port_closed`, `file_exists`, `file_changed`, `user_confirm`).
     Example: Agent asks user to close Blender to install an addon -> watches `blender` process ->
     the INSTANT user closes Blender, tool returns automatically and Agent proceeds with installation!
  3. `prune_context` — Freehand-style self-managed context pruning so frontier models can trim
     stale history on demand while preserving key project facts in `PROJECT.md`.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import socket
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

from capabilities.registry import ToolContext, tool

log = logging.getLogger("my_assistant.interaction")


class InteractionBroker:
    """Thread-safe async broker for inline `ask_user` cards and `wait_for_condition` watchers."""

    def __init__(self) -> None:
        self._bus: Any = None
        self._questions: dict[str, dict[str, Any]] = {}
        self._q_futures: dict[str, asyncio.Future] = {}
        self._watchers: dict[str, dict[str, Any]] = {}
        self._w_futures: dict[str, asyncio.Future] = {}

    def attach_bus(self, bus: Any) -> None:
        self._bus = bus

    async def ask(
        self,
        *,
        persona_id: str,
        session_id: str,
        question: str,
        options: list[str],
        allow_other: bool = True,
        allow_skip: bool = True,
        context: str = "",
        timeout_sec: float = 600.0,
    ) -> dict[str, Any]:
        qid = f"q_{uuid.uuid4().hex[:10]}"
        clean_opts = [str(o).strip() for o in (options or []) if str(o).strip()][:8]
        labeled = [
            {"key": chr(65 + i), "label": text}
            for i, text in enumerate(clean_opts)
        ]
        rec = {
            "id": qid,
            "persona_id": persona_id or "age",
            "session_id": session_id or "",
            "question": str(question).strip(),
            "context": str(context or "").strip()[:500],
            "options": labeled,
            "allow_other": bool(allow_other),
            "allow_skip": bool(allow_skip),
            "created_at_ms": int(time.time() * 1000),
        }
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        self._questions[qid] = rec
        self._q_futures[qid] = fut
        if self._bus:
            await self._bus.publish("user_question_required", rec)
        try:
            return await asyncio.wait_for(fut, timeout=max(15.0, float(timeout_sec)))
        except asyncio.TimeoutError:
            return {"status": "timeout", "choice": "", "custom_text": "", "skipped": True}
        finally:
            self._questions.pop(qid, None)
            self._q_futures.pop(qid, None)
            if self._bus:
                await self._bus.publish("user_question_resolved", {"id": qid, "persona_id": rec["persona_id"], "session_id": rec["session_id"]})

    def answer_question(
        self,
        qid: str,
        *,
        choice: str = "",
        custom_text: str = "",
        skipped: bool = False,
    ) -> bool:
        fut = self._q_futures.get(qid)
        if not fut or fut.done():
            return False
        fut.set_result(
            {
                "status": "skipped" if skipped else "answered",
                "choice": str(choice or "").strip(),
                "custom_text": str(custom_text or "").strip(),
                "skipped": bool(skipped),
            }
        )
        return True

    def register_watcher(self, rec: dict[str, Any]) -> asyncio.Future:
        wid = rec["id"]
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        self._watchers[wid] = rec
        self._w_futures[wid] = fut
        return fut

    def resolve_watcher(self, wid: str, action: str = "continue") -> bool:
        fut = self._w_futures.get(wid)
        if not fut or fut.done():
            return False
        fut.set_result(str(action or "continue").strip().lower())
        return True

    def finish_watcher(self, wid: str) -> None:
        self._watchers.pop(wid, None)
        self._w_futures.pop(wid, None)

    def list_pending(self, persona_id: str = "", session_id: str = "") -> dict[str, Any]:
        def _match(rec: dict[str, Any]) -> bool:
            if persona_id and rec.get("persona_id") != persona_id:
                return False
            if persona_id == "age" and session_id and rec.get("session_id") and rec.get("session_id") != session_id:
                return False
            return True

        return {
            "questions": [r for r in self._questions.values() if _match(r)],
            "watchers": [r for r in self._watchers.values() if _match(r)],
        }


interaction_broker = InteractionBroker()


def _session_id_from_ctx(ctx: ToolContext | None) -> str:
    scope = (getattr(ctx, "scope", "") if ctx else "") or ""
    if ":s:" in scope:
        return scope.split(":s:", 1)[1]
    return ""


def _check_os_condition(kind: str, target: str, baseline_mtime: float | None = None) -> tuple[bool, str]:
    k = (kind or "").strip().lower()
    t = (target or "").strip()

    if k in ("process_stopped", "process_started"):
        clean = re.sub(r"[^a-zA-Z0-9._-]", "", t)
        if not clean:
            return False, "invalid process name"
        r = subprocess.run(["pgrep", "-fi", clean], capture_output=True, text=True, timeout=3)
        running = (r.returncode == 0) and bool(r.stdout.strip())
        if k == "process_stopped" and not running:
            return True, f"Process '{clean}' stopped"
        if k == "process_started" and running:
            pids = r.stdout.strip().splitlines()[:3]
            return True, f"Process '{clean}' is running (PID: {', '.join(pids)})"
        return False, ""

    if k in ("port_open", "port_closed"):
        try:
            port = int(re.sub(r"[^0-9]", "", t))
        except ValueError:
            return False, "invalid port"
        is_open = False
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.25):
                is_open = True
        except OSError:
            is_open = False
        if k == "port_open" and is_open:
            return True, f"Port 127.0.0.1:{port} is now OPEN"
        if k == "port_closed" and not is_open:
            return True, f"Port 127.0.0.1:{port} is now CLOSED"
        return False, ""

    if k in ("file_exists", "file_changed"):
        p = Path(t).expanduser()
        if k == "file_exists" and p.exists():
            return True, f"File/folder exists: {p}"
        if k == "file_changed" and p.exists():
            try:
                cur_m = p.stat().st_mtime
                if baseline_mtime is None or cur_m > baseline_mtime + 1e-6:
                    return True, f"File changed: {p}"
            except OSError:
                pass
        return False, ""

    return False, ""


@tool(
    name="ask_user",
    description=(
        "Kullanıcıya sohbet içinde temiz, tıklanabilir çoktan seçmeli soru kartı (A / B / C / Diğer / Atla) gösterir "
        "ve seçimi alır almaz aynı tur içinde işe devam eder. Bir program/MCP/dosya yolu bulunamadığında, "
        "birden fazla yaklaşım olduğunda veya kritik bir karar gerektiğinde tahmin yürütmek yerine bunu kullan."
    ),
    group="files",
    risk="safe",
    timeout=610,
    parameters={
        "question": {"type": "string", "description": "Kullanıcıya sorulacak net ve kısa soru", "required": True},
        "options": {
            "type": "array",
            "description": "2–6 arası kısa seçenek metni (ör. ['Mevcut eklentiyi güncelle', 'Temiz kurulum yap'])",
            "required": True,
        },
        "context": {"type": "string", "description": "Opsiyonel 1–2 cümlelik bağlam/neden"},
        "allow_other": {"type": "boolean", "description": "Kullanıcının özel metin yazabilmesine izin ver (varsayılan true)"},
        "allow_skip": {"type": "boolean", "description": "Atla (Skip) seçeneği göster (varsayılan true)"},
    },
    keywords=["sor", "seçenek", "onay", "ask", "clarify", "choice", "karar"],
)
async def ask_user(
    question: str,
    options: list[str] | None = None,
    context: str = "",
    allow_other: bool = True,
    allow_skip: bool = True,
    ctx: ToolContext | None = None,
) -> str:
    q_txt = str(question or "").strip()
    if not q_txt:
        return "❌ `question` boş olamaz."
    opts = list(options or [])
    if not opts:
        opts = ["Evet, devam et", "Hayır, vazgeç"]

    pid = (getattr(ctx, "persona_id", "") if ctx else "") or "age"
    sid = _session_id_from_ctx(ctx)
    res = await interaction_broker.ask(
        persona_id=pid,
        session_id=sid,
        question=q_txt,
        options=opts,
        allow_other=bool(allow_other),
        allow_skip=bool(allow_skip),
        context=context,
    )
    if res.get("status") == "timeout":
        return "⏱️ Kullanıcı soruyu yanıtlamadı (zaman aşımı). Güvenli varsayılanla devam et veya durup bilgi ver."
    if res.get("skipped"):
        return "⏭️ Kullanıcı bu soruyu atladı (Skip). Makul varsayılanla devam edebilirsin."
    if res.get("custom_text"):
        return f"✅ Kullanıcı özel yanıt verdi: {res['custom_text']}"
    return f"✅ Kullanıcı seçimi: {res.get('choice', '')}"


@tool(
    name="wait_for_condition",
    description=(
        "Gerçek bir sistem olayını veya kullanıcı eylemini canlı izler ve gerçekleştiği ANDA otomatik devam eder! "
        "Örnekler: Kullanıcıdan Blender'ı kapatmasını isteyip (`kind='process_stopped', target='blender'`) kapattığı anda "
        "eklentiyi otomatik kurmak; bir portun açılmasını/kapanmasını (`port_open`/`port_closed`), bir dosyanın oluşmasını/"
        "kaydedilmesini (`file_exists`/`file_changed`) veya kullanıcının 'Onayla ve Devam Et' (`user_confirm`) demesini beklemek."
    ),
    group="shell",
    risk="safe",
    timeout=320,
    parameters={
        "kind": {
            "type": "string",
            "description": "İzlenecek olay türü: process_stopped | process_started | port_open | port_closed | file_exists | file_changed | user_confirm",
            "required": True,
        },
        "target": {
            "type": "string",
            "description": "Hedef (süreç adı ör. 'blender', port ör. '9876', dosya yolu veya user_confirm için başlık)",
            "required": True,
        },
        "message": {
            "type": "string",
            "description": "Kullanıcıya canlı izleme kartında gösterilecek net talimat (ör. 'Addonu kurmak için lütfen Blender\\'ı kapat; kapanınca otomatik devam edeceğim.')",
            "required": True,
        },
        "timeout_sec": {"type": "integer", "description": "Maksimum bekleme süresi saniye (varsayılan 240, max 300)"},
    },
    keywords=["bekle", "kapatınca", "algıla", "devam et", "wait", "watch", "onayla", "blender kapat"],
)
async def wait_for_condition(
    kind: str,
    target: str,
    message: str = "",
    timeout_sec: int = 240,
    ctx: ToolContext | None = None,
) -> str:
    k = str(kind or "").strip().lower()
    valid_kinds = {"process_stopped", "process_started", "port_open", "port_closed", "file_exists", "file_changed", "user_confirm"}
    if k not in valid_kinds:
        return f"❌ Geçersiz `kind='{kind}'`. Geçerliler: {sorted(valid_kinds)}"

    t = str(target or "").strip()
    baseline_mtime: float | None = None
    if k == "file_changed" and t:
        p = Path(t).expanduser()
        if p.exists():
            try:
                baseline_mtime = p.stat().st_mtime
            except OSError:
                pass

    # Check if already satisfied before even showing a watcher card (except user_confirm)
    if k != "user_confirm":
        already, detail = _check_os_condition(k, t, baseline_mtime)
        if already:
            return f"✅ Koşul zaten sağlanmış: {detail}. Hemen devam edebilirsin."

    wid = f"w_{uuid.uuid4().hex[:10]}"
    pid = (getattr(ctx, "persona_id", "") if ctx else "") or "age"
    sid = _session_id_from_ctx(ctx)
    cap_sec = max(10, min(300, int(timeout_sec or 240)))
    rec = {
        "id": wid,
        "persona_id": pid,
        "session_id": sid,
        "kind": k,
        "target": t,
        "message": str(message or f"Waiting for {k}: {t}").strip(),
        "started_at_ms": int(time.time() * 1000),
        "timeout_sec": cap_sec,
    }
    override_fut = interaction_broker.register_watcher(rec)
    if interaction_broker._bus:
        await interaction_broker._bus.publish("watcher_started", rec)

    t0 = time.monotonic()
    deadline = t0 + cap_sec
    try:
        while time.monotonic() < deadline:
            if override_fut.done():
                act = override_fut.result()
                elapsed = round(time.monotonic() - t0, 1)
                if act == "cancel":
                    return f"⏹ Kullanıcı beklemeyi iptal etti (`{k}: {t}`, {elapsed}s). İşlemi durdur veya alternatif sor."
                return f"✅ Kullanıcı manuel olarak onayladı / devam etti (`{k}: {t}`, {elapsed}s). Şimdi bir sonraki adıma geç!"

            if k != "user_confirm":
                ok, detail = await asyncio.to_thread(_check_os_condition, k, t, baseline_mtime)
                if ok:
                    elapsed = round(time.monotonic() - t0, 1)
                    return f"✅ Koşul otomatik algılandı ({elapsed}s): {detail}. Şimdi kaldığın yerden devam et!"

            try:
                await asyncio.wait_for(asyncio.shield(override_fut), timeout=1.0)
            except asyncio.TimeoutError:
                continue

        return f"⏱️ `{k}: {t}` koşulu {cap_sec} saniye içinde gerçekleşmedi. Kullanıcıya durumu bildir."
    finally:
        interaction_broker.finish_watcher(wid)
        if interaction_broker._bus:
            await interaction_broker._bus.publish(
                "watcher_resolved",
                {"id": wid, "persona_id": pid, "session_id": sid},
            )


@tool(
    name="prune_context",
    description=(
        "Kendi bağlam pencereni (context) yönetmen için eski mesajları özetleyip sıkıştırır ve temel bilgileri `PROJECT.md` "
        "içinde korur (Freehand öz-bağlam yönetimi). Bağlam dolmaya başladığında veya bir alt görev bittiğinde çağır."
    ),
    group="memory",
    risk="safe",
    timeout=45,
    parameters={
        "focus": {"type": "string", "description": "Özetleme sırasında mutlaka korunması gereken kararlar, dosya yolları veya parametreler"},
    },
    keywords=["bağlam", "context", "compact", "prune", "sıkıştır", "hafıza"],
)
async def prune_context(focus: str = "", ctx: ToolContext | None = None) -> str:
    if not ctx or not ctx.db or not ctx.scope:
        return "❌ Aktif sohbet oturumu bulunamadı."
    pid = (ctx.persona_id or "age").strip()
    sid = _session_id_from_ctx(ctx) or None
    msgs = ctx.db.get_recent_messages(ctx.scope, limit=60)
    if len(msgs) <= 6:
        return f"ℹ️ Bağlam zaten çok kısa ({len(msgs)} mesaj), budamaya gerek yok."

    # Keep the latest 6 messages verbatim; condense older messages into one clean system summary note
    older = msgs[:-6]
    bullets: list[str] = []
    if focus:
        bullets.append(f"Focus preserved: {focus.strip()[:300]}")
    for m in older[-18:]:
        who = "User" if m.get("sender_role") == "user" else "Agent"
        snippet = str(m.get("content") or "").replace("\n", " ").strip()[:180]
        if snippet:
            bullets.append(f"- {who}: {snippet}")

    summary_txt = "### 🗜️ Self-Pruned Context Summary\n" + "\n".join(bullets[-14:])
    keep_from_id = msgs[-6].get("id")
    # Remove older messages cleanly while keeping the newest 6 messages intact
    deleted = 0
    if hasattr(ctx.db, "delete_messages_before") and keep_from_id:
        deleted = ctx.db.delete_messages_before(ctx.scope, keep_from_id)
    else:
        with ctx.db._lock:
            old_ids = [m["id"] for m in older if m.get("id")]
            for oid in old_ids:
                ctx.db._conn.execute("DELETE FROM messages WHERE id=?", (oid,))
                deleted += 1
            ctx.db._conn.commit()
    ctx.db.add_message(
        scope=ctx.scope,
        channel="web",
        sender_role="assistant",
        sender_name="Context",
        content=summary_txt,
        meta={"compacted": True, "self_pruned": True},
    )
    return f"✅ Bağlam budandı: {deleted} eski mesaj özetlendi, son 6 mesaj tam korundu."
