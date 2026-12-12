"""
Blob Assistant — Unified Multi-Channel Gateway & Live Inbox Manager.

Bridges Signal, WhatsApp, and Telegram into the Core Orchestrator and pushes
every incoming/outgoing message, draft, and contact update LIVE to the WebApp over WebSocket!
"""

from __future__ import annotations

import asyncio
import logging
import random
from pathlib import Path
from typing import Any

from channels.base import ChannelAdapter
from config.settings import settings
from core.bus import EventBus
from core.models import InboundMessage, OutboundMessage
from core.orchestrator import Orchestrator
from core.personas import DEFAULT_PERSONA_ID, PersonaManager
from core.router import parse_command
from memory.db import MemoryDB
from voice.stt import STTEngine
from voice.tts import TTSEngine

log = logging.getLogger("my_assistant.channels")


class ChannelManager:
    def __init__(
        self,
        *,
        db: MemoryDB,
        orchestrator: Orchestrator,
        personas: PersonaManager,
        bus: EventBus,
        stt: STTEngine,
        tts: TTSEngine,
    ) -> None:
        self.db = db
        self.orchestrator = orchestrator
        self.personas = personas
        self.bus = bus
        self.stt = stt
        self.tts = tts
        self._adapters: dict[str, ChannelAdapter] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self.scheduler: Any = None

    def register(self, adapter: ChannelAdapter) -> None:
        self._adapters[adapter.name] = adapter
        if hasattr(adapter, "set_inbound_handler"):
            adapter.set_inbound_handler(self.handle_inbound)
        if hasattr(adapter, "set_event_handler"):
            adapter.set_event_handler(self.handle_channel_event)

    async def handle_channel_event(self, ev: dict[str, Any]) -> None:
        channel = str(ev.get("channel") or "")
        ext = str(ev.get("external_id") or "")
        kind = str(ev.get("kind") or "")
        if not channel or not ext or not kind:
            return
        cid = self.db.find_contact_id_by_identity(channel, ext)
        if not cid:
            return
        if kind == "receipt":
            status = str(ev.get("status") or "")
            timestamps = ev.get("timestamps") or []
            ids = self.db.update_contact_message_receipts(cid, timestamps, status)
            if ids:
                await self.bus.publish("contact_receipt", {"contact_id": cid, "message_ids": ids, "status": status})
        elif kind == "typing":
            await self.bus.publish("contact_typing", {"contact_id": cid, "typing": bool(ev.get("typing"))})
        elif kind == "reaction":
            from core import scheduler as sch

            emoji = str(ev.get("emoji") or "")
            if not sch.is_stop_reaction(emoji):
                return
            target_ts = int(ev.get("target_ts") or 0)
            tid = self.db.find_scheduled_task_for_signal_ts(cid, target_ts) if target_ts else None
            # For non-🛑 emojis (like ❌), only stop when reacting specifically to a scheduled message
            clean_emoji = emoji.replace("\ufe0f", "").strip()
            if tid or clean_emoji == "🛑":
                await self.stop_scheduled_for_contact(cid, task_id=tid, via=f"reaction {emoji}")

    async def stop_scheduled_for_contact(
        self,
        contact_id: str,
        *,
        task_id: str | None = None,
        via: str = "",
        lang: str = "",
    ) -> list[dict[str, Any]]:
        """Pause (or remove this recipient from) active stoppable scheduled messages targeting `contact_id`."""
        from core import scheduler as sch

        contact = self.db.get_contact(contact_id)
        if not contact:
            return []
        active: list[dict[str, Any]] = []
        for t in self.db.list_scheduled_tasks():
            if not t.get("enabled") or not t.get("allow_stop", True):
                continue
            tids = sch.message_targets(t)
            if contact_id not in tids:
                continue
            if task_id and t["id"] != task_id:
                continue
            active.append(t)
        if not active:
            return []
        stopped: list[dict[str, Any]] = []
        who = contact.get("name") or contact_id
        note = f"Stopped by {who}" + (f" ({via})" if via else "")
        for t in active:
            tids = sch.message_targets(t)
            remaining = [x for x in tids if x != contact_id]
            if remaining:
                self.db.update_scheduled_task(t["id"], deliver="contacts:" + ",".join(remaining))
            else:
                self.db.update_scheduled_task(
                    t["id"],
                    enabled=False,
                    last_status="stopped_by_recipient",
                    last_result=note[:2000],
                )
                if self.scheduler and hasattr(self.scheduler, "cancel_task"):
                    self.scheduler.cancel_task(t["id"])
            await self.bus.publish("schedule_updated", {"id": t["id"], "status": "stopped_by_recipient"})
            stopped.append(t)
        ident = (contact.get("identities") or [None])[0]
        if ident and not self.send_problem(ident["channel"]):
            ui_lang = str(self.db.get_kv("ui_language", "") or settings.get("app.language", "en") or "en")
            confirm_lang = (lang or sch.resolve_recipient_lang(self.db, contact, ui_lang=ui_lang))
            await self.send_outbound(
                OutboundMessage(
                    channel=ident["channel"],
                    target_external_id=ident["external_id"],
                    text=sch.stop_confirmation_text(confirm_lang, [t["name"] for t in stopped]),
                ),
                contact_id=contact_id,
                sender_role="agent",
            )
        log.info("Recipient %s stopped %d scheduled task(s) via %s", who, len(stopped), via or "command")
        return stopped

    def get_adapter(self, name: str) -> ChannelAdapter | None:
        return self._adapters.get(name)

    async def start_all(self) -> dict[str, bool]:
        results: dict[str, bool] = {}
        for name, adapter in self._adapters.items():
            try:
                ok = await adapter.start(self.handle_inbound)
                results[name] = ok
                log.info("Channel '%s' started=%s", name, ok)
            except Exception as exc:
                log.warning("Channel '%s' start failed: %s", name, exc)
                results[name] = False
        # New Signal contacts (added on the phone since last time) show up by themselves
        if results.get("signal") and settings.get("channels.signal.sync_contacts", True):
            asyncio.create_task(self._quiet_signal_import())
        return results

    async def _quiet_signal_import(self) -> None:
        # Contacts or names added on the phone since last time; a second pass catches profile names fetched meanwhile
        for delay in (5, 90):
            await asyncio.sleep(delay)
            try:
                await self.import_signal_contacts()
            except Exception as exc:
                log.info("Signal contact sync skipped: %s", exc)

    async def stop_all(self) -> None:
        for adapter in self._adapters.values():
            try:
                await adapter.stop()
            except Exception:
                pass

    def statuses(self) -> dict[str, dict[str, Any]]:
        return {name: a.status() for name, a in self._adapters.items()}

    def _lock_for(self, key: str) -> asyncio.Lock:
        if key not in self._locks:
            self._locks[key] = asyncio.Lock()
        return self._locks[key]

    def get_channel_persona(self, channel: str) -> str:
        return str(self.db.get_kv(f"active_persona:{channel}", DEFAULT_PERSONA_ID) or DEFAULT_PERSONA_ID)

    def set_channel_persona(self, channel: str, persona_id: str) -> str:
        pid = self.personas.resolve_id(persona_id) or DEFAULT_PERSONA_ID
        self.db.set_kv(f"active_persona:{channel}", pid)
        return pid

    # ── Outbound Delivery ──────────────────────────────────────────

    async def send_outbound(
        self,
        msg: OutboundMessage,
        *,
        contact_id: str | None = None,
        sender_role: str = "agent",
    ) -> bool:
        adapter = self._adapters.get(msg.channel)
        if not adapter:
            log.warning("Cannot send: channel '%s' not registered", msg.channel)
            return False

        # Human-like delay for WhatsApp to protect account
        if msg.channel == "whatsapp" and contact_id:
            lo = float(settings.get("channels.whatsapp.min_reply_delay_sec", 1.8))
            hi = float(settings.get("channels.whatsapp.max_reply_delay_sec", 4.5))
            await asyncio.sleep(random.uniform(lo, hi))

        ok = await adapter.send(msg)
        if ok and contact_id:
            m_meta: dict[str, Any] = {"status": "sent"}
            if msg.meta.get("signal_ts"):
                m_meta["signal_ts"] = int(msg.meta["signal_ts"])
            if msg.meta.get("scheduled_task_id"):
                m_meta["scheduled_task_id"] = str(msg.meta["scheduled_task_id"])
            saved = self.db.add_message(
                scope=self.db.contact_scope(contact_id),
                channel=msg.channel,
                sender_role=sender_role,
                sender_name=settings.get("app.owner_name", "User") if sender_role == "owner" else "Asistan",
                content=msg.text or "(medya)",
                attachment_path=str(msg.attachment_path) if msg.attachment_path else None,
                attachment_kind=msg.attachment_kind if msg.attachment_path else None,
                meta=m_meta,
            )
            await self.bus.publish("inbox_message", {"contact_id": contact_id, "message": saved})
        return ok

    def send_problem(self, channel: str) -> str:
        """Why a message on `channel` cannot go out right now ("" when it can)."""
        adapter = self._adapters.get(channel)
        if not adapter:
            return f"{channel} is not available in this app"
        st = adapter.status()
        if st.get("dry_run"):
            return ""
        if not st.get("connected"):
            if channel == "signal" and not st.get("enabled"):
                return "Signal is not connected yet. Connect it under Contacts → Connect Signal."
            return f"{channel.capitalize()} is not connected right now."
        return ""

    def follow_up_signal_import(self, delays: tuple[float, ...] = (15, 45, 120, 300)) -> None:
        """After a new link the phone sends its contacts over the next minutes: ask for them, then import a few times."""
        old = getattr(self, "_signal_followup", None)
        if old and not old.done():
            old.cancel()

        async def run() -> None:
            ad = self._adapters.get("signal")
            if ad and hasattr(ad, "request_sync"):
                await ad.request_sync()  # type: ignore[attr-defined]
            last = -1
            for d in delays:
                await asyncio.sleep(d)
                try:
                    res = await self.import_signal_contacts()
                except Exception as exc:
                    log.info("Signal contact follow-up import failed: %s", exc)
                    continue
                if res.get("added"):
                    log.info("Signal contacts imported later: %s", res)
                    await self.bus.publish("signal_contacts_imported", res)
                total = res.get("added", 0) + res.get("updated", 0)
                if total and total == last:
                    break  # the list stopped growing
                last = total

        self._signal_followup = asyncio.create_task(run())

    async def import_signal_contacts(self) -> dict[str, int]:
        """Add every named Signal contact as a contact here (reply mode Off, so nobody gets automatic replies)."""
        from channels.signal_setup import contact_name

        adapter = self._adapters.get("signal")
        if not adapter or not adapter.status().get("connected"):
            raise RuntimeError("Signal is not connected")
        own = str(getattr(adapter, "phone", "") or "")
        added = updated = skipped = 0
        for c in await adapter.list_contacts():  # type: ignore[attr-defined]
            ext = str(c.get("number") or c.get("uuid") or "").strip()
            if not ext or ext == own or c.get("isBlocked") or c.get("isHidden") or c.get("unregistered"):
                skipped += 1
                continue
            name = contact_name(c)
            if not name or self.db.is_identity_ignored("signal", ext):  # removed by the owner: stays removed
                skipped += 1
                continue
            existed = self.db.has_contact_identity("signal", ext)
            self.db.upsert_contact(channel="signal", external_id=ext, name=name, default_reply_mode="off", merge_by_name=False)
            if existed:
                updated += 1
            else:
                added += 1
        if added or updated:
            await self.bus.publish("contact_updated", {"imported": added})
        log.info("Signal contacts imported: %d new, %d updated, %d skipped", added, updated, skipped)
        return {"added": added, "updated": updated, "skipped": skipped}

    # ── Draft Approval Execution ───────────────────────────────────

    async def approve_draft(self, draft_id: str, edited_text: str | None = None) -> dict[str, Any] | None:
        draft = self.db.get_draft(draft_id)
        if not draft or draft["status"] != "pending":
            return None
        final_text = edited_text.strip() if edited_text and edited_text.strip() else draft["draft_text"]
        status = "edited" if (edited_text and edited_text.strip() != draft["draft_text"]) else "approved"

        ok = await self.send_outbound(
            OutboundMessage(
                channel=draft["channel"],
                target_external_id=draft["external_id"],
                text=final_text,
            ),
            contact_id=draft["contact_id"],
            sender_role="agent",
        )
        if not ok:
            return None
        resolved = self.db.resolve_draft(draft_id, status=status, edited_text=final_text)
        await self.bus.publish("draft_resolved", resolved or {"id": draft_id, "status": status})
        return resolved

    async def reject_draft(self, draft_id: str) -> dict[str, Any] | None:
        resolved = self.db.resolve_draft(draft_id, status="rejected")
        if resolved:
            await self.bus.publish("draft_resolved", resolved)
        return resolved

    # ── Unified Inbound Pipeline ───────────────────────────────────

    async def handle_inbound(self, msg: InboundMessage) -> None:
        lock_key = f"{msg.channel}:{msg.external_id}:{msg.target_external_id}"
        async with self._lock_for(lock_key):
            # 1. Transcribe incoming voice message via GPU STT
            detected_lang = ""
            if msg.audio_path and msg.audio_path.exists():
                text, lang = await self.stt.transcribe(msg.audio_path)
                if text:
                    msg.text = f"{msg.text}\n{text}".strip() if msg.text else text
                    msg.wants_voice = True
                    detected_lang = lang

            # 2. Case A: Owner sent a message directly to an external contact from their phone
            if msg.is_from_owner and not msg.is_self_chat and msg.target_external_id:
                await self._handle_owner_to_contact(msg, detected_lang)
                return

            # 3. Case B: Owner talking to their own assistant (Signal NTS / Telegram Admin / WA self)
            if msg.is_self_chat or msg.is_from_owner:
                await self._handle_owner_self(msg, detected_lang)
                return

            # 4. Case C: External contact messaged the owner on Signal / WhatsApp / Telegram
            await self._handle_external_contact(msg, detected_lang)

    async def _handle_owner_to_contact(self, msg: InboundMessage, lang: str) -> None:
        """Passively observes the owner's own real messages to contacts so memory & style stay live!"""
        if not msg.text and not msg.image_path:
            return
        contact = self.db.upsert_contact(
            channel=msg.channel,
            external_id=msg.target_external_id,
            name=msg.target_name,
            default_reply_mode="off",
        )
        m_meta: dict[str, Any] = {"status": "sent"}
        if msg.extra.get("signal_ts"):
            m_meta["signal_ts"] = int(msg.extra["signal_ts"])
        saved = self.db.add_message(
            scope=self.db.contact_scope(contact["id"]),
            channel=msg.channel,
            sender_role="owner",
            sender_name=settings.get("app.owner_name", "User"),
            content=msg.text or "(medya)",
            lang=lang,
            attachment_path=str(msg.image_path) if msg.image_path else None,
            attachment_kind="image" if msg.image_path else None,
            meta=m_meta,
        )
        await self.bus.publish("inbox_message", {"contact_id": contact["id"], "message": saved})
        await self.bus.publish("contact_updated", self.db.get_contact(contact["id"]) or contact)

    async def _handle_owner_self(self, msg: InboundMessage, lang: str) -> None:
        # Remember where the owner talks to Blob on this channel (scheduled tasks send their results there)
        if msg.external_id:
            try:
                if self.db.get_kv(f"owner_target:{msg.channel}", "") != msg.external_id:
                    self.db.set_kv(f"owner_target:{msg.channel}", msg.external_id)
            except Exception:
                pass
        body = (msg.text or "").strip()
        if not body and not msg.image_path:
            return

        # Parse quick slash commands (persona switches, /on, /off, /draft, /voice, /status, /reset)
        cmd = parse_command(body, self.personas)
        if cmd:
            if cmd.kind == "switch_persona":
                pid = self.set_channel_persona(msg.channel, cmd.args["persona_id"])
                p = self.personas.get(pid)
                if not cmd.remainder:
                    await self.send_outbound(
                        OutboundMessage(
                            channel=msg.channel,
                            target_external_id=msg.external_id,
                            text=f"{p.emoji} **{p.name}** ({p.command}) aktif. (İzole hafıza • Model: `{p.model}`)",
                        )
                    )
                    return
                body = cmd.remainder
            elif cmd.kind == "contact_mode":
                updated = self.db.set_contact_reply_mode(
                    cmd.args["name"], cmd.args["mode"], duration_minutes=cmd.args.get("duration_minutes")
                )
                if updated:
                    await self.bus.publish("contact_updated", updated)
                    txt = f"✅ {updated['name']} → `{updated['reply_mode'].upper()}`"
                else:
                    txt = f"⚠️ '{cmd.args['name']}' bulunamadı."
                await self.send_outbound(
                    OutboundMessage(channel=msg.channel, target_external_id=msg.external_id, text=txt)
                )
                return
            elif cmd.kind == "contacts":
                contacts = self.db.list_contacts()
                lines = [
                    f"• {c['name']} [{c['reply_mode'].upper()}] ({', '.join({i['channel'] for i in c['identities']})})"
                    for c in contacts[:30]
                ]
                txt = "👥 Kişiler:\n" + ("\n".join(lines) if lines else "Kayıtlı kişi yok.")
                await self.send_outbound(
                    OutboundMessage(channel=msg.channel, target_external_id=msg.external_id, text=txt)
                )
                return
            elif cmd.kind == "reset":
                pid = msg.persona_id or self.get_channel_persona(msg.channel)
                n = self.db.clear_scope_messages(self.db.persona_scope(pid))
                p = self.personas.get(pid)
                await self.send_outbound(
                    OutboundMessage(
                        channel=msg.channel,
                        target_external_id=msg.external_id,
                        text=f"🔄 Yalnızca {p.emoji} **{p.name}** sohbeti temizlendi ({n} mesaj). Diğer kişiliklere dokunulmadı.",
                    )
                )
                return
            elif cmd.kind == "status":
                pid = self.get_channel_persona(msg.channel)
                p = self.personas.get(pid)
                gpu = self.orchestrator.vram.get_gpu_stats()
                txt = (
                    f"{p.emoji} Aktif Kişilik: **{p.name}** (`{p.command}`)\n"
                    f"🧠 Model: `{p.model}` ({p.backend})\n"
                    f"🎮 VRAM: {gpu['used_mb']}/{gpu['total_mb']} MB ({gpu['used_pct']}%)\n"
                    "📌 Geçiş: " + " • ".join(f"`{pp.command}`" for pp in self.personas.list_personas())
                )
                await self.send_outbound(
                    OutboundMessage(channel=msg.channel, target_external_id=msg.external_id, text=txt)
                )
                return
            elif cmd.kind == "voice":
                msg.wants_voice = True
                body = cmd.remainder
                if not body:
                    return

        pid = msg.persona_id or self.get_channel_persona(msg.channel)
        p = self.personas.get(pid)
        result = await self.orchestrator.chat_persona(
            persona_id=pid,
            user_text=body or "Bu görseli incele.",
            channel=msg.channel,
            image_path=msg.image_path,
        )

        # Deliver image/attachment or voice or text
        if result.attachment and result.attachment.exists():
            await self.send_outbound(
                OutboundMessage(
                    channel=msg.channel,
                    target_external_id=msg.external_id,
                    text=f"{p.emoji} {result.text}".strip(),
                    attachment_path=result.attachment,
                    attachment_kind=result.kind,
                )
            )
            return

        if msg.wants_voice:
            fmt = "ogg" if msg.channel == "telegram" else "m4a"
            audio_path, _ = await self.tts.synthesize(
                result.text,
                lang=lang or None,
                engine=p.tts_engine,
                voice=p.tts_voice,
                output_format=fmt,
            )
            if audio_path:
                await self.send_outbound(
                    OutboundMessage(
                        channel=msg.channel,
                        target_external_id=msg.external_id,
                        text="",
                        attachment_path=audio_path,
                        attachment_kind="audio",
                        voice_note=True,
                    )
                )
                return

        prefix = f"{p.emoji} " if pid != DEFAULT_PERSONA_ID else ""
        await self.send_outbound(
            OutboundMessage(
                channel=msg.channel,
                target_external_id=msg.external_id,
                text=f"{prefix}{result.text}".strip(),
            )
        )

    async def _handle_external_contact(self, msg: InboundMessage, lang: str) -> None:
        default_mode = (
            settings.get("channels.whatsapp.default_contact_mode", "off")
            if msg.channel == "whatsapp"
            else "off"
        )
        contact = self.db.upsert_contact(
            channel=msg.channel,
            external_id=msg.external_id,
            name=msg.sender_name,
            default_reply_mode=default_mode,
            lang=lang,
        )
        from core import scheduler as sch

        detected = lang or sch.detect_message_lang(msg.text or "", fallback="") or str(contact.get("lang") or "")
        if detected and detected != contact.get("lang"):
            self.db.update_contact(contact["id"], lang=detected)

        saved = self.db.add_message(
            scope=self.db.contact_scope(contact["id"]),
            channel=msg.channel,
            sender_role="contact",
            sender_name=contact["name"],
            content=msg.text or "(medya)",
            lang=detected,
            attachment_path=str(msg.image_path) if msg.image_path else None,
            attachment_kind="image" if msg.image_path else None,
        )
        await self.bus.publish("inbox_message", {"contact_id": contact["id"], "message": saved})
        await self.bus.publish("contact_updated", self.db.get_contact(contact["id"]) or contact)

        # Recipient self-stop: works immediately even when contact auto-reply is Off!
        if msg.text:
            from core import scheduler as sch

            if sch.is_recipient_stop_text(msg.text):
                qts = int((msg.extra or {}).get("quote_ts") or 0)
                tid = self.db.find_scheduled_task_for_signal_ts(contact["id"], qts) if qts else None
                ui_lang = str(self.db.get_kv("ui_language", "") or settings.get("app.language", "en") or "en")
                stop_lang = (
                    sch.detect_message_lang(msg.text, fallback="")
                    or sch.resolve_recipient_lang(self.db, contact, ui_lang=ui_lang)
                )
                stopped = await self.stop_scheduled_for_contact(
                    contact["id"],
                    task_id=tid,
                    via=f'reply "{msg.text[:60]}"',
                    lang=stop_lang,
                )
                if stopped:
                    return

        mode = contact["reply_mode"]
        if mode == "off" or not msg.text:
            return

        reply = await self.orchestrator.generate_contact_reply(contact["id"], msg.text, lang=detected)
        if not reply.text:
            return

        if mode == "draft":
            draft = self.db.create_draft(
                contact_id=contact["id"],
                channel=msg.channel,
                external_id=msg.external_id,
                incoming_text=msg.text,
                draft_text=reply.text,
            )
            await self.bus.publish("draft_created", draft)
            # Also push a 1-tap approval card to Telegram admin bot if active!
            tg = self._adapters.get("telegram")
            if tg and hasattr(tg, "notify_admin_draft"):
                await tg.notify_admin_draft(draft)
            return

        # AUTO mode: send directly (voice if contact sent voice)
        if msg.wants_voice:
            fmt = "ogg" if msg.channel == "telegram" else "m4a"
            ass = self.personas.get("ass")
            audio_path, _ = await self.tts.synthesize(
                reply.text, lang=detected, engine=ass.tts_engine, voice=ass.tts_voice, output_format=fmt
            )
            if audio_path:
                await self.send_outbound(
                    OutboundMessage(
                        channel=msg.channel,
                        target_external_id=msg.external_id,
                        text=reply.text,
                        attachment_path=audio_path,
                        attachment_kind="audio",
                        voice_note=True,
                    ),
                    contact_id=contact["id"],
                    sender_role="agent",
                )
                return

        await self.send_outbound(
            OutboundMessage(
                channel=msg.channel,
                target_external_id=msg.external_id,
                text=reply.text,
            ),
            contact_id=contact["id"],
            sender_role="agent",
        )
