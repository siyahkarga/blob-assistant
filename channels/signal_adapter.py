"""
Blob Assistant — Thin Signal Channel Adapter (signal-cli JSON-RPC over TCP).

Zero business logic here: solely handles daemon lifecycle, JSON-RPC send/receive,
Note-to-Self detection, `syncMessage` (owner-to-contact live sync), and attachments.
"""

from __future__ import annotations

import asyncio
import json
import os
import logging
import time
from pathlib import Path
from typing import Any

from channels.base import ChannelAdapter, InboundHandler
from config.settings import settings
from core.models import InboundMessage, OutboundMessage

log = logging.getLogger("my_assistant.channels.signal")

_LINE_LIMIT = 64 * 1024 * 1024  # bytes per JSON-RPC line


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
        # The account set up in Settings (channels.signal.account) or, as before, SIGNAL_PHONE in the env file
        self.phone = (str(settings.get("channels.signal.account", "") or "") or settings.env("SIGNAL_PHONE", "")).strip()
        self.last_error = ""
        self._log_path: Path | str = ""
        self.cli_bin = Path(settings.get("channels.signal.signal_cli_bin", "~/.signal-cli/bin/signal-cli")).expanduser()
        self.host = settings.get("channels.signal.daemon_host", "127.0.0.1")
        self.port = int(settings.get("channels.signal.daemon_port", 7583))
        # Contacts wall: signal-cli listens on a private socket in a folder agent commands cannot see (a TCP port on
        # 127.0.0.1 has no password: any program could list your contacts through it). Windows keeps TCP.
        transport = str(settings.get("channels.signal.transport", "socket") or "socket").lower()
        self.socket_path = str(settings.data_path("run", "signal.sock")) if (transport == "socket" and os.name == "posix") else ""
        self.dry_run = bool(settings.get("channels.signal.dry_run", False))

        self._proc: asyncio.subprocess.Process | None = None
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._listen_task: asyncio.Task | None = None
        self._on_inbound: InboundHandler | None = None
        self._on_event: Any = None
        self._connected = False
        self._boot_ts = time.time()
        self._rpc_id = 0
        self._pending_rpc: dict[int, asyncio.Future] = {}
        self._seen_ts: dict[int, float] = {}

    def set_event_handler(self, cb: Any) -> None:
        self._on_event = cb

    def status(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "enabled": bool(settings.get("channels.signal.enabled", False) and self.phone),
            "connected": self._connected,
            "phone_configured": bool(self.phone),
            "account": self.phone,
            "cli_installed": self.cli_bin.exists(),
            "last_error": self.last_error,
            "dry_run": self.dry_run,
        }

    async def connect(self, account: str, on_inbound: InboundHandler | None = None) -> bool:
        """(Re)start with `account` while the app runs (Settings → Connect Signal)."""
        await self.stop()
        self.phone = account.strip()
        self.cli_bin = Path(settings.get("channels.signal.signal_cli_bin", "~/.signal-cli/bin/signal-cli")).expanduser()
        return await self.start(on_inbound or self._on_inbound)  # type: ignore[arg-type]

    async def start(self, on_inbound: InboundHandler) -> bool:
        self._on_inbound = on_inbound
        self.last_error = ""
        if not settings.get("channels.signal.enabled", False) or not self.phone:
            return False
        if not self.cli_bin.exists():
            log.warning("signal-cli binary not found at %s", self.cli_bin)
            self.last_error = f"signal-cli not found at {self.cli_bin}"
            return False
        from channels.signal_setup import account_registered

        if not account_registered(self.phone):
            self.last_error = (
                f"{self.phone} is no longer linked on this computer (Signal removed this device). "
                "Link it again: Contacts → Connect Signal → Show QR code."
            )
            log.warning("Signal account %s is not registered in signal-cli", self.phone)
            return False

        # Start daemon only if TCP port isn't already listening
        if not await self._try_connect():
            await self._launch_daemon()
            for _ in range(40):
                await asyncio.sleep(1.5)
                if await self._try_connect():
                    break
                if self._proc and self._proc.returncode is not None:  # signal-cli gave up: show its reason
                    self.last_error = self._daemon_log_tail() or f"signal-cli stopped (exit {self._proc.returncode})"
                    if "[403]" in self.last_error or "Authorization failed" in self.last_error:
                        self.last_error = (
                            "Signal did not accept this computer's link (403: it was removed or replaced on the phone). "
                            "Link again with a new QR code; on the phone, remove older \"Blob Assistant\" entries under Linked devices first."
                        )
                    log.error("signal-cli daemon exited: %s", self.last_error)
                    return False

        if not self._connected:
            log.error("Signal daemon did not become reachable on %s", self.socket_path or f"{self.host}:{self.port}")
            self.last_error = "signal-cli did not start (is the account still linked or registered?)"
            return False

        self._listen_task = asyncio.create_task(self._read_loop())
        return True

    async def _launch_daemon(self) -> None:
        from channels.signal_setup import java_env

        env = java_env()

        if self.socket_path:
            sock = Path(self.socket_path)
            sock.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(sock.parent, 0o700)
                sock.unlink(missing_ok=True)  # a stale socket from a signal-cli that is gone
            except OSError:
                pass
            self._stop_legacy_tcp_daemon()
            where = ["--socket", str(sock)]
            log.info("Starting signal-cli daemon on a private socket (%s)", sock)
        else:
            where = ["--tcp", f"{self.host}:{self.port}"]
            log.info("Starting signal-cli daemon on %s:%s", self.host, self.port)
        cmd = [
            str(self.cli_bin),
            "-a", self.phone,
            "daemon",
            *where,
            "--no-receive-stdout",
        ]
        self._log_path = settings.data_path("logs", "signal-cli.log")
        logf = open(self._log_path, "ab")  # noqa: SIM115 — handed to the child process
        try:
            logf.write(f"\n--- start {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n".encode())
            logf.flush()
            self._proc = await asyncio.create_subprocess_exec(
                *cmd,
                env=env,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=logf,
            )
        finally:
            logf.close()

    def _daemon_log_tail(self) -> str:
        try:
            text = Path(self._log_path).read_text(encoding="utf-8", errors="replace")
        except Exception:
            return ""
        lines = [ln.strip() for ln in text.split("--- start")[-1].splitlines()[1:] if ln.strip()]
        return " · ".join(lines[-2:])[:300]

    def _stop_legacy_tcp_daemon(self) -> None:
        """An older Blob Assistant ran signal-cli on TCP port 7583; if one is still running it holds the account."""
        try:
            import psutil

            for conn in psutil.net_connections(kind="tcp"):
                if conn.status == psutil.CONN_LISTEN and conn.laddr and conn.laddr.port == self.port and conn.pid:
                    proc = psutil.Process(conn.pid)
                    if "signal-cli" in " ".join(proc.cmdline()) and proc.username() == psutil.Process().username():
                        log.info("Stopping the old signal-cli daemon on TCP port %s (pid %s)", self.port, conn.pid)
                        proc.terminate()
                        proc.wait(timeout=10)
        except Exception as exc:
            log.debug("Old signal-cli check: %s", exc)

    async def _try_connect(self) -> bool:
        try:
            # One JSON-RPC message is one line; a contact list of hundreds of people is far bigger than asyncio's 64 KiB default
            if self.socket_path:
                conn = asyncio.open_unix_connection(self.socket_path, limit=_LINE_LIMIT)
            else:
                conn = asyncio.open_connection(self.host, self.port, limit=_LINE_LIMIT)
            self._reader, self._writer = await asyncio.wait_for(conn, timeout=2.5)
            self._connected = True
            return True
        except Exception:
            self._connected = False
            return False

    async def _read_loop(self) -> None:
        skip_rest = False  # after an over-long line, drop the rest of it instead of parsing a fragment
        while self._connected and self._reader:
            try:
                try:
                    raw = await self._reader.readline()
                except ValueError as exc:  # line longer than _LINE_LIMIT: asyncio dropped the part it had read
                    log.warning("Signal sent a message longer than %d bytes; skipped (%s)", _LINE_LIMIT, exc)
                    skip_rest = True
                    continue
                if skip_rest and raw:
                    skip_rest = False
                    continue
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
                    ev = self._parse_event(msg)
                    if ev and self._on_event:
                        asyncio.create_task(self._on_event(ev))
                    parsed = self._parse_envelope(msg)
                    if parsed and self._on_inbound:
                        asyncio.create_task(self._on_inbound(parsed))
            except asyncio.CancelledError:
                break
            except Exception as exc:
                log.warning("Signal read loop error: %s", exc)
                await asyncio.sleep(1.0)

    def _parse_event(self, raw: dict[str, Any]) -> dict[str, Any] | None:
        params = raw.get("params") or {}
        result = params.get("result", params)
        env = result.get("envelope") or {}
        source = env.get("sourceNumber") or env.get("source") or env.get("sourceUuid") or ""
        if not source:
            return None
        rcpt = env.get("receiptMessage")
        if isinstance(rcpt, dict):
            status = "read" if (rcpt.get("isRead") or rcpt.get("isViewed")) else ("delivered" if rcpt.get("isDelivery") else "")
            timestamps = [int(x) for x in (rcpt.get("timestamps") or []) if x]
            if status and timestamps:
                return {"channel": "signal", "kind": "receipt", "external_id": source, "status": status, "timestamps": timestamps}
        tm = env.get("typingMessage")
        if isinstance(tm, dict) and not tm.get("groupId"):
            act = str(tm.get("action") or "").upper()
            if act in ("STARTED", "STOPPED"):
                return {"channel": "signal", "kind": "typing", "external_id": source, "typing": act == "STARTED"}
        dm = env.get("dataMessage")
        if isinstance(dm, dict) and not dm.get("groupInfo") and isinstance(dm.get("reaction"), dict):
            rx = dm["reaction"]
            emoji = str(rx.get("emoji") or "").strip()
            target_ts = int(rx.get("targetSentTimestamp") or 0)
            if emoji and not rx.get("isRemove"):
                return {
                    "channel": "signal",
                    "kind": "reaction",
                    "external_id": source,
                    "emoji": emoji,
                    "target_ts": target_ts,
                }
        return None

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
            sent_ts = int(sent.get("timestamp") or ts_ms or 0)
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
                raw_timestamp=(sent_ts / 1000.0) if sent_ts else time.time(),
                extra={"signal_ts": sent_ts} if sent_ts else {},
            )

        # 2. Normal incoming data message
        data_msg = env.get("dataMessage")
        if not isinstance(data_msg, dict):
            return None
        if data_msg.get("groupInfo"):
            return None  # Ignore noisy group chats by default

        body = (data_msg.get("message") or "").strip()
        audio, img = self._extract_media(data_msg.get("attachments") or [])
        if data_msg.get("reaction") and not body and not audio and not img:
            return None
        qobj = data_msg.get("quote") or {}
        quote = (qobj.get("text") or "") if isinstance(qobj, dict) else ""
        quote_ts = int(qobj.get("id") or 0) if isinstance(qobj, dict) else 0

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
            extra={"quote_ts": quote_ts} if quote_ts else {},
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

    async def _rpc(self, method: str, params: dict[str, Any] | None = None, timeout: float = 20.0) -> dict[str, Any]:
        if not self._connected or not self._writer:
            raise ConnectionError("Signal is not connected")
        self._rpc_id += 1
        rid = self._rpc_id
        req = {"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending_rpc[rid] = fut
        try:
            self._writer.write((json.dumps(req) + "\n").encode("utf-8"))
            await self._writer.drain()
            return await asyncio.wait_for(fut, timeout=timeout)
        finally:
            self._pending_rpc.pop(rid, None)

    async def request_sync(self) -> None:
        """Ask the phone to send its contacts and groups again (they arrive in the background)."""
        try:
            await self._rpc("sendSyncRequest", {}, timeout=20.0)
        except Exception as exc:
            log.info("Signal sync request failed: %s", exc)

    async def avatar(self, external_id: str) -> bytes:
        """The person's Signal profile photo (or the photo from the phone's address book), as raw image bytes."""
        import base64

        for key in ("profile", "contact"):
            try:
                resp = await self._rpc("getAvatar", {key: external_id}, timeout=10.0)
            except Exception:
                continue
            res = resp.get("result")
            data = res.get("data") if isinstance(res, dict) else ""
            if data:
                try:
                    return base64.b64decode(data)
                except ValueError:
                    continue
        return b""

    async def list_contacts(self) -> list[dict[str, Any]]:
        """Your Signal contacts (synced from the phone when Blob Assistant is a linked device)."""
        resp = await self._rpc("listContacts", {}, timeout=60.0)
        if "error" in resp:
            raise RuntimeError(str((resp.get("error") or {}).get("message") or resp["error"]))
        res = resp.get("result")
        return res if isinstance(res, list) else []

    async def send(self, msg: OutboundMessage) -> bool:
        if self.dry_run:
            log.info("[Signal DRY-RUN] -> %s: %s", msg.target_external_id, msg.text[:80])
            return True
        if not self._connected or not self._writer:
            self.last_error = "Signal is not connected"
            return False

        params: dict[str, Any] = {"message": msg.text or ""}
        if msg.target_external_id == self.phone:
            params["noteToSelf"] = True
        else:
            params["recipient"] = [msg.target_external_id]
        if msg.attachment_path and msg.attachment_path.exists():
            params["attachments"] = [str(msg.attachment_path)]
        try:
            resp = await self._rpc("send", params)
        except Exception as exc:
            log.error("Signal send failed: %s", exc)
            self.last_error = f"send failed: {exc or type(exc).__name__}"
            return False
        if "error" in resp:
            err = resp.get("error") or {}
            self.last_error = str(err.get("message") if isinstance(err, dict) else err)[:300]
            log.warning("Signal send rejected: %s", self.last_error)
            return False
        res = resp.get("result")
        if isinstance(res, dict) and res.get("timestamp"):
            try:
                msg.meta["signal_ts"] = int(res["timestamp"])
            except Exception:
                pass
        self.last_error = ""
        return True

    async def stop(self) -> None:
        self._connected = False
        if self._listen_task:
            self._listen_task.cancel()
            self._listen_task = None
        if self._writer:
            try:
                self._writer.close()
            except Exception:
                pass
        self._writer = None
        self._reader = None
        if self._proc and self._proc.returncode is None:
            self._proc.terminate()
            try:
                await asyncio.wait_for(self._proc.wait(), timeout=10)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
        self._proc = None
