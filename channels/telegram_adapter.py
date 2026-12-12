"""
Blob Assistant — Dual-Mode Telegram Adapter (Official Bot API + Optional Telethon Personal Userbot).

1. Bot Mode (`TELEGRAM_BOT_TOKEN` + `TELEGRAM_ADMIN_CHAT_ID`):
   - Zero ban risk, pure httpx long-polling (no extra deps!)
   - Supports persona commands (`/ass`, `/age`, …), voice notes, images
   - Sends 1-tap Inline Keyboard buttons (`✅ Gönder`, `❌ İptal`) whenever a Draft is created
     for ANY contact (even Signal or WhatsApp contacts!)
2. Userbot Mode (`TELEGRAM_API_ID` + `TELEGRAM_API_HASH`, optional `telethon`):
   - Connects to your personal Telegram account to observe & reply to personal Telegram DMs!
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Any

import httpx

from channels.base import ChannelAdapter, InboundHandler
from config.settings import settings
from core.models import InboundMessage, OutboundMessage

log = logging.getLogger("my_assistant.channels.telegram")


class TelegramAdapter(ChannelAdapter):
    name = "telegram"

    def __init__(self, channel_manager=None) -> None:
        self.bot_token = settings.env("TELEGRAM_BOT_TOKEN", "").strip()
        self.admin_chat_id = settings.env("TELEGRAM_ADMIN_CHAT_ID", "").strip()
        self.mode = settings.get("channels.telegram.mode", "bot").lower()
        self.channel_manager = channel_manager

        self._client: httpx.AsyncClient | None = None
        self._poll_task: asyncio.Task | None = None
        self._userbot_client: Any = None
        self._on_inbound: InboundHandler | None = None
        self._offset = 0
        self._connected = False
        self._userbot_connected = False

    def status(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "enabled": bool(settings.get("channels.telegram.enabled", False)),
            "connected": self._connected or self._userbot_connected,
            "bot_connected": self._connected,
            "userbot_connected": self._userbot_connected,
            "bot_configured": bool(self.bot_token),
        }

    def _api(self, method: str) -> str:
        return f"https://api.telegram.org/bot{self.bot_token}/{method}"

    async def start(self, on_inbound: InboundHandler) -> bool:
        self._on_inbound = on_inbound
        if not settings.get("channels.telegram.enabled", False):
            return False

        started_any = False
        if self.mode in ("bot", "both") and self.bot_token:
            self._client = httpx.AsyncClient(timeout=40.0)
            try:
                r = await self._client.get(self._api("getMe"), timeout=10.0)
                if r.status_code == 200 and r.json().get("ok"):
                    self._connected = True
                    started_any = True
                    self._poll_task = asyncio.create_task(self._poll_loop())
                    log.info("Telegram Bot connected: @%s", r.json()["result"].get("username"))
            except Exception as exc:
                log.warning("Telegram Bot connection failed: %s", exc)

        if self.mode in ("userbot", "both"):
            if await self._start_userbot():
                started_any = True

        return started_any

    async def _start_userbot(self) -> bool:
        api_id = settings.env("TELEGRAM_API_ID", "").strip()
        api_hash = settings.env("TELEGRAM_API_HASH", "").strip()
        if not api_id or not api_hash:
            return False
        try:
            from telethon import TelegramClient, events

            session_path = str(settings.data_path("db", "telegram_userbot"))
            client = TelegramClient(session_path, int(api_id), api_hash)
            await client.connect()
            if not await client.is_user_authorized():
                log.warning("Telegram userbot session not authorized yet. Authorize via CLI first.")
                return False

            me = await client.get_me()

            @client.on(events.NewMessage(incoming=True))
            async def _on_in(event):
                if not event.is_private:
                    return
                sender = await event.get_sender()
                sid = str(event.sender_id)
                sname = " ".join(filter(None, [getattr(sender, "first_name", ""), getattr(sender, "last_name", "")]))
                if self._on_inbound:
                    await self._on_inbound(
                        InboundMessage(
                            channel="telegram",
                            external_id=f"tg:{sid}",
                            sender_name=sname or sid,
                            text=event.raw_text or "",
                            is_from_owner=False,
                            is_self_chat=False,
                            raw_timestamp=time.time(),
                        )
                    )

            @client.on(events.NewMessage(outgoing=True))
            async def _on_out(event):
                if not event.is_private:
                    return
                peer_id = str(event.chat_id)
                is_saved = str(me.id) == peer_id
                if self._on_inbound:
                    await self._on_inbound(
                        InboundMessage(
                            channel="telegram",
                            external_id=f"tg:{me.id}",
                            sender_name=settings.get("app.owner_name", "User"),
                            text=event.raw_text or "",
                            is_from_owner=True,
                            is_self_chat=is_saved,
                            target_external_id="" if is_saved else f"tg:{peer_id}",
                            raw_timestamp=time.time(),
                        )
                    )

            self._userbot_client = client
            self._userbot_connected = True
            log.info("Telegram Userbot connected as %s", getattr(me, "username", me.id))
            return True
        except ImportError:
            log.info("Telethon not installed; Telegram userbot skipped (Bot mode still works!).")
            return False
        except Exception as exc:
            log.warning("Telegram userbot error: %s", exc)
            return False

    async def _poll_loop(self) -> None:
        while self._connected and self._client:
            try:
                r = await self._client.get(
                    self._api("getUpdates"),
                    params={"offset": self._offset, "timeout": 25},
                )
                if r.status_code != 200:
                    await asyncio.sleep(3.0)
                    continue
                for upd in r.json().get("result", []):
                    self._offset = max(self._offset, int(upd["update_id"]) + 1)
                    if "callback_query" in upd:
                        await self._handle_callback(upd["callback_query"])
                    elif "message" in upd:
                        await self._handle_bot_message(upd["message"])
            except asyncio.CancelledError:
                break
            except Exception as exc:
                log.debug("Telegram poll retry: %s", exc)
                await asyncio.sleep(3.0)

    async def _handle_callback(self, cb: dict[str, Any]) -> None:
        data = str(cb.get("data", ""))
        cb_id = cb.get("id")
        reply_text = "Tamam."
        if self.channel_manager:
            if data.startswith("draft_approve:"):
                did = data.split(":", 1)[1]
                res = await self.channel_manager.approve_draft(did)
                reply_text = "✅ Taslak gönderildi!" if res else "⚠️ Taslak bulunamadı."
            elif data.startswith("draft_reject:"):
                did = data.split(":", 1)[1]
                await self.channel_manager.reject_draft(did)
                reply_text = "❌ Taslak iptal edildi."
            elif data.startswith("sched_stop:"):
                parts = data.split(":", 2)
                if len(parts) == 3:
                    _, tid, cid = parts
                    stopped = await self.channel_manager.stop_scheduled_for_contact(cid, task_id=tid, via="button")
                    reply_text = "⏹️ Durduruldu." if stopped else "ℹ️ Zaten durdurulmuş."
        if self._client and cb_id:
            await self._client.post(
                self._api("answerCallbackQuery"),
                json={"callback_query_id": cb_id, "text": reply_text},
            )

    async def _download_tg_file(self, file_id: str, suffix: str) -> Path | None:
        if not self._client:
            return None
        try:
            info = (await self._client.get(self._api("getFile"), params={"file_id": file_id})).json()
            fpath = info["result"]["file_path"]
            dl = await self._client.get(f"https://api.telegram.org/file/bot{self.bot_token}/{fpath}")
            dl.raise_for_status()
            out = settings.tmp_path(f"tg_{int(time.time()*1000)}{suffix}")
            out.write_bytes(dl.content)
            return out
        except Exception:
            return None

    async def _handle_bot_message(self, msg: dict[str, Any]) -> None:
        chat = msg.get("chat") or {}
        if chat.get("type") != "private":
            return
        chat_id = str(chat.get("id", ""))
        user = msg.get("from") or {}
        name = " ".join(filter(None, [user.get("first_name", ""), user.get("last_name", "")])) or chat_id
        text = (msg.get("text") or msg.get("caption") or "").strip()

        audio_path = None
        image_path = None
        if msg.get("voice"):
            audio_path = await self._download_tg_file(msg["voice"]["file_id"], ".ogg")
        elif msg.get("photo"):
            image_path = await self._download_tg_file(msg["photo"][-1]["file_id"], ".jpg")

        is_admin = bool(self.admin_chat_id and chat_id == self.admin_chat_id)
        if self._on_inbound:
            await self._on_inbound(
                InboundMessage(
                    channel="telegram",
                    external_id=chat_id,
                    sender_name=name,
                    text=text,
                    is_from_owner=is_admin,
                    is_self_chat=is_admin,
                    audio_path=audio_path,
                    image_path=image_path,
                    raw_timestamp=float(msg.get("date") or time.time()),
                )
            )

    async def notify_admin_draft(self, draft: dict[str, Any]) -> None:
        """Push a 1-tap Approve/Reject card straight to the owner's Telegram Bot chat!"""
        if not self._connected or not self._client or not self.admin_chat_id:
            return
        text = (
            f"📝 **Taslak Onayı ({draft['channel'].upper()})**\n"
            f"👤 {draft['contact_name']}: _{draft['incoming_text'][:180]}_\n\n"
            f"🤖 Önerilen Cevap:\n{draft['draft_text']}"
        )
        kb = {
            "inline_keyboard": [
                [
                    {"text": "✅ Gönder", "callback_data": f"draft_approve:{draft['id']}"},
                    {"text": "❌ İptal", "callback_data": f"draft_reject:{draft['id']}"},
                ]
            ]
        }
        try:
            await self._client.post(
                self._api("sendMessage"),
                json={"chat_id": self.admin_chat_id, "text": text, "reply_markup": kb},
            )
        except Exception:
            pass

    async def send(self, msg: OutboundMessage) -> bool:
        # Userbot personal DM path (`tg:<peer_id>`)
        if msg.target_external_id.startswith("tg:") and self._userbot_client and self._userbot_connected:
            try:
                peer_id = int(msg.target_external_id.split(":", 1)[1])
                if msg.attachment_path and msg.attachment_path.exists():
                    await self._userbot_client.send_file(peer_id, str(msg.attachment_path), caption=msg.text or "")
                else:
                    await self._userbot_client.send_message(peer_id, msg.text or "")
                return True
            except Exception as exc:
                log.error("Telegram userbot send failed: %s", exc)
                return False

        # Official Bot API path
        if not self._connected or not self._client:
            return False
        chat_id = msg.target_external_id
        try:
            if msg.attachment_path and msg.attachment_path.exists():
                if msg.attachment_kind == "audio" or msg.voice_note:
                    with msg.attachment_path.open("rb") as f:
                        r = await self._client.post(
                            self._api("sendVoice"),
                            data={"chat_id": chat_id},
                            files={"voice": (msg.attachment_path.name, f, "audio/ogg")},
                        )
                    return r.status_code == 200
                if msg.attachment_kind == "image":
                    with msg.attachment_path.open("rb") as f:
                        r = await self._client.post(
                            self._api("sendPhoto"),
                            data={"chat_id": chat_id, "caption": (msg.text or "")[:1000]},
                            files={"photo": (msg.attachment_path.name, f, "image/png")},
                        )
                    return r.status_code == 200

            payload: dict[str, Any] = {"chat_id": chat_id, "text": (msg.text or "")[:4096]}
            if msg.reply_buttons:
                payload["reply_markup"] = json.dumps({"inline_keyboard": [msg.reply_buttons]})
            r = await self._client.post(self._api("sendMessage"), json=payload)
            return r.status_code == 200
        except Exception as exc:
            log.error("Telegram Bot send failed: %s", exc)
            return False

    async def stop(self) -> None:
        self._connected = False
        if self._poll_task:
            self._poll_task.cancel()
        if self._client:
            await self._client.aclose()
        if self._userbot_client:
            await self._userbot_client.disconnect()
