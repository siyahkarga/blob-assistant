"""
Blob Assistant — WhatsApp Bridge Adapter (whatsmeow / Evolution API / Baileys compatible).

Connects to a local self-hosted WhatsApp multi-device bridge (`http://127.0.0.1:8790`),
receives real-time messages via webhook (`/api/webhooks/whatsapp`), captures `fromMe`
owner messages for live inbox & style learning, and exposes QR pairing right in the WebApp.
"""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from channels.base import ChannelAdapter, InboundHandler
from config.settings import settings
from core.models import InboundMessage, OutboundMessage

log = logging.getLogger("my_assistant.channels.whatsapp")


class WhatsAppAdapter(ChannelAdapter):
    name = "whatsapp"

    def __init__(self) -> None:
        self.provider = settings.get("channels.whatsapp.provider", "whatsmeow")
        self.bridge_url = settings.get("channels.whatsapp.bridge_url", "http://127.0.0.1:8790").rstrip("/")
        self.api_key = settings.env("WHATSAPP_BRIDGE_API_KEY", "").strip()
        self.instance = settings.env("WHATSAPP_INSTANCE", "my_assistant").strip()
        self.owner_jid = settings.env("WHATSAPP_OWNER_JID", "").strip()
        self._on_inbound: InboundHandler | None = None
        self._connected = False

    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["apikey"] = self.api_key
            h["Authorization"] = f"Bearer {self.api_key}"
        return h

    def status(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "enabled": bool(settings.get("channels.whatsapp.enabled", False)),
            "connected": self._connected,
            "provider": self.provider,
            "bridge_url": self.bridge_url,
        }

    def set_inbound_handler(self, on_inbound: InboundHandler) -> None:
        self._on_inbound = on_inbound

    async def start(self, on_inbound: InboundHandler) -> bool:
        self._on_inbound = on_inbound
        if not settings.get("channels.whatsapp.enabled", False):
            return False
        self._connected = await self.check_health()
        return self._connected

    async def check_health(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=3.0, headers=self._headers()) as client:
                for ep in ("/health", "/status", f"/instance/connectionState/{self.instance}"):
                    try:
                        r = await client.get(f"{self.bridge_url}{ep}")
                        if r.status_code == 200:
                            return True
                    except Exception:
                        continue
        except Exception:
            pass
        return False

    async def fetch_qr(self) -> dict[str, Any]:
        """Fetch pairing QR payload from local whatsmeow / Evolution bridge for WebApp display."""
        try:
            async with httpx.AsyncClient(timeout=8.0, headers=self._headers()) as client:
                ep = f"/instance/connect/{self.instance}" if self.provider == "evolution" else "/qr"
                r = await client.get(f"{self.bridge_url}{ep}")
                if r.status_code == 200:
                    return r.json()
        except Exception as exc:
            return {"error": str(exc), "code": "bridge_unreachable"}
        return {"error": "WhatsApp bridge is unreachable", "code": "bridge_unreachable"}

    async def ingest_webhook(self, payload: dict[str, Any]) -> bool:
        """
        Normalize incoming webhooks from EITHER `whatsmeow` OR `Evolution API / Baileys`
        and feed them straight into ChannelManager!
        """
        if not self._on_inbound:
            return False

        # Evolution API format: {"event": "messages.upsert", "data": {"key": {...}, "message": {...}}}
        data = payload.get("data", payload)
        key = data.get("key") or {}
        remote_jid = str(key.get("remoteJid") or data.get("from") or data.get("chat_jid") or "").strip()
        if not remote_jid or remote_jid.endswith("@g.us") or remote_jid == "status@broadcast":
            return False  # Skip group broadcasts

        from_me = bool(key.get("fromMe") or data.get("from_me") or data.get("fromMe"))
        push_name = str(data.get("pushName") or data.get("sender_name") or "").strip()

        msg_obj = data.get("message") or {}
        if isinstance(msg_obj, str):
            text = msg_obj
        else:
            text = (
                msg_obj.get("conversation")
                or (msg_obj.get("extendedTextMessage") or {}).get("text")
                or data.get("text")
                or data.get("body")
                or ""
            ).strip()

        if not text:
            return False

        phone = "+" + remote_jid.split("@")[0] if remote_jid[0:1].isdigit() else remote_jid
        is_self = bool(self.owner_jid and remote_jid == self.owner_jid) or bool(data.get("is_self_chat"))

        if from_me and not is_self:
            inbound = InboundMessage(
                channel="whatsapp",
                external_id=self.owner_jid or "owner",
                sender_name=settings.get("app.owner_name", "User"),
                text=text,
                is_from_owner=True,
                is_self_chat=False,
                target_external_id=phone,
                target_name=push_name,
                raw_timestamp=time.time(),
            )
        else:
            inbound = InboundMessage(
                channel="whatsapp",
                external_id=phone,
                sender_name=push_name or phone[-6:],
                text=text,
                is_from_owner=is_self,
                is_self_chat=is_self,
                raw_timestamp=time.time(),
            )

        self._connected = True
        await self._on_inbound(inbound)
        return True

    async def send(self, msg: OutboundMessage) -> bool:
        target = msg.target_external_id.lstrip("+")
        try:
            async with httpx.AsyncClient(timeout=20.0, headers=self._headers()) as client:
                if self.provider == "evolution":
                    r = await client.post(
                        f"{self.bridge_url}/message/sendText/{self.instance}",
                        json={"number": target, "text": msg.text},
                    )
                else:
                    r = await client.post(
                        f"{self.bridge_url}/send",
                        json={
                            "to": msg.target_external_id,
                            "text": msg.text,
                            "attachment": str(msg.attachment_path) if msg.attachment_path else None,
                            "voice_note": msg.voice_note,
                        },
                    )
                return r.status_code < 300
        except Exception as exc:
            log.error("WhatsApp send error: %s", exc)
            return False

    async def stop(self) -> None:
        self._connected = False
