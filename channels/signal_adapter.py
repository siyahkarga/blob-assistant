"""
Blob Assistant — Thin Signal Channel Adapter (signal-cli JSON-RPC over TCP).

Zero business logic here: solely handles daemon lifecycle, JSON-RPC send/receive,
Note-to-Self detection, `syncMessage` (owner-to-contact live sync), and attachments.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from channels.base import ChannelAdapter, InboundHandler
from config.settings import settings
from core.models import InboundMessage, OutboundMessage

log = logging.getLogger("my_assistant.channels.signal")


def _signal_data_dirs() -> list[Path]:
    return [
        Path.home() / ".local/share/signal-cli/attachments",
        Path.home() / ".signal-cli/data/attachments",
    ]


def _resolve_attachment(att: dict[str, Any]) -> Path | None:
    aid = att.get("id")
    if not aid:
        return None
    for base in _signal_data_dirs():
        p = base / str(aid)
        if p.exists():
            return p
    return None


class SignalAdapter(ChannelAdapter):
    name = "signal"

    def __init__(self) -> None:
        self.phone = settings.env("SIGNAL_PHONE", "").strip()
        self.cli_bin = Path(settings.get("channels.signal.signal_cli_bin", "~/.signal-cli/bin/signal-cli")).expanduser()
        self.host = settings.get("channels.signal.daemon_host", "127.0.0.1")
        self.port = int(settings.get("channels.signal.daemon_port", 7583))
        self.dry_run = bool(settings.get("channels.signal.dry_run", False))

        self._proc: asyncio.subprocess.Process | None = None
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._listen_task: asyncio.Task | None = None
        self._on_inbound: InboundHandler | None = None
        self._connected = False
        self._boot_ts = time.time()
        self._rpc_id = 0
        self._pending_rpc: dict[int, asyncio.Future] = {}
        self._seen_ts: dict[int, float] = {}

    def status(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "enabled": bool(settings.get("channels.signal.enabled", False) and self.phone),
            "connected": self._connected,
            "phone_configured": bool(self.phone),
            "dry_run": self.dry_run,
        }

    async def start(self, on_inbound: InboundHandler) -> bool:
        self._on_inbound = on_inbound
        if not settings.get("channels.signal.enabled", False) or not self.phone:
            return False
        if not self.cli_bin.exists():
            log.warning("signal-cli binary not found at %s", self.cli_bin)
            return False

        # Start daemon only if TCP port isn't already listening
        if not await self._try_connect():
            await self._launch_daemon()
            for _ in range(30):
                await asyncio.sleep(1.5)
                if await self._try_connect():
                    break

        if not self._connected:
            log.error("Signal daemon did not become reachable on %s:%s", self.host, self.port)
            return False

        self._listen_task = asyncio.create_task(self._read_loop())
        return True

    async def _launch_daemon(self) -> None:
        env = os.environ.copy()
        local_java = Path.home() / ".local/java/jdk-25.0.3+9-jre"
        if (local_java / "bin/java").exists():
            env["JAVA_HOME"] = str(local_java)
            env["PATH"] = f"{local_java / 'bin'}:{env.get('PATH', '')}"
        env["SIGNAL_CLI_OPTS"] = "-Djava.net.preferIPv4Stack=true"

        cmd = [
            str(self.cli_bin),
            "-a", self.phone,
            "daemon",
            "--tcp", f"{self.host}:{self.port}",
            "--no-receive-stdout",
        ]
        log.info("Starting signal-cli daemon on %s:%s", self.host, self.port)
        self._proc = await asyncio.create_subprocess_exec(
            *cmd,
            env=env,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )

    async def _try_connect(self) -> bool:
        try:
            self._reader, self._writer = await asyncio.wait_for(
                asyncio.open_connection(self.host, self.port), timeout=2.5
            )
            self._connected = True
            return True
        except Exception:
            self._connected = False
            return False

    async def _read_loop(self) -> None:
        while self._connected and self._reader:
            try:
                raw = await self._reader.readline()
                if not raw:
                    self._connected = False
                    await asyncio.sleep(2.0)
                    if not await self._try_connect():
                        break
                    continue
                msg = json.loads(raw.decode("utf-8", errors="replace"))
                # RPC response?
                if "id" in msg and msg["id"] in self._pending_rpc:
                    fut = self._pending_rpc.pop(msg["id"])
                    if not fut.done():
                        fut.set_result(msg)
                    continue
                if msg.get("method") == "receive":
                    parsed = self._parse_envelope(msg)
                    if parsed and self._on_inbound:
                        asyncio.create_task(self._on_inbound(parsed))
            except asyncio.CancelledError:
                break
            except Exception as exc:
                log.warning("Signal read loop error: %s", exc)
                await asyncio.sleep(1.0)

    def _parse_envelope(self, raw: dict[str, Any]) -> InboundMessage | None:
        params = raw.get("params") or {}
        result = params.get("result", params)
        env = result.get("envelope") or {}
        if env.get("receiptMessage") or env.get("typingMessage"):
            return None

        ts_ms = int(env.get("timestamp") or 0)
        if ts_ms:
            now = time.time()
            self._seen_ts = {k: v for k, v in self._seen_ts.items() if now - v < 45}
            if ts_ms in self._seen_ts or (ts_ms / 1000.0) < (self._boot_ts - 2):
                return None
            self._seen_ts[ts_ms] = now

        source = env.get("sourceNumber") or env.get("source") or env.get("sourceUuid") or ""
        source_name = env.get("sourceName") or ""

        # 1. Sync message (sent from owner's phone: either Note-to-Self OR owner -> contact!)
        sync = env.get("syncMessage")
        if isinstance(sync, dict) and sync.get("sentMessage"):
            sent = sync["sentMessage"]
            dest = sent.get("destinationNumber") or sent.get("destination") or ""
            body = (sent.get("message") or "").strip()
            audio, img = self._extract_media(sent.get("attachments") or [])
            if not dest or dest == self.phone:
                return InboundMessage(
                    channel="signal",
                    external_id=self.phone,
                    sender_name=settings.get("app.owner_name", "User"),
                    text=body,
                    is_from_owner=True,
                    is_self_chat=True,
                    audio_path=audio,
                    image_path=img,
                    raw_timestamp=ts_ms / 1000.0 if ts_ms else time.time(),
                )
            return InboundMessage(
                channel="signal",
                external_id=self.phone,
                sender_name=settings.get("app.owner_name", "User"),
                text=body,
                is_from_owner=True,
                is_self_chat=False,
                target_external_id=dest,
                target_name=sent.get("destinationName") or "",
                audio_path=audio,
                image_path=img,
                raw_timestamp=ts_ms / 1000.0 if ts_ms else time.time(),
            )

        # 2. Normal incoming data message
        data_msg = env.get("dataMessage")
        if not isinstance(data_msg, dict):
            return None
        if data_msg.get("groupInfo"):
            return None  # Ignore noisy group chats by default

        body = (data_msg.get("message") or "").strip()
        audio, img = self._extract_media(data_msg.get("attachments") or [])
        quote = (data_msg.get("quote") or {}).get("text") or ""

        is_self = source == self.phone
        return InboundMessage(
            channel="signal",
            external_id=source,
            sender_name=source_name or source[-6:],
            text=body,
            is_from_owner=is_self,
            is_self_chat=is_self,
            audio_path=audio,
            image_path=img,
            quote_text=quote,
            raw_timestamp=ts_ms / 1000.0 if ts_ms else time.time(),
        )

    def _extract_media(self, attachments: list[dict[str, Any]]) -> tuple[Path | None, Path | None]:
        audio: Path | None = None
        image: Path | None = None
        for att in attachments:
            ctype = str(att.get("contentType", "")).lower()
            p = _resolve_attachment(att)
            if not p:
                continue
            if ctype.startswith("audio/") and audio is None:
                audio = p
            elif ctype.startswith("image/") and image is None:
                image = p
        return audio, image

    async def send(self, msg: OutboundMessage) -> bool:
        if self.dry_run:
            log.info("[Signal DRY-RUN] -> %s: %s", msg.target_external_id, msg.text[:80])
            return True
        if not self._connected or not self._writer:
            return False

        self._rpc_id += 1
        rid = self._rpc_id
        params: dict[str, Any] = {"message": msg.text or ""}
        if msg.target_external_id == self.phone:
            params["noteToSelf"] = True
        else:
            params["recipient"] = [msg.target_external_id]
        if msg.attachment_path and msg.attachment_path.exists():
            params["attachments"] = [str(msg.attachment_path)]

        req = {"jsonrpc": "2.0", "id": rid, "method": "send", "params": params}
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending_rpc[rid] = fut
        try:
            self._writer.write((json.dumps(req) + "\n").encode("utf-8"))
            await self._writer.drain()
            resp = await asyncio.wait_for(fut, timeout=20.0)
            return "error" not in resp
        except Exception as exc:
            self._pending_rpc.pop(rid, None)
            log.error("Signal send failed: %s", exc)
            return False

    async def stop(self) -> None:
        self._connected = False
        if self._listen_task:
            self._listen_task.cancel()
        if self._writer:
            try:
                self._writer.close()
            except Exception:
                pass
        if self._proc and self._proc.returncode is None:
            self._proc.terminate()
