"""
Blob Assistant — Core FastAPI + WebSocket Daemon & Security Gateway.

Runs locally on the RTX 4090 PC (zero third-party VPS storage), serves the modern
WebApp/Mobile PWA, exposes REST + real-time WebSocket APIs, and manages all
4 isolated personas, multi-channel bridges, voice engines, and universal capabilities.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import signal
import shutil
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Cookie, Depends, FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from capabilities import load_all_capabilities
from capabilities.comfyui_studio import shutdown_comfy
from capabilities.gui_agent import is_kill_switch_active, reset_kill_switch, trigger_kill_switch
from capabilities.mcp_client import MCPManager
from capabilities.registry import registry
from channels.manager import ChannelManager
from channels.signal_adapter import SignalAdapter
from channels.telegram_adapter import TelegramAdapter
from channels.whatsapp_adapter import WhatsAppAdapter
from config.settings import PROJECT_ROOT, settings
from core.version import __version__

# Changes every time the assistant process starts (open windows use it to notice a restart)
BOOT_ID = secrets.token_hex(6)
from core.bus import EventBus
from core.llm.factory import LLMFactory
from core.models import OutboundMessage
from core.orchestrator import Orchestrator
from core.personas import PersonaManager
from core.vram import VRAMOrchestrator
from memory.db import MemoryDB
from memory.profiler import BackgroundProfiler
from voice.benchmark import run_voice_benchmark
from voice.stt import STTEngine
from voice.tts import TTSEngine

log = logging.getLogger("my_assistant.daemon")

SESSION_COOKIE = "my_assistant_session"


# ── Password & Token Security (stdlib PBKDF2-HMAC-SHA256) ──────────


def _hash_secret(secret: str, salt_hex: str | None = None) -> str:
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", secret.encode("utf-8"), salt, 200_000)
    return f"pbkdf2_sha256${salt.hex()}${dk.hex()}"


def _verify_secret(secret: str, stored: str) -> bool:
    try:
        _, salt_hex, expected = stored.split("$", 2)
        candidate = _hash_secret(secret, salt_hex).split("$", 2)[2]
        return hmac.compare_digest(candidate, expected)
    except Exception:
        return False


class AuthManager:
    def __init__(self, db: MemoryDB) -> None:
        self.db = db
        self._signing_key = self._load_or_create_signing_key()
        # Bootstrap password from env if provided and not yet stored
        env_pw = settings.env("MY_ASSISTANT_PASSWORD", "").strip()
        if env_pw and not self.has_password():
            self.set_password(env_pw)

    def _load_or_create_signing_key(self) -> bytes:
        k = settings.env("MY_ASSISTANT_SESSION_SECRET", "").strip()
        if not k:
            k = secrets.token_hex(32)
            settings.save_env("MY_ASSISTANT_SESSION_SECRET", k)
        return k.encode("utf-8")

    def has_password(self) -> bool:
        return bool(self.db.get_kv("auth_password_hash"))

    def set_password(self, password: str) -> None:
        if len(password) < 4:
            raise ValueError("Şifre en az 4 karakter olmalıdır.")
        self.db.set_kv("auth_password_hash", _hash_secret(password))

    def verify_password(self, password: str) -> bool:
        stored = self.db.get_kv("auth_password_hash")
        if not stored:
            return False
        return _verify_secret(password, stored)

    def has_pin(self) -> bool:
        return bool(self.db.get_kv("auth_private_pin_hash"))

    def set_pin(self, pin: str) -> None:
        clean = (pin or "").strip()
        if not clean:
            self.db.set_kv("auth_private_pin_hash", "")
            return
        self.db.set_kv("auth_private_pin_hash", _hash_secret(clean))

    def verify_pin(self, pin: str) -> bool:
        stored = self.db.get_kv("auth_private_pin_hash")
        if not stored:
            return True
        return _verify_secret((pin or "").strip(), stored)

    def issue_token(self, pin_unlocked: bool = False) -> str:
        ttl = int(settings.get("security.session_ttl_hours", 168)) * 3600
        payload = json.dumps({"exp": int(time.time()) + ttl, "pin": pin_unlocked}, separators=(",", ":")).encode()
        b64 = base64.urlsafe_b64encode(payload).decode("ascii")
        sig = hmac.new(self._signing_key, b64.encode("ascii"), hashlib.sha256).hexdigest()
        return f"{b64}.{sig}"

    def verify_token(self, token: str | None) -> dict[str, Any] | None:
        if not token or "." not in token:
            return None
        b64, sig = token.rsplit(".", 1)
        expected = hmac.new(self._signing_key, b64.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        try:
            data = json.loads(base64.urlsafe_b64decode(b64.encode("ascii")))
            if time.time() > float(data.get("exp", 0)):
                return None
            return data
        except Exception:
            return None


# ── Application Container ──────────────────────────────────────────


class AssistantRuntime:
    def __init__(
        self,
        db_path: Path | str | None = None,
        start_channels: bool = True,
        *,
        main_daemon: bool = False,
        port: int = 0,
    ) -> None:
        # Only the real daemon process (main.py) owns the PID file and the launcher control token
        self.main_daemon = bool(main_daemon)
        self.port = int(port or settings.get("app.port", 8090))
        load_all_capabilities()
        self.start_channels = start_channels
        self.db = MemoryDB(db_path=db_path)
        self.auth = AuthManager(self.db)
        self.bus = EventBus()
        self.personas = PersonaManager()
        self.llm_factory = LLMFactory(db=self.db)
        self.vram = VRAMOrchestrator(event_bus=self.bus)
        self.stt = STTEngine()
        self.tts = TTSEngine(vram=self.vram)
        self.profiler = BackgroundProfiler(self.db, self.llm_factory)
        self.orchestrator = Orchestrator(
            db=self.db,
            personas=self.personas,
            llm_factory=self.llm_factory,
            vram=self.vram,
            bus=self.bus,
            profiler=self.profiler,
            tts=self.tts,
        )
        self.channels = ChannelManager(
            db=self.db,
            orchestrator=self.orchestrator,
            personas=self.personas,
            bus=self.bus,
            stt=self.stt,
            tts=self.tts,
        )
        self.orchestrator.channel_manager = self.channels
        self.signal_adapter = SignalAdapter()
        self.telegram_adapter = TelegramAdapter(channel_manager=self.channels)
        self.whatsapp_adapter = WhatsAppAdapter()
        self.channels.register(self.signal_adapter)
        self.channels.register(self.telegram_adapter)
        self.channels.register(self.whatsapp_adapter)
        self.mcp = MCPManager()
        from core.scheduler import Scheduler

        self.scheduler = Scheduler(self)
        self.channels.scheduler = self.scheduler
        self.ai_powered_on: bool = True
        self._active_tasks: set[asyncio.Task] = set()
        self._task_is_remote: dict[asyncio.Task, bool] = {}
        self._live_runs: dict[str, dict[str, Any]] = {}
        self._live_tasks: dict[str, asyncio.Task] = {}
        self._full_cleanup: dict[str, Any] | None = None
        self._update_task: asyncio.Task | None = None
        self._cli_warmup_task: asyncio.Task | None = None
        # Agent messages waiting for a busy chat: session_id -> [message, …]
        self._agent_inbox: dict[str, list[dict[str, Any]]] = {}
        self.control_token: str = ""
        self._user_cancelled_reqs: set[str] = set()
        self._focused_chat: dict[str, Any] = {"persona_id": "age", "session_id": "", "last_activity_ts": time.time()}
        self._proactive_task: asyncio.Task | None = None
        self._proactive_nudged_keys: set[str] = set()
        self._known_exited_procs: set[str] = set()
        self.bus.on("agent_progress", self._mirror_bus_progress)
        self.bus.on("tool_activity", self._mirror_bus_tool)

    def get_proactive_config(self) -> dict[str, Any]:
        default_enabled = bool(settings.get("proactive.enabled", False))
        default_idle = int(settings.get("proactive.idle_minutes", 8) or 8)
        saved = self.db.get_kv("proactive_config", None)
        if not isinstance(saved, dict):
            return {"enabled": default_enabled, "idle_minutes": default_idle, "watch_processes": True}
        return {
            "enabled": bool(saved.get("enabled", default_enabled)),
            "idle_minutes": max(1, min(120, int(saved.get("idle_minutes", default_idle) or default_idle))),
            "watch_processes": bool(saved.get("watch_processes", True)),
        }

    def set_proactive_config(self, *, enabled: bool | None = None, idle_minutes: int | None = None, watch_processes: bool | None = None) -> dict[str, Any]:
        cur = self.get_proactive_config()
        if enabled is not None:
            cur["enabled"] = bool(enabled)
        if idle_minutes is not None:
            cur["idle_minutes"] = max(1, min(120, int(idle_minutes)))
        if watch_processes is not None:
            cur["watch_processes"] = bool(watch_processes)
        self.db.set_kv("proactive_config", cur)
        return cur

    def touch_focused_chat(self, persona_id: str, session_id: str | None = None) -> None:
        self._focused_chat = {
            "persona_id": (persona_id or "age").strip(),
            "session_id": (session_id or "").strip(),
            "last_activity_ts": time.time(),
        }

    async def _proactive_pulse_loop(self) -> None:
        """
        Safe, strictly ACTIVE-CHAT-ONLY proactive pulse (OFF by default!).
        NEVER touches background chats and NEVER reloads an unloaded local LLM into VRAM.
        Only checks:
          1. Exited background dev-server/process started via `process_manager`
          2. Unfinished tasks in the single focused chat after `idle_minutes` of user inactivity
        """
        while True:
            try:
                await asyncio.sleep(20)
                cfg = self.get_proactive_config()
                if not cfg.get("enabled") or self._live_runs:
                    continue
                foc = self._focused_chat
                pid = foc.get("persona_id") or "age"
                sid = foc.get("session_id") or ""
                if pid != "age":
                    continue

                # 1. Check exited managed background processes
                if cfg.get("watch_processes"):
                    try:
                        from capabilities.coding_tools import _MANAGED_PROCS

                        for pname, info in list(_MANAGED_PROCS.items()):
                            proc = info.get("proc")
                            if proc and proc.poll() is not None and pname not in self._known_exited_procs:
                                self._known_exited_procs.add(pname)
                                rc = proc.returncode
                                await self.bus.publish(
                                    "proactive_nudge",
                                    {
                                        "id": f"pn_{uuid.uuid4().hex[:8]}",
                                        "kind": "process_exited",
                                        "persona_id": pid,
                                        "session_id": sid,
                                        "title": f"Background process '{pname}' exited (code {rc})",
                                        "message": f"Managed process `{pname}` finished with exit code {rc}. Want me to inspect its logs or restart it?",
                                        "suggested_prompt": f"Check logs of background process '{pname}' (exit code {rc}) and tell me what happened.",
                                    },
                                )
                    except Exception:
                        pass

                # 2. Gentle single check-in if active chat has unfinished tasks & idle >= idle_minutes
                idle_sec = time.time() - float(foc.get("last_activity_ts") or time.time())
                if idle_sec < float(cfg.get("idle_minutes", 8)) * 60.0:
                    continue
                scope = self.db.persona_scope(pid, sid or None)
                from capabilities.task_tools import get_session_tasks

                tasks = get_session_tasks(self.db, scope)
                open_tasks = [t for t in tasks if t.get("status") != "done"]
                if not open_tasks:
                    continue
                last_msgs = self.db.get_recent_messages(scope, limit=1)
                last_id = last_msgs[-1]["id"] if last_msgs else "empty"
                nudge_key = f"{scope}:{last_id}:{len(open_tasks)}"
                if nudge_key in self._proactive_nudged_keys:
                    continue
                self._proactive_nudged_keys.add(nudge_key)
                next_title = str(open_tasks[0].get("title") or "remaining steps")[:90]
                await self.bus.publish(
                    "proactive_nudge",
                    {
                        "id": f"pn_{uuid.uuid4().hex[:8]}",
                        "kind": "unfinished_tasks",
                        "persona_id": pid,
                        "session_id": sid,
                        "title": f"{len(open_tasks)} open task(s) in this chat",
                        "message": f"Next unfinished item: “{next_title}”. Would you like me to pick up from here?",
                        "suggested_prompt": "Continue with the remaining open tasks in our task list.",
                    },
                )
            except asyncio.CancelledError:
                break
            except Exception as exc_p:
                log.debug("Proactive pulse tick error: %s", exc_p)

    async def start_chat_run(
        self,
        *,
        persona: Any,
        text: str,
        session_id: str | None = None,
        req_id: str | None = None,
        effort: str = "medium",
        permission_mode: str = "auto",
        harness_mode: str | None = None,
        wants_voice: bool = False,
        tts_engine_override: str | None = None,
        lang_override: str | None = None,
        stt_lang: str | None = None,
        img_path: Path | None = None,
        img_paths: list[Path] | None = None,
        file_path: Path | None = None,
        file_paths: list[tuple[Path, str]] | None = None,
        file_name: str | None = None,
        sender_name: str | None = None,
        user_meta: dict[str, Any] | None = None,
    ) -> str | None:
        """
        Start one chat turn as a detached background run (live progress over the event bus, cancellable,
        survives page reloads). Used by the web UI and by agent-to-agent messages.
        Returns the run id, or None when the turn could not start (local GPU in standby).
        """
        p = persona
        await self.orchestrator.ensure_auto_model(p)
        req_id = req_id or secrets.token_hex(4)
        img_paths = img_paths or []
        file_paths = file_paths or []
        low_cmd = text.lower()
        eff_backend, eff_model = self.orchestrator._resolve_session_model(p, session_id)
        is_remote_chat = (eff_backend or "ollama").strip().lower() != "ollama"
        if not self.ai_powered_on and not is_remote_chat and low_cmd not in ("/clear", "/reset", "/compact", "/undo", "/geri", "/geri-al") and not low_cmd.startswith("/compact "):
            await self.bus.publish(
                "stream_done",
                {
                    "req_id": req_id,
                    "persona_id": p.id,
                    "session_id": session_id,
                    "text": "💤 **Local GPU/VRAM is in Standby (OFF)** — local Ollama models are unloaded from VRAM.\n\nTurn **Local GPU ON** to run local models, or switch this chat to a **Remote API** model (Claude, Gemini, OpenAI — remote APIs remain active even when Local VRAM is OFF).",
                    "attachment_url": None,
                    "kind": "text",
                    "audio_url": None,
                    "tts_engine": None,
                },
            )
            return None

        self._live_runs[req_id] = {
            "req_id": req_id,
            "persona_id": p.id,
            "session_id": session_id or "",
            "backend": eff_backend,
            "model": eff_model,
            "effort": effort,
            "is_remote": is_remote_chat,
            "started_at_ms": int(time.time() * 1000),
            "updated_at_ms": int(time.time() * 1000),
            "phase": "thinking" if effort in ("high", "extra", "max") else "working",
            "tokens": 0,
            "thinking": "",
            "steps": [],
            "streamed_text": "",
        }
        await self.bus.publish(
            "chat_run_started",
            {
                "req_id": req_id,
                "persona_id": p.id,
                "session_id": session_id or "",
                "model": eff_model,
                "backend": eff_backend,
                "phase": self._live_runs[req_id]["phase"],
                "started_at_ms": self._live_runs[req_id]["started_at_ms"],
                # A turn not typed in this UI (e.g. another agent's message): the UI shows the incoming message
                "incoming": (
                    {"content": text, "sender_name": sender_name or "", "meta": user_meta or {}} if user_meta else None
                ),
            },
        )

        async def _run_ws_chat(
            _p=p,
            _req_id=req_id,
            _text=text,
            _wants_voice=wants_voice,
            _tts_eng=tts_engine_override,
            _lang=lang_override,
            _stt_lang=stt_lang,
            _img=img_path,
            _imgs=img_paths,
            _file=file_path,
            _files=file_paths,
            _fname=file_name,
            _sid=session_id,
            _effort=effort,
            _perm=permission_mode,
            _harness=harness_mode,
            _is_remote=is_remote_chat,
            _sender=sender_name,
            _umeta=user_meta,
        ):
            async def _on_delta(chunk: str):
                run_ref = self._live_runs.get(_req_id)
                if run_ref is not None:
                    run_ref["streamed_text"] = (run_ref.get("streamed_text") or "") + chunk
                await self.bus.publish(
                    "stream_delta",
                    {"req_id": _req_id, "persona_id": _p.id, "session_id": _sid, "delta": chunk},
                )

            try:
                res = await self.orchestrator.chat_persona(
                    persona_id=_p.id,
                    user_text=_text,
                    channel="web",
                    image_path=_img,
                    image_paths=_imgs,
                    file_path=_file,
                    file_paths=_files,
                    file_name=_fname,
                    stream_callback=_on_delta,
                    language=_lang,
                    stt_lang=_stt_lang,
                    session_id=_sid,
                    effort=_effort,
                    permission_mode=_perm,
                    harness_mode=_harness,
                    sender_name=_sender,
                    user_meta=_umeta,
                )
                audio_url = None
                used_eng = None
                if _wants_voice and res.text and self.ai_powered_on:
                    chosen_eng = _tts_eng or _p.tts_engine
                    ap, used_eng = await self.tts.synthesize(
                        res.text, lang=_lang, engine=chosen_eng, voice=_p.tts_voice, output_format="mp3"
                    )
                    if ap:
                        audio_url = f"/api/media/audio/{ap.name}"
                att_url = None
                if res.attachment and res.attachment.exists():
                    from urllib.parse import quote as _url_quote
                    _dd = Path(settings.get("app.data_dir", "")).resolve()
                    _ap = res.attachment.resolve()
                    if str(_ap).startswith(str(_dd) + os.sep) and _ap.parent.name in ("images", "renders", "audio", "screenshots", "uploads"):
                        att_url = f"/api/media/{_ap.parent.name}/{_ap.name}"
                    else:
                        att_url = f"/api/media/preview?path={_url_quote(str(_ap))}"
                meta = res.meta or {}
                self._live_runs.pop(_req_id, None)
                marked_unread = False
                if _p.id == "age" and _sid:
                    foc = self._focused_chat or {}
                    is_focused_here = (foc.get("persona_id") == "age" and (foc.get("session_id") or "") == _sid)
                    if not is_focused_here:
                        try:
                            self.db.update_session(_sid, unread=True)
                            marked_unread = True
                        except Exception:
                            pass
                await self.bus.publish(
                    "stream_done",
                    {
                        "req_id": _req_id,
                        "persona_id": _p.id,
                        "session_id": _sid,
                        "text": res.text,
                        "attachment_url": att_url,
                        "kind": res.kind,
                        "audio_url": audio_url,
                        "tts_engine": used_eng,
                        "cleared": bool(meta.get("cleared")),
                        "compacted": bool(meta.get("compacted")),
                        "unread": marked_unread,
                        "message_id": meta.get("message_id"),
                        "user_message_id": meta.get("user_message_id"),
                        "created_at": meta.get("created_at"),
                        "tool_count": int(meta.get("tool_count") or 0),
                        "tools_summary": meta.get("tools_summary") or "",
                        "thinking": meta.get("thinking") or "",
                        "steps": meta.get("steps") or [],
                        "widgets": meta.get("widgets") or [],
                        "outputs": meta.get("outputs") or [],
                        "elapsed_s": meta.get("elapsed_s") or 0,
                        "context": self.orchestrator.get_context_stats(_p.id, _sid),
                    },
                )
            except asyncio.CancelledError:
                was_user_cancel = _req_id in self._user_cancelled_reqs
                self._user_cancelled_reqs.discard(_req_id)
                stop_msg = (
                    "⏹ **Stopped** — generation was cancelled by user."
                    if was_user_cancel
                    else "🛑 **Task stopped** — active generation was aborted and local GPU VRAM was unloaded."
                )
                try:
                    _scope = self.db.persona_scope(_p.id, _sid)
                    _partial = self.orchestrator.pop_partial_turn(_p.id, _sid)
                    _pmeta = {"cancelled": True}
                    if _partial.get("tool_digest"):
                        _pmeta["tool_digest"] = _partial["tool_digest"]
                        _pmeta["tools_summary"] = _partial.get("tools_summary", "")
                        _pmeta["steps"] = _partial.get("steps") or []
                    _stop_row = self.db.add_message(
                        scope=_scope,
                        channel="web",
                        sender_role="assistant",
                        sender_name=_p.name,
                        content=stop_msg,
                        meta=_pmeta,
                    )
                    if _partial.get("transcript"):
                        self.db.save_turn_transcript(_stop_row["id"], _scope, _partial["transcript"])
                except Exception:
                    pass
                self._live_runs.pop(_req_id, None)
                await self.bus.publish(
                    "stream_done",
                    {
                        "req_id": _req_id,
                        "persona_id": _p.id,
                        "session_id": _sid,
                        "text": stop_msg,
                        "cancelled": True,
                        "attachment_url": None,
                        "kind": "text",
                        "audio_url": None,
                        "tts_engine": None,
                    },
                )
            except Exception as exc_chat:
                log.exception("WS chat error for persona=%s: %s", _p.id, exc_chat)
                err_md = f"### ❌ Agent Error\n\n- **Reason:** `{exc_chat}`\n- Check the **Logs** panel on the right for full tool outputs."
                try:
                    _scope = self.db.persona_scope(_p.id, _sid)
                    _partial = self.orchestrator.pop_partial_turn(_p.id, _sid)
                    _emeta = {"error": True}
                    if _partial.get("tool_digest"):
                        _emeta["tool_digest"] = _partial["tool_digest"]
                        _emeta["tools_summary"] = _partial.get("tools_summary", "")
                        _emeta["steps"] = _partial.get("steps") or []
                    _err_row = self.db.add_message(
                        scope=_scope,
                        channel="web",
                        sender_role="assistant",
                        sender_name=_p.name,
                        content=err_md,
                        meta=_emeta,
                    )
                    if _partial.get("transcript"):
                        self.db.save_turn_transcript(_err_row["id"], _scope, _partial["transcript"])
                except Exception:
                    pass
                self._live_runs.pop(_req_id, None)
                err_unread = False
                if _p.id == "age" and _sid:
                    foc = self._focused_chat or {}
                    if not (foc.get("persona_id") == "age" and (foc.get("session_id") or "") == _sid):
                        try:
                            self.db.update_session(_sid, unread=True)
                            err_unread = True
                        except Exception:
                            pass
                await self.bus.publish(
                    "stream_done",
                    {
                        "req_id": _req_id,
                        "persona_id": _p.id,
                        "session_id": _sid,
                        "text": err_md,
                        "attachment_url": None,
                        "kind": "error",
                        "error": True,
                        "unread": err_unread,
                        "audio_url": None,
                        "tts_engine": None,
                    },
                )
            finally:
                self._live_runs.pop(_req_id, None)
                self._live_tasks.pop(_req_id, None)
                if _sid and self._agent_inbox.get(_sid):
                    asyncio.create_task(self._deliver_queued_agent_message(_sid))

        task = asyncio.create_task(_run_ws_chat())
        self._live_tasks[req_id] = task
        self.register_task(task, is_remote=is_remote_chat)
        return req_id

    # ── Agent-to-agent messaging (chats of the same project) ─────────────

    @staticmethod
    def _project_key(sess: dict[str, Any]) -> str:
        if sess.get("project_id"):
            return f"p:{sess['project_id']}"
        if sess.get("workspace_dir"):
            return f"w:{sess['workspace_dir']}"
        return ""

    def list_project_agents(self, sid: str) -> list[dict[str, Any]]:
        me = self.db.get_session(sid) or {}
        key = self._project_key(me)
        if not key or me.get("persona_id") != "age":
            return []
        out: list[dict[str, Any]] = []
        for s in self.db.list_sessions("age", limit=200, project_id=me.get("project_id") or None):
            if s.get("id") == sid or s.get("kind") == "side" or self._project_key(s) != key:
                continue
            out.append(
                {
                    "id": s["id"],
                    "title": s.get("title") or "Chat",
                    "busy": self._find_live_run("age", s["id"]) is not None,
                    "model": s.get("model") or "",
                }
            )
        return out

    async def deliver_agent_message(
        self, *, from_sid: str, to_sid: str, text: str, chain_id: str, hop: int, tainted: bool = False
    ) -> dict[str, Any]:
        src = self.db.get_session(from_sid) or {}
        dst = self.db.get_session(to_sid) or {}
        if not dst or dst.get("persona_id") != "age" or dst.get("kind") == "side":
            return {"ok": False, "error": f"no agent chat with session_id {to_sid}"}
        key = self._project_key(src)
        if not key or key != self._project_key(dst):
            return {"ok": False, "error": "that chat belongs to another project (agents can only message chats in their own project)"}
        msg = {
            "text": text,
            "meta": {
                "agent_message": {
                    "from_session": from_sid,
                    "from_title": src.get("title") or "Chat",
                    "chain_id": chain_id,
                    "hop": int(hop),
                    **({"tainted": True} if tainted else {}),
                }
            },
            "sender_name": f"🤖 {src.get('title') or 'Agent'}",
        }
        info = {"ok": True, "to_title": dst.get("title") or "Chat"}
        if self._find_live_run("age", to_sid) is not None or self._agent_inbox.get(to_sid):
            box = self._agent_inbox.setdefault(to_sid, [])
            if len(box) >= 20:
                return {"ok": False, "error": "that agent has too many unread agent messages"}
            box.append(msg)
            return {**info, "status": "queued"}
        started = await self._start_agent_turn(to_sid, dst, msg)
        if not started:
            return {"ok": False, "error": "that chat uses a local model and the local GPU is in standby (OFF)"}
        return {**info, "status": "started"}

    async def _start_agent_turn(self, to_sid: str, dst: dict[str, Any], msg: dict[str, Any]) -> str | None:
        return await self.start_chat_run(
            persona=self.personas.get("age"),
            text=msg["text"],
            session_id=to_sid,
            effort=str(dst.get("effort") or "medium"),
            permission_mode=str(dst.get("permission_mode") or "auto"),
            harness_mode=str(dst.get("harness_mode") or "auto"),
            sender_name=msg["sender_name"],
            user_meta=msg["meta"],
        )

    async def _deliver_queued_agent_message(self, to_sid: str) -> None:
        await asyncio.sleep(0.3)
        if self._find_live_run("age", to_sid) is not None:
            return
        box = self._agent_inbox.get(to_sid) or []
        if not box:
            return
        msg = box.pop(0)
        if not box:
            self._agent_inbox.pop(to_sid, None)
        dst = self.db.get_session(to_sid)
        if not dst:
            self._agent_inbox.pop(to_sid, None)
            return
        try:
            await self._start_agent_turn(to_sid, dst, msg)
        except Exception as exc:
            log.warning("Queued agent message for %s could not start: %s", to_sid, exc)

    def _find_live_run(self, persona_id: str, session_id: str | None) -> dict[str, Any] | None:
        sid_n = (session_id or "").strip() or "default"
        for run in self._live_runs.values():
            if run.get("persona_id") == persona_id:
                rsid = (run.get("session_id") or "").strip() or "default"
                if persona_id != "age" or rsid == sid_n or sid_n == "default":
                    return run
        return None

    async def _mirror_bus_progress(self, evt: dict[str, Any]) -> None:
        d = evt.get("data") or {}
        run = self._find_live_run(str(d.get("persona_id") or ""), d.get("session_id"))
        if not run:
            return
        if d.get("phase"):
            run["phase"] = str(d["phase"])
        if d.get("tokens"):
            run["tokens"] = int(d["tokens"])
        if d.get("thinking"):
            run["thinking"] = str(d["thinking"])[:4800]
        if d.get("model"):
            run["model"] = str(d["model"])
        if d.get("effort"):
            run["effort"] = str(d["effort"])
        run["updated_at_ms"] = int(time.time() * 1000)

    async def _mirror_bus_tool(self, evt: dict[str, Any]) -> None:
        d = evt.get("data") or {}
        run = self._find_live_run(str(d.get("persona_id") or ""), d.get("session_id"))
        if not run:
            return
        entry = {
            "step": d.get("step") or "",
            "tool": str(d.get("tool") or "tool"),
            "args": d.get("args") if isinstance(d.get("args"), dict) else None,
            "status": str(d.get("status") or "running"),
            "preview": str(d.get("preview") or "")[:300],
        }
        steps: list[dict[str, Any]] = run.setdefault("steps", [])
        if entry["status"] != "running":
            for i in range(len(steps) - 1, -1, -1):
                if steps[i].get("status") == "running" and steps[i].get("tool") == entry["tool"]:
                    steps[i] = entry
                    run["updated_at_ms"] = int(time.time() * 1000)
                    return
        steps.append(entry)
        if len(steps) > 40:
            del steps[:-40]
        run["updated_at_ms"] = int(time.time() * 1000)

    def is_session_remote(self, persona_id: str, session_id: str | None = None) -> bool:
        try:
            p = self.personas.get(persona_id)
            eff_backend, _ = self.orchestrator._resolve_session_model(p, session_id)
            return (eff_backend or "ollama").strip().lower() != "ollama"
        except Exception:
            return False

    def register_task(self, task: asyncio.Task, *, is_remote: bool = False) -> None:
        self._active_tasks.add(task)
        self._task_is_remote[task] = bool(is_remote)

        def _cleanup(t: asyncio.Task) -> None:
            self._active_tasks.discard(t)
            self._task_is_remote.pop(t, None)

        task.add_done_callback(_cleanup)

    def cancel_all_tasks(self, *, include_remote: bool = True) -> int:
        count = 0
        for t in list(self._active_tasks):
            if t.done():
                continue
            if not include_remote and self._task_is_remote.get(t, False):
                continue
            t.cancel()
            count += 1
        return count

    async def set_ai_power(self, enabled: bool, *, include_remote: bool = False) -> dict[str, Any]:
        """
        Toggle LOCAL GPU/VRAM AI stack ON or OFF (Standby):
          - OFF: cancels ONLY local VRAM tasks (NEVER disturbs Remote API models like Claude/Gemini/OpenAI!)
                 and evicts ALL Ollama, local TTS, local STT & ComfyUI models from GPU VRAM.
          - ON:  resets kill-switch and re-enables local GPU/VRAM models on demand.
        """
        if not enabled:
            self.ai_powered_on = False
            cancelled = self.cancel_all_tasks(include_remote=include_remote)
            evict = await self.vram.evict_all_vram(tts=self.tts, stt=self.stt)
            payload = {
                "powered_on": False,
                "local_vram_only": not include_remote,
                "cancelled_tasks": cancelled,
                **evict,
            }
        else:
            reset_kill_switch()
            self.ai_powered_on = True
            payload = {
                "powered_on": True,
                "local_vram_only": True,
                "cancelled_tasks": 0,
                "gpu_after": self.vram.get_gpu_stats(),
            }
        await self.bus.publish("system_power", payload)
        await self.bus.publish("kill_switch", {"active": is_kill_switch_active()})
        return payload

    async def startup(self) -> None:
        from capabilities.browser_controller import browser_ctrl
        from capabilities.interaction_tools import interaction_broker
        from capabilities.secret_vault import secret_vault

        browser_ctrl.attach_bus(self.bus)
        secret_vault.attach(db=self.db, bus=self.bus)
        interaction_broker.attach_bus(self.bus)
        # Auto-detect installed local Ollama models on startup so fresh GitHub clones work out of the box!
        try:
            synced = await self.llm_factory.auto_sync_installed_ollama_models(self.personas, self.vram)
            if synced:
                log.info("Auto-synced personas to installed local Ollama models: %s", synced)
        except Exception as exc_ol:
            log.debug("Ollama auto-sync skipped: %s", exc_ol)
        # Keep 100% GPU free for local LLM (0.4s mode switches, zero CPU spillover!).
        # Heavy GPU TTS coordinates cleanly via VRAMOrchestrator on demand.
        await self.mcp.start_all()
        self.profiler.start(interval_seconds=45)
        self._proactive_task = asyncio.create_task(self._proactive_pulse_loop())
        if self.start_channels:
            await self.channels.start_all()
        browser_ctrl.start_idle_watchdog()
        from capabilities.agent_messaging import set_runtime as _set_agent_msg_runtime

        _set_agent_msg_runtime(self)
        if self.main_daemon and settings.get("update.auto_check", True):
            self._update_task = asyncio.create_task(self._update_check_loop())
        if self.main_daemon:
            self._cli_warmup_task = asyncio.create_task(self.llm_factory.warmup_cli_harnesses())
        # Scheduled tasks run only in the main app (never in tests or helper runtimes)
        if self.main_daemon and settings.get("scheduler.enabled", True):
            self.scheduler.start()
        # Old checkpoints are forgotten after `checkpoints.keep_days`
        try:
            keep = float(settings.get("checkpoints.keep_days", 30) or 30)
            self.db.prune_checkpoints(time.time() - keep * 86400)
        except Exception as exc_cp:
            log.debug("Checkpoint pruning skipped: %s", exc_cp)
        if self.main_daemon:
            try:
                from core.lifecycle import write_daemon_files

                self.control_token = write_daemon_files(self.port)
            except Exception as exc_pf:
                log.warning("Could not write daemon PID/control files: %s", exc_pf)
        log.info("Blob Assistant runtime started (db=%s)", self.db.db_path)

    async def _update_check_loop(self) -> None:
        """Check for a new version shortly after start and then every 3 hours, so a release made while the app is
        open shows up in it (the Update button and a one-time notice); 8 small GitHub requests a day."""
        from core.updater import check

        await asyncio.sleep(20)
        while True:
            try:
                res = await check(force=True)
                if res.get("update_available"):
                    await self.bus.publish("update_available", res)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.debug("Update check failed: %s", exc)
            await asyncio.sleep(3 * 3600)

    async def shutdown_everything(self, *, close_apps: bool = True) -> dict[str, Any]:
        """
        Close everything the assistant itself started: running chats, the agent browser, background
        processes, ComfyUI, programs the agent opened (Blender etc., when `close_apps`), and unload all
        local models from VRAM. Used by the UI 'Shut down' button, the dock launcher and SIGTERM.
        """
        if self._full_cleanup is not None:
            return self._full_cleanup
        from capabilities.browser_controller import browser_ctrl
        from capabilities.code_tools import stop_all_background_processes
        from core.lifecycle import terminate_tracked

        summary: dict[str, Any] = {"close_apps": bool(close_apps)}
        summary["cancelled_tasks"] = self.cancel_all_tasks(include_remote=True)
        try:
            await browser_ctrl.stop_idle_watchdog()
            summary["browser_closed"] = browser_ctrl.is_open()
            if browser_ctrl.is_open():
                await browser_ctrl.close()
        except Exception as exc:
            log.warning("Browser close during shutdown: %s", exc)
        try:
            summary["background_processes"] = await asyncio.to_thread(stop_all_background_processes)
        except Exception as exc:
            log.warning("Background process stop during shutdown: %s", exc)
            summary["background_processes"] = []
        summary["closed_programs"] = []
        summary["unloaded_models"] = []
        # Machine-wide parts (shared registry of launched programs, Ollama VRAM) belong to the real daemon
        # only — test/eval runtimes in other processes must never close the user's programs or models.
        if self.main_daemon:
            kinds = {"process", "service"} | ({"app"} if close_apps else set())
            try:
                summary["closed_programs"] = await asyncio.to_thread(terminate_tracked, kinds)
            except Exception as exc:
                log.warning("Tracked program stop during shutdown: %s", exc)
            try:
                shutdown_comfy()
            except Exception:
                pass
            try:
                evict = await self.vram.evict_all_vram(tts=self.tts, stt=self.stt)
                summary["unloaded_models"] = evict.get("unloaded_ollama") or []
            except Exception as exc:
                log.warning("VRAM evict during shutdown: %s", exc)
        self._full_cleanup = summary
        log.info("Full shutdown cleanup: %s", summary)
        return summary

    def shutdown_preview(self) -> dict[str, Any]:
        """What a full shutdown would close (shown in the UI before confirming)."""
        from capabilities.browser_controller import browser_ctrl
        from capabilities.code_tools import _BG_PROCS
        from core.lifecycle import list_alive

        apps = [{"label": e.get("label"), "pid": e.get("pid")} for e in list_alive({"app"})]
        services = [{"label": e.get("label"), "pid": e.get("pid")} for e in list_alive({"service"})]
        bg = [
            {"label": f"{k}: {str(v.get('command') or '')[:60]}", "pid": v.get("pid")}
            for k, v in _BG_PROCS.items()
            if v.get("proc") is not None and v["proc"].poll() is None
        ]
        loaded: list[str] = []
        try:
            import httpx as _hx

            r = _hx.get(f"{settings.get('llm.ollama_url', 'http://127.0.0.1:11434').rstrip('/')}/api/ps", timeout=2.0)
            loaded = [m.get("name", "") for m in (r.json().get("models") or [])]
        except Exception:
            pass
        return {
            "running_tasks": sum(1 for t in self._active_tasks if not t.done()),
            "browser_open": browser_ctrl.is_open(),
            "background_processes": bg,
            "services": services,
            "apps": apps,
            "loaded_models": loaded,
        }

    async def shutdown(self) -> None:
        from capabilities.browser_controller import browser_ctrl

        if self.main_daemon:
            try:
                await self.shutdown_everything(close_apps=bool(settings.get("app.shutdown_closes_apps", True)))
            except Exception as exc:
                log.warning("Full cleanup failed during shutdown: %s", exc)
        if self._proactive_task and not self._proactive_task.done():
            self._proactive_task.cancel()
        if self._update_task and not self._update_task.done():
            self._update_task.cancel()
        if self._cli_warmup_task and not self._cli_warmup_task.done():
            self._cli_warmup_task.cancel()
        try:
            await self.scheduler.stop()
        except Exception:
            pass
        for step in (
            self.profiler.stop,
            self.channels.stop_all,
            self.mcp.stop_all,
            browser_ctrl.close,
            self.tts.close,
            self.llm_factory.close,
        ):
            try:
                await step()
            except Exception as exc:
                log.warning("Shutdown step %s failed: %s", getattr(step, "__qualname__", step), exc)
        shutdown_comfy()
        self.db.close()
        wd = getattr(self, "_shutdown_watchdog", None)
        if wd is not None:
            try:
                wd.cancel()
            except Exception:
                pass
            self._shutdown_watchdog = None
        if self.main_daemon:
            try:
                from core.lifecycle import remove_daemon_files

                remove_daemon_files()
            except Exception:
                pass
        log.info("Blob Assistant runtime shut down cleanly")


# ── Pydantic Request Schemas ───────────────────────────────────────


class AuthPayload(BaseModel):
    password: str
    pin: str = ""


class PinPayload(BaseModel):
    pin: str


class ShutdownPayload(BaseModel):
    close_apps: bool = True
    # True when the launcher restarts the assistant right away (update, "Restart"): open windows wait and reload
    restart: bool = False


class ChatPayload(BaseModel):
    text: str = ""
    wants_voice: bool = False
    tts_engine: str | None = None
    image_path: str | None = None
    image_paths: list[str] = Field(default_factory=list)
    file_path: str | None = None
    file_paths: list[dict[str, str]] = Field(default_factory=list)
    file_name: str | None = None
    lang: str | None = None
    stt_lang: str | None = None
    session_id: str | None = None
    effort: str = "medium"
    permission_mode: str = "auto"
    harness_mode: str | None = None


class SessionCreatePayload(BaseModel):
    title: str = "New Chat"
    workspace_dir: str = ""
    project_id: str = ""
    use_last_workspace: bool = False
    standalone: bool = False
    model: str = ""
    backend: str = ""
    effort: str = "medium"
    permission_mode: str = "auto"
    harness_mode: str = "auto"


class SessionPatchPayload(BaseModel):
    title: str | None = None
    workspace_dir: str | None = None
    project_id: str | None = None
    pinned: bool | None = None
    archived: bool | None = None
    unread: bool | None = None
    model: str | None = None
    backend: str | None = None
    effort: str | None = None
    permission_mode: str | None = None
    harness_mode: str | None = None


class InteractionAnswerPayload(BaseModel):
    id: str
    choice: str = ""
    custom_text: str = ""
    skipped: bool = False


class InteractionWatcherPayload(BaseModel):
    id: str
    action: str = "continue"  # continue | cancel


class ProactiveConfigPayload(BaseModel):
    enabled: bool | None = None
    idle_minutes: int | None = None
    watch_processes: bool | None = None


class FsMkdirPayload(BaseModel):
    parent: str
    name: str


class SessionForkPayload(BaseModel):
    title: str | None = None


class CompactPayload(BaseModel):
    session_id: str | None = None
    focus: str = ""


class LocalEnterPayload(BaseModel):
    disable_lock: bool = True


class LockModePayload(BaseModel):
    enabled: bool


class SignalConnectPayload(BaseModel):
    account: str


class MCPServerPayload(BaseModel):
    enabled: bool | None = None
    groups: list[str] | None = None
    rotate: bool = False


class ContactGroupPayload(BaseModel):
    name: str | None = None
    add: list[str] | None = None
    remove: list[str] | None = None


class BulkContactsPayload(BaseModel):
    ids: list[str] = []
    mode: str | None = None
    text: str | None = None


class TimedMessagePayload(BaseModel):
    ids: list[str] = []
    text: str = ""
    schedule: str = ""
    name: str | None = None
    mode: str = "static"  # "static" (exact text) | "ai" (local Assistant generates each time)
    msg_format: str = "auto"  # "auto" | "news" | "weather" | "market" | "reminder" | "summary" | "casual"
    allow_stop: bool | None = None  # default: True for AI mode, False for static word-for-word


class SchedulePayload(BaseModel):
    name: str | None = None
    prompt: str | None = None
    schedule: str | None = None
    persona_id: str | None = None
    deliver: str | None = None
    workspace_dir: str | None = None
    enabled: bool | None = None
    mode: str | None = None  # optional for contact timed messages: "static" | "ai"
    msg_format: str | None = None
    allow_stop: bool | None = None


class SafetyPayload(BaseModel):
    sandbox_mode: str | None = None
    sandbox_network: bool | None = None
    checkpoints: bool | None = None
    outbound_guard: bool | None = None
    remote_screen_with_contacts: bool | None = None


class TerminalExecPayload(BaseModel):
    command: str
    cwd: str = ""
    session_id: str | None = None


class BrowserNavigatePayload(BaseModel):
    url: str


class BrowserActionPayload(BaseModel):
    action: str  # back | forward | reload | scroll | click_xy | click_ref | type | key | resize | new_tab | switch_tab | close_tab | toggle_mute | set_mute | close
    x: float | None = None
    y: float | None = None
    width: int | None = None
    height: int | None = None
    tab_id: str = ""
    url: str = ""
    ref: int | None = None
    text: str = ""
    key: str = ""
    direction: str = "down"
    amount: int = 500
    muted: bool | None = None
    gpu_enabled: bool | None = None
    press_enter: bool = True


class SecretResolvePayload(BaseModel):
    value: str = ""
    cancelled: bool = False
    persist: bool = False


class ProjectCreatePayload(BaseModel):
    name: str = ""
    workspace_dir: str = ""
    description: str = ""
    create_initial_session: bool = True
    model: str = ""
    backend: str = ""
    effort: str = ""
    permission_mode: str = ""
    harness_mode: str = ""


class ProjectPatchPayload(BaseModel):
    name: str | None = None
    workspace_dir: str | None = None
    description: str | None = None
    pinned: bool | None = None
    archived: bool | None = None


class ProjectOpenInPayload(BaseModel):
    target: str = "file_manager"  # file_manager | vscode


class MediaReattachPayload(BaseModel):
    url: str = ""
    path: str = ""
    filename: str = ""
    source_project: str = ""


class ProviderKeyPayload(BaseModel):
    api_key: str = ""
    base_url: str | None = None


class CliConfigPayload(BaseModel):
    exe: str = ""


class SubscriptionPastePayload(BaseModel):
    redirect: str = ""


class SubscriptionLoginPayload(BaseModel):
    fresh: bool = False  # True: sign in with a different account (new registration)


class ProjectMemoryPayload(BaseModel):
    content: str


class PowerPayload(BaseModel):
    enabled: bool


class PersonaPatch(BaseModel):
    name: str | None = None
    emoji: str | None = None
    accent_color: str | None = None
    pin_protected: bool | None = None
    backend: str | None = None
    model: str | None = None
    temperature: float | None = None
    max_tool_calls: int | None = None
    tts_engine: str | None = None
    tts_voice: str | None = None
    tool_groups: list[str] | None = None
    system_prompt: str | None = None


class ContactModePatch(BaseModel):
    mode: str
    duration_minutes: int | None = None


class ContactCreatePayload(BaseModel):
    name: str
    channel: str = "signal"
    external_id: str
    reply_mode: str = "off"


class ContactUpdatePayload(BaseModel):
    name: str | None = None
    notes: str | None = None
    lang: str | None = None
    profile: dict[str, Any] | None = None
    owner_style: dict[str, Any] | None = None


class ContactSendPayload(BaseModel):
    text: str
    channel: str = ""


class DraftActionPayload(BaseModel):
    edited_text: str | None = None


class ApprovalActionPayload(BaseModel):
    approved: bool


class FactCreatePayload(BaseModel):
    content: str
    category: str = "note"
    pinned: bool = False


class TTSPayload(BaseModel):
    text: str
    lang: str | None = None
    engine: str = "auto"
    voice: str | None = None


class BenchmarkPayload(BaseModel):
    text: str | None = None
    lang: str = "tr"


# ── FastAPI Builder ────────────────────────────────────────────────


def create_app(runtime: AssistantRuntime | None = None) -> FastAPI:
    rt = runtime or AssistantRuntime()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await rt.startup()
        try:
            yield
        finally:
            await rt.shutdown()

    app = FastAPI(title="Blob Assistant", version=__version__, lifespan=lifespan)
    app.state.rt = rt
    from core.security import SECURITY_HEADERS, OriginGuardMiddleware

    # Blocks cross-site WebSocket hijacking, CSRF and DNS rebinding (see core/security.py)
    app.add_middleware(OriginGuardMiddleware)

    @app.middleware("http")
    async def _no_stale_static_cache(request: Request, call_next):
        response = await call_next(request)
        for hk, hv in SECURITY_HEADERS.items():
            response.headers.setdefault(hk, hv)
        p = request.url.path
        if p == "/" or p.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
            response.headers["Pragma"] = "no-cache"
        return response

    def _is_localhost(host: str | None, headers: Any = None) -> bool:
        """A local desktop user: loopback peer AND not forwarded by a reverse proxy (Tailscale serve, nginx…)."""
        if (host or "") not in ("127.0.0.1", "::1", "localhost"):
            return False
        if headers is not None:
            from core.security import is_proxied

            if is_proxied({str(k).lower(): str(v) for k, v in headers.items()}):
                return False
        return True

    def _require_auth(
        request: Request,
        session_cookie: str | None = Cookie(default=None, alias=SESSION_COOKIE),
    ) -> dict[str, Any]:
        if not settings.get("security.require_auth", True):
            return {"pin": True}
        token = session_cookie
        auth_hdr = request.headers.get("Authorization", "")
        if not token and auth_hdr.startswith("Bearer "):
            token = auth_hdr[7:].strip()
        session = rt.auth.verify_token(token)
        if session:
            return session
        if _is_localhost(request.client.host if request.client else "", request.headers) and bool(rt.db.get_kv("auth_local_bypass", False)):
            return {"pin": not rt.auth.has_pin(), "local": True}
        raise HTTPException(status_code=401, detail="Oturum açmanız gerekiyor.")

    def _check_persona_pin(pid: str, session: dict[str, Any]) -> None:
        p = rt.personas.get(pid)
        if p.pin_protected and rt.auth.has_pin() and not session.get("pin"):
            raise HTTPException(status_code=403, detail="PIN_REQUIRED")

    # ── Auth Endpoints ─────────────────────────────────────────────

    @app.get("/api/auth/status")
    async def auth_status(
        request: Request,
        session_cookie: str | None = Cookie(default=None, alias=SESSION_COOKIE),
    ):
        token = session_cookie
        hdr = request.headers.get("Authorization", "")
        if not token and hdr.startswith("Bearer "):
            token = hdr[7:].strip()
        sess = rt.auth.verify_token(token)
        is_local = _is_localhost(request.client.host if request.client else "", request.headers)
        local_bypass = bool(rt.db.get_kv("auth_local_bypass", False))
        authed = bool(sess) or (not settings.get("security.require_auth", True)) or (is_local and local_bypass)
        return {
            "require_auth": bool(settings.get("security.require_auth", True)),
            "needs_setup": not rt.auth.has_password(),
            "authenticated": authed,
            "is_localhost": is_local,
            "local_bypass_enabled": local_bypass,
            "pin_enabled": rt.auth.has_pin(),
            "pin_unlocked": bool((sess or {}).get("pin")) or not rt.auth.has_pin(),
            "owner_name": settings.get("app.owner_name", "User"),
        }

    @app.post("/api/auth/local-enter")
    async def auth_local_enter(request: Request, payload: LocalEnterPayload = LocalEnterPayload()):
        """Instant passwordless return on localhost (127.0.0.1) so desktop owner never gets locked out."""
        if not _is_localhost(request.client.host if request.client else "", request.headers):
            raise HTTPException(status_code=403, detail="Local quick-enter is restricted to localhost (127.0.0.1).")
        if payload.disable_lock:
            rt.db.set_kv("auth_local_bypass", True)
        pin_ok = not rt.auth.has_pin()
        token = rt.auth.issue_token(pin_unlocked=pin_ok)
        resp = JSONResponse({"ok": True, "token": token, "pin_unlocked": pin_ok, "local_bypass_enabled": bool(rt.db.get_kv("auth_local_bypass", False))})
        resp.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="lax", max_age=7 * 86400)
        return resp

    @app.post("/api/auth/lock-mode")
    async def auth_lock_mode(payload: LockModePayload, _sess=Depends(_require_auth)):
        """Toggle password login lock for localhost (True = require password, False = auto-enter on 127.0.0.1)."""
        rt.db.set_kv("auth_local_bypass", not bool(payload.enabled))
        return {"ok": True, "password_lock_enabled": bool(payload.enabled), "local_bypass_enabled": not bool(payload.enabled)}

    @app.post("/api/auth/setup")
    async def auth_setup(payload: AuthPayload):
        if rt.auth.has_password():
            raise HTTPException(status_code=400, detail="Şifre zaten tanımlı.")
        rt.auth.set_password(payload.password)
        if payload.pin:
            rt.auth.set_pin(payload.pin)
        token = rt.auth.issue_token(pin_unlocked=True)
        resp = JSONResponse({"ok": True, "token": token})
        resp.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="lax", max_age=7 * 86400)
        return resp

    # Brute-force protection for password/PIN: 5 failures per client within 10 minutes → locked out
    _auth_failures: dict[str, list[float]] = {}

    def _auth_throttle_check(request: Request, kind: str) -> str:
        key = f"{kind}:{request.client.host if request.client else '?'}"
        now = time.time()
        recent = [t for t in _auth_failures.get(key, []) if now - t < 600]
        _auth_failures[key] = recent
        if len(recent) >= 5:
            wait_s = int(600 - (now - recent[0])) + 1
            raise HTTPException(status_code=429, detail=f"Too many failed attempts. Try again in {wait_s} s.")
        return key

    def _auth_failed(key: str) -> None:
        _auth_failures.setdefault(key, []).append(time.time())

    @app.post("/api/auth/login")
    async def auth_login(payload: AuthPayload, request: Request):
        th_key = _auth_throttle_check(request, "login")
        if not rt.auth.verify_password(payload.password):
            _auth_failed(th_key)
            raise HTTPException(status_code=401, detail="Hatalı şifre.")
        _auth_failures.pop(th_key, None)
        pin_ok = (not rt.auth.has_pin()) or (bool(payload.pin) and rt.auth.verify_pin(payload.pin))
        token = rt.auth.issue_token(pin_unlocked=pin_ok)
        resp = JSONResponse({"ok": True, "token": token, "pin_unlocked": pin_ok})
        resp.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="lax", max_age=7 * 86400)
        return resp

    @app.post("/api/auth/logout")
    async def auth_logout():
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(SESSION_COOKIE)
        return resp

    @app.post("/api/auth/pin/verify")
    async def auth_pin_verify(payload: PinPayload, request: Request, _sess=Depends(_require_auth)):
        th_key = _auth_throttle_check(request, "pin")
        if not rt.auth.verify_pin(payload.pin):
            _auth_failed(th_key)
            raise HTTPException(status_code=403, detail="Hatalı PIN.")
        _auth_failures.pop(th_key, None)
        token = rt.auth.issue_token(pin_unlocked=True)
        resp = JSONResponse({"ok": True, "token": token, "pin_unlocked": True})
        resp.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="lax", max_age=7 * 86400)
        return resp

    @app.post("/api/auth/pin/set")
    async def auth_pin_set(payload: PinPayload, _sess=Depends(_require_auth)):
        rt.auth.set_pin(payload.pin.strip())
        token = rt.auth.issue_token(pin_unlocked=True)
        resp = JSONResponse({"ok": True, "pin_enabled": rt.auth.has_pin(), "token": token, "pin_unlocked": True})
        resp.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="lax", max_age=7 * 86400)
        return resp

    # ── System, VRAM & Models ──────────────────────────────────────

    @app.get("/api/system/status")
    async def system_status(_sess=Depends(_require_auth)):
        from capabilities.blender_bridge import is_blender_bridge_listening

        models = await rt.llm_factory.list_all_models()
        loaded = await rt.vram.list_loaded_ollama_models()
        tts_engines = await rt.tts.probe_engines()
        return {
            "owner_name": settings.get("app.owner_name", "User"),
            "gpu": rt.vram.get_gpu_stats(),
            "loaded_models": [m.get("name") for m in loaded],
            "available_models": models,
            "channels": rt.channels.statuses(),
            "memory": rt.db.get_stats(),
            "stt": rt.stt.status(),
            "tts_engines": tts_engines,
            "blender_mcp_connected": is_blender_bridge_listening(),
            "tools_count": len(registry.list_tools()),
            "tool_groups": sorted({t.group for t in registry.list_tools()}),
            "kill_switch_active": is_kill_switch_active(),
            "ai_powered_on": rt.ai_powered_on,
            "active_tasks": len(rt._active_tasks),
            "pending_approvals": rt.orchestrator.approvals.list_pending(),
        }

    @app.get("/api/system/gpu")
    async def api_system_gpu(_sess=Depends(_require_auth)):
        """Ultra-lightweight real-time GPU VRAM & loaded Ollama model telemetry (polled every ~4s)."""
        gpu = await asyncio.to_thread(rt.vram.get_gpu_stats)
        loaded = await rt.vram.list_loaded_ollama_models()
        loaded_info = [
            {
                "name": m.get("name") or m.get("model") or "",
                "vram_gb": round(float(m.get("size_vram") or 0) / (1024 ** 3), 1),
                "size_gb": round(float(m.get("size") or 0) / (1024 ** 3), 1),
            }
            for m in loaded
            if isinstance(m, dict)
        ]
        return {
            "gpu": gpu,
            "loaded_models": [x["name"] for x in loaded_info if x["name"]],
            "loaded_details": loaded_info,
            "ai_powered_on": rt.ai_powered_on,
        }

    @app.get("/api/tools/status")
    async def api_tools_status(persona_id: str = "age", _sess=Depends(_require_auth)):
        """Live status of MCP bridges, desktop integrations, playbooks, and registered tools."""
        import socket as _sock
        from capabilities.blender_bridge import is_blender_bridge_listening
        from capabilities.browser_controller import browser_ctrl
        from capabilities.window_placement import _detect_dbus_backend, get_monitors
        from core.playbooks import load_all_playbooks

        blender_ok = is_blender_bridge_listening()
        br_state = browser_ctrl.get_cached_state()
        wp_be = await asyncio.to_thread(_detect_dbus_backend)
        wp_mons = await asyncio.to_thread(get_monitors) if wp_be else []

        def _probe_tcp(port: int) -> bool:
            try:
                with _sock.create_connection(("127.0.0.1", port), timeout=0.15):
                    return True
            except OSError:
                return False

        def _probe_unix(path_s: str) -> bool:
            if not os.path.exists(path_s):
                return False
            try:
                with _sock.socket(_sock.AF_UNIX, _sock.SOCK_STREAM) as s:
                    s.settimeout(0.15)
                    s.connect(path_s)
                return True
            except OSError:
                return False

        comfy_ok = _probe_tcp(8188)
        wp_mode = str(settings.get("capabilities.window_placement", "auto") or "auto")

        bridges = [
            {
                "id": "blender_mcp",
                "name": "Blender MCP",
                "endpoint": "localhost:9876",
                "connected": bool(blender_ok),
                "status_text": "Connected" if blender_ok else "Standby",
                "detail": "Live bpy API bridge",
            },
            {
                "id": "playwright_browser",
                "name": "Autonomous Chrome",
                "endpoint": "GPU Vulkan" if br_state.get("gpu_enabled") else "Software WebGL2",
                "connected": bool(br_state.get("open")),
                "status_text": f"Open · {len(br_state.get('tabs') or [])} tab(s)" if br_state.get("open") else "Standby",
                "detail": br_state.get("url") or "Playwright multi-tab live browser",
            },
            {
                "id": "window_placement",
                "name": "Window Placement",
                "endpoint": wp_be[0] if wp_be else "Unavailable",
                "connected": bool(wp_be) and wp_mode != "off",
                "status_text": (f"Active · {len(wp_mons)} monitor(s)" if wp_be else "Offline") if wp_mode != "off" else "Disabled",
                "detail": "Auto-places apps away from browser focus (K1-K8)",
            },
            {
                "id": "comfyui",
                "name": "ComfyUI Studio",
                "endpoint": "127.0.0.1:8188",
                "connected": bool(comfy_ok),
                "status_text": "Connected" if comfy_ok else "Standby",
                "detail": "Local image generation server",
            },
        ]

        # Tools grouped by category
        allowed_groups: set[str] | None = None
        try:
            p_cfg = rt.personas.get(persona_id)
            allowed_groups = set(p_cfg.tool_groups or [])
        except Exception:
            pass
        all_specs = registry.list_tools()
        groups_map: dict[str, list[dict[str, Any]]] = {}
        for sp in all_specs:
            enabled = (allowed_groups is None) or (sp.group in allowed_groups)
            groups_map.setdefault(sp.group, []).append(
                {
                    "name": sp.name,
                    "description": (sp.description or "")[:140],
                    "risk": sp.risk,
                    "enabled": enabled,
                }
            )
        groups_out = [
            {"group": g, "count": len(items), "enabled": any(i["enabled"] for i in items), "tools": sorted(items, key=lambda x: x["name"])}
            for g, items in sorted(groups_map.items())
        ]
        pbs = [
            {"app": k, "title": v.get("title") or k, "preferred_method": v.get("preferred_method") or ""}
            for k, v in load_all_playbooks().items()
        ]
        return {
            "bridges": bridges,
            "connected_count": sum(1 for b in bridges if b["connected"]),
            "total_tools": len(all_specs),
            "groups": groups_out,
            "playbooks": pbs,
        }

    @app.post("/api/system/power")
    async def api_system_power(payload: PowerPayload, _sess=Depends(_require_auth)):
        return await rt.set_ai_power(bool(payload.enabled))

    def _require_auth_or_control(
        request: Request,
        session_cookie: str | None = Cookie(default=None, alias=SESSION_COOKIE),
    ) -> dict[str, Any]:
        """UI session, or the private control token used by the dock launcher (scripts/my_assistant_ctl.py)."""
        ctl = request.headers.get("X-Control-Token", "")
        if ctl and rt.control_token and hmac.compare_digest(ctl, rt.control_token):
            return {"control": True}
        return _require_auth(request, session_cookie)

    # ── Add-ons: optional components & local models (installed only when the user asks) ──

    @app.get("/api/addons")
    async def api_addons(_sess=Depends(_require_auth)):
        from core import components, local_models

        mem_gb, mem_src = local_models.usable_memory_gb(rt.vram)
        ollama = await local_models.ollama_status()
        models = local_models.rank(await local_models.installed(rt.vram, max_age=0)) if ollama["running"] else []
        age = rt.personas.get("age")
        return {
            "components": components.status(),
            "ollama": ollama,
            "memory_gb": mem_gb,
            "memory_source": mem_src,
            "models": models,
            "best_model": models[0]["name"] if models else "",
            "default_model": age.model if (age.backend or "ollama") == "ollama" else "",
            "recommended": local_models.recommendations(mem_gb, {m["name"] for m in models}) if ollama["running"] else [],
        }

    @app.post("/api/addons/components/{cid}/install")
    async def api_addons_install(cid: str, _sess=Depends(_require_auth)):
        from core import components

        if cid not in components.COMPONENTS:
            raise HTTPException(status_code=404, detail="Unknown add-on")
        return await components.install(cid, publish=rt.bus.publish)

    @app.post("/api/addons/models/pull")
    async def api_addons_pull(payload: dict[str, Any], _sess=Depends(_require_auth)):
        from core import local_models

        name = str(payload.get("name") or "").strip()
        if not name:
            raise HTTPException(status_code=400, detail="Model name missing")

        async def _job() -> None:
            res = await local_models.pull(name, publish=rt.bus.publish)
            if not res.get("ok"):
                await rt.bus.publish("model_pull_progress", {"name": name, "status": res.get("error", ""), "error": True, "done": True})
            else:
                await rt.llm_factory.auto_sync_installed_ollama_models(rt.personas, rt.vram)

        asyncio.create_task(_job())
        return {"ok": True, "started": True}

    @app.post("/api/addons/models/default")
    async def api_addons_default_model(payload: dict[str, Any], _sess=Depends(_require_auth)):
        """Use an installed local model for the built-in personas (saved in the user's persona overrides)."""
        from core import local_models

        name = str(payload.get("name") or "").strip()
        if name not in {m["name"] for m in await local_models.installed(rt.vram, max_age=0)}:
            raise HTTPException(status_code=400, detail="That model is not installed")
        changed = []
        for pid in ("ass", "age"):
            try:
                upd = rt.personas.update(pid, {"backend": "ollama", "model": name})
                changed.append(pid)
                await rt.bus.publish("persona_updated", upd.to_dict())
            except Exception as exc:
                log.warning("Could not set model for %s: %s", pid, exc)
        return {"ok": True, "model": name, "personas": changed}

    @app.get("/api/system/version")
    async def api_system_version(_sess=Depends(_require_auth)):
        from core.updater import _CACHE, install_kind
        from core.version import version_info

        cached = _CACHE.get("result") or {}
        return {**version_info(), "install_kind": install_kind(), "update": cached, "boot_id": BOOT_ID}

    @app.post("/api/system/ui-lang")
    async def api_system_ui_lang(payload: dict[str, Any], _sess=Depends(_require_auth)):
        from core import scheduler as sch

        code = sch._norm_lang_code(str((payload or {}).get("lang") or "")) or "en"
        rt.db.set_kv("ui_language", code)
        return {"ok": True, "lang": code}

    @app.post("/api/system/update/check")
    async def api_system_update_check(_sess=Depends(_require_auth)):
        from core.updater import check

        return await check(force=True)

    @app.post("/api/system/update/apply")
    async def api_system_update_apply(_sess=Depends(_require_auth)):
        from core.updater import apply

        return await apply(publish=rt.bus.publish)

    @app.get("/api/system/shutdown/preview")
    async def api_system_shutdown_preview(_sess=Depends(_require_auth_or_control)):
        return await asyncio.to_thread(rt.shutdown_preview)

    @app.post("/api/system/shutdown")
    async def api_system_shutdown(payload: ShutdownPayload = ShutdownPayload(), _sess=Depends(_require_auth_or_control)):
        """Close everything the assistant started, then stop the assistant process itself."""
        await rt.bus.publish("system_shutdown", {"phase": "closing", "restarting": bool(payload.restart)})
        summary = await rt.shutdown_everything(close_apps=bool(payload.close_apps))
        await rt.bus.publish("system_shutdown", {"phase": "exiting", "restarting": bool(payload.restart), **summary})

        def _hard_exit() -> None:
            log.warning("Graceful exit took too long — forcing process exit")
            if rt.main_daemon:
                try:
                    from core.lifecycle import remove_daemon_files

                    remove_daemon_files()
                except Exception:
                    pass
            os._exit(0)

        def _request_exit() -> None:
            srv = getattr(app.state, "uvicorn_server", None)
            if srv is not None:
                srv.should_exit = True
                return
            if os.name == "nt":
                # On Windows, os.kill(pid, SIGTERM) calls TerminateProcess and skips lifespan cleanup.
                if rt.main_daemon:
                    try:
                        from core.lifecycle import remove_daemon_files

                        remove_daemon_files()
                    except Exception:
                        pass
                os._exit(0)
            os.kill(os.getpid(), signal.SIGTERM)

        loop = asyncio.get_running_loop()
        # Let this HTTP response go out, then stop uvicorn gracefully (lifespan shutdown → db.close + remove_daemon_files)
        loop.call_later(0.6, _request_exit)
        watchdog = threading.Timer(20.0, _hard_exit)
        watchdog.daemon = True
        rt._shutdown_watchdog = watchdog
        watchdog.start()
        return {"ok": True, **summary}

    @app.post("/api/kill-switch")
    async def api_kill_switch(reset: bool = False, _sess=Depends(_require_auth)):
        if reset:
            reset_kill_switch()
            res = await rt.set_ai_power(True)
            return {"active": is_kill_switch_active(), **res}
        trigger_kill_switch()
        res = await rt.set_ai_power(False, include_remote=True)
        return {"active": is_kill_switch_active(), **res}

    @app.get("/api/chat/active")
    async def api_active_chat_runs(
        persona_id: str = "",
        session_id: str = "",
        _sess=Depends(_require_auth),
    ):
        """Return currently running detached agent/LLM turns + pending questions/watchers across ALL chats."""
        from capabilities.interaction_tools import interaction_broker

        runs = list(rt._live_runs.values())
        matched = rt._find_live_run(persona_id, session_id) if persona_id else (runs[0] if runs else None)
        return {
            "runs": runs,
            "active": matched,
            "pending_interactions": interaction_broker.list_pending(),
        }

    # ── Isolated Personas ───────────────────────────────────────────

    @app.get("/api/personas")
    async def list_personas(_sess=Depends(_require_auth)):
        return [p.to_dict() for p in rt.personas.list_personas(is_admin=True)]

    _WALL_LOCAL_ONLY = (
        "This assistant can see your contacts, so it only runs on a model on this computer. "
        "Contacts are never sent to online models."
    )

    def _wall_check_persona(prev: Any, changes: dict[str, Any]) -> None:
        from core import contact_wall

        backend = str(changes.get("backend") or prev.backend or "")
        groups = changes.get("tool_groups", prev.tool_groups) or []
        reaches = bool(changes.get("can_access_contacts", prev.can_access_contacts)) or "contacts" in groups
        if reaches and not contact_wall.is_local_backend(backend):
            raise HTTPException(status_code=400, detail=_WALL_LOCAL_ONLY)

    def _wall_check_session(p: Any, backend: str | None) -> None:
        from core import contact_wall

        if backend and contact_wall.persona_reaches_contacts(p) and not contact_wall.is_local_backend(backend):
            raise HTTPException(status_code=400, detail=_WALL_LOCAL_ONLY)

    @app.put("/api/personas/{pid}")
    async def update_persona(pid: str, patch: PersonaPatch, _sess=Depends(_require_auth)):
        try:
            prev = rt.personas.get(pid)
            prev_model = prev.model
            prev_backend = prev.backend
            changes = patch.model_dump(exclude_none=True)
            _wall_check_persona(prev, changes)
            updated = rt.personas.update(pid, changes)
            unloaded_models: list[str] = []
            # Immediately free previous Ollama model from GPU VRAM on model switch so switching
            # e.g. gemma4:26b (18 GB) <-> qwen3.8:27b (17 GB) NEVER causes VRAM thrash / desktop freeze!
            if updated.model != prev_model or updated.backend != prev_backend:
                try:
                    unloaded_models = await rt.vram.unload_ollama_models()
                    gpu = rt.vram.get_gpu_stats()
                    await rt.bus.publish("vram_status", gpu)
                except Exception as exc_v:
                    log.warning("VRAM unload on model switch failed: %s", exc_v)
            res = updated.to_dict()
            res["unloaded_models"] = unloaded_models
            await rt.bus.publish("persona_updated", res)
            return res
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    # ── Projects & Persistent PROJECT.md Memory ───────────────────

    @app.get("/api/projects")
    async def list_projects(persona_id: str = "age", _sess=Depends(_require_auth)):
        return {
            "projects": rt.db.list_projects(persona_id=persona_id),
            "last_workspace": rt.db.get_last_workspace(persona_id),
            "default_projects_dir": str(rt.db.default_projects_root()),
        }

    # ── Other agents' chats (Claude Code, …): imported only when you ask, in their own sidebar section ──────

    def _ag_check(agent: str) -> None:
        from core import agent_chats

        if agent not in agent_chats.AGENTS:
            raise HTTPException(status_code=404, detail="Unknown agent.")

    def _ag_item(agent: str, cid: str) -> dict[str, Any]:
        """Only chats in your imported list can be opened or continued."""
        _ag_check(agent)
        snap = rt.db.get_kv(f"agent_chats.{agent}", None) or {}
        for it in snap.get("items") or []:
            if it.get("id") == cid:
                return it
        raise HTTPException(status_code=404, detail="This chat is not in your imported list.")

    @app.get("/api/agent-chats")
    async def api_agent_chats(_sess=Depends(_require_auth)):
        from core import agent_chats
        from core.cli_harnesses import cli_id_for_agent_chat, probe_cli

        out = []
        for agent, info in agent_chats.AGENTS.items():
            snap = rt.db.get_kv(f"agent_chats.{agent}", None)
            cli_id = cli_id_for_agent_chat(agent)
            cli_installed = False
            if cli_id:
                rec = rt.db.get_provider_secret(cli_id)
                custom_exe = str((rec or {}).get("base_url") or "").strip()
                cli_installed = bool((await asyncio.to_thread(probe_cli, cli_id, custom_exe)).get("installed"))
            out.append({
                "id": agent,
                "label": info["label"],
                "available": await asyncio.to_thread(agent_chats.available, agent),
                "imported": bool(snap),
                "imported_at": (snap or {}).get("imported_at", ""),
                "items": (snap or {}).get("items", []),
                "cli_id": cli_id,
                "cli_installed": cli_installed,
            })
        return {"agents": out}

    @app.post("/api/agent-chats/import")
    async def api_agent_chats_import(request: Request, _sess=Depends(_require_auth)):
        """Read the agents' chat lists now and keep them (titles, folders, times; the chats stay in the agents' own
        files). No body = every agent found on this computer."""
        from core import agent_chats

        try:
            body = await request.json()
        except Exception:
            body = {}
        wanted = (body or {}).get("agents") or [a for a in agent_chats.AGENTS if agent_chats.available(a)]
        result: dict[str, int] = {}
        for agent in wanted:
            _ag_check(agent)
            snap = await asyncio.to_thread(agent_chats.snapshot, agent)
            rt.db.set_kv(f"agent_chats.{agent}", snap, encrypt=True)
            result[agent] = len(snap["items"])
        await rt.bus.publish("agent_chats_updated", {})
        return {"ok": True, "imported": result}

    @app.delete("/api/agent-chats")
    async def api_agent_chats_close_all(_sess=Depends(_require_auth)):
        """Close every imported list (the agents' chats themselves are not touched)."""
        from core import agent_chats

        for agent in agent_chats.AGENTS:
            rt.db.delete_kv(f"agent_chats.{agent}")
        await rt.bus.publish("agent_chats_updated", {})
        return {"ok": True}

    @app.delete("/api/agent-chats/{agent}")
    async def api_agent_chats_close(agent: str, _sess=Depends(_require_auth)):
        _ag_check(agent)
        rt.db.delete_kv(f"agent_chats.{agent}")
        await rt.bus.publish("agent_chats_updated", {})
        return {"ok": True}

    @app.get("/api/agent-chats/{agent}/{cid}")
    async def api_agent_chat_read(agent: str, cid: str, limit: int = 300, _sess=Depends(_require_auth)):
        from core import agent_chats
        from core.cli_harnesses import cli_id_for_agent_chat, discover_cli_models, probe_cli

        it = _ag_item(agent, cid)
        tr = await asyncio.to_thread(agent_chats.transcript, agent, cid, limit)
        if not tr:
            raise HTTPException(status_code=404, detail="This chat is no longer there.")
        tr["command"] = agent_chats.resume_command(agent, it)
        tr["label"] = agent_chats.AGENTS[agent]["label"]
        cli_id = cli_id_for_agent_chat(agent)
        tr["cli_id"] = cli_id
        if cli_id:
            rec = rt.db.get_provider_secret(cli_id)
            custom_exe = str((rec or {}).get("base_url") or "").strip()
            probe = await asyncio.to_thread(probe_cli, cli_id, custom_exe)
            tr["cli_installed"] = bool(probe.get("installed"))
            tr["cli_models"] = await asyncio.to_thread(discover_cli_models, cli_id, str(probe.get("exe") or ""))
        else:
            tr["cli_installed"] = False
            tr["cli_models"] = []
        return tr

    @app.get("/api/agent-chats/{agent}/{cid}/image")
    async def api_agent_chat_image(agent: str, cid: str, u: str, n: int = 0, _sess=Depends(_require_auth)):
        """A picture of an imported chat, read from the agent's own storage (only for chats you imported)."""
        from core import agent_chats

        _ag_item(agent, cid)
        got = await asyncio.to_thread(agent_chats.image, agent, cid, u, n)
        if not got:
            raise HTTPException(status_code=404, detail="Picture not found")
        data, mtype = got
        return Response(content=data, media_type=mtype, headers={"Cache-Control": "private, max-age=86400"})

    @app.post("/api/agent-chats/{agent}/{cid}/resume")
    async def api_agent_chat_resume(agent: str, cid: str, _sess=Depends(_require_auth)):
        from core import agent_chats

        it = _ag_item(agent, cid)
        why = await asyncio.to_thread(agent_chats.open_in_terminal, agent, it)
        return {"ok": not why, "error": why, "command": agent_chats.resume_command(agent, it)}

    @app.post("/api/agent-chats/{agent}/{cid}/continue-in-blob")
    async def api_agent_chat_continue_in_blob(agent: str, cid: str, request: Request, _sess=Depends(_require_auth)):
        """Open or reuse a live Blob Agent chat linked to this external CLI session so you can keep chatting right in Blob."""
        from core import agent_chats
        from core.cli_harnesses import CLI_HARNESS_MAP, cli_id_for_agent_chat, cli_session_kv_key, resolve_cli_exe

        it = _ag_item(agent, cid)
        cli_id = cli_id_for_agent_chat(agent)
        if not cli_id or cli_id not in CLI_HARNESS_MAP:
            raise HTTPException(status_code=400, detail=f"In-app CLI continuation is not supported for {agent} yet.")
        try:
            body = await request.json()
            if not isinstance(body, dict):
                body = {}
        except Exception:
            body = {}
        req_model = str(body.get("model") or "").strip()
        req_effort = str(body.get("effort") or "").strip().lower()

        rec = rt.db.get_provider_secret(cli_id)
        custom_exe = str((rec or {}).get("base_url") or "").strip()
        exe = await asyncio.to_thread(resolve_cli_exe, cli_id, custom_exe)
        if not exe:
            spec = CLI_HARNESS_MAP[cli_id]
            raise HTTPException(
                status_code=400,
                detail=f"{spec['name']} (`{spec['exe']}`) was not found on this computer. Install it or set its path in Settings → Providers & Keys.",
            )

        link_key = f"agent_chat_link.{agent}.{cid}"
        existing_sid = str(rt.db.get_kv(link_key, "") or "").strip()
        if existing_sid:
            existing = rt.db.get_session(existing_sid)
            if existing and not existing.get("archived"):
                rt.db.set_kv(cli_session_kv_key(existing_sid, cli_id), cid)
                if req_model or req_effort:
                    existing = rt.db.update_session(
                        existing_sid,
                        backend=cli_id,
                        model=req_model or None,
                        effort=req_effort or None,
                    ) or existing
                return {"ok": True, "session": existing, "cli_id": cli_id, "reused": True}

        cwd = str(it.get("cwd") or "").strip()
        base_dir = agent_chats.base_folder(cwd) or cwd
        project_id = ""
        if base_dir:
            norm_base = os.path.normcase(os.path.realpath(base_dir)) if Path(base_dir).exists() else base_dir
            for proj in rt.db.list_projects("age"):
                if proj.get("archived"):
                    continue
                pw = str(proj.get("workspace_dir") or "").strip()
                if not pw:
                    continue
                norm_pw = os.path.normcase(os.path.realpath(pw)) if Path(pw).exists() else pw
                if norm_pw == norm_base:
                    project_id = proj["id"]
                    break

        label = agent_chats.AGENTS[agent]["label"]
        title = str(it.get("title") or f"{label} chat").strip()[:90]
        sess = rt.db.create_session(
            "age",
            title=title,
            project_id=project_id,
            workspace_dir=cwd,
            auto_workspace=not bool(cwd),
            backend=cli_id,
            model=req_model or "default",
            effort=req_effort or "",
        )
        rt.db.set_kv(cli_session_kv_key(sess["id"], cli_id), cid)
        rt.db.set_kv(link_key, sess["id"])

        # Seed recent read-only transcript messages so the user sees context right away in Blob's chat stream
        tr = await asyncio.to_thread(agent_chats.transcript, agent, cid, 40)
        if tr and isinstance(tr.get("messages"), list):
            scope = rt.db.persona_scope("age", sess["id"])
            owner_name = settings.get("app.owner_name", "User")
            seed_msgs = tr["messages"][-30:]
            base_ts = time.time() - len(seed_msgs) * 0.01
            for idx, m in enumerate(seed_msgs):
                role = "user" if m.get("role") == "user" else "assistant"
                txt = str(m.get("text") or "").strip()
                tools_list = m.get("tools") or []
                if not txt and not tools_list:
                    continue
                meta_m: dict[str, Any] = {"imported_from": agent, "cli_session_id": cid}
                if tools_list:
                    meta_m["tools_summary"] = ", ".join(str(t.get("name") or t.get("tool") or "") for t in tools_list if isinstance(t, dict))[:300]
                    meta_m["tool_count"] = len(tools_list)
                rt.db.add_message(
                    scope=scope,
                    channel="web",
                    sender_role=role,
                    sender_name=owner_name if role == "user" else label,
                    content=txt or f"*({len(tools_list)} tool step(s))*",
                    meta=meta_m,
                    created_ts=base_ts + idx * 0.01,
                )
        return {"ok": True, "session": sess, "cli_id": cli_id, "reused": False}

    @app.post("/api/projects")
    async def create_project(payload: ProjectCreatePayload, _sess=Depends(_require_auth)):
        proj = rt.db.create_project(
            name=payload.name,
            workspace_dir=payload.workspace_dir,
            description=payload.description,
        )
        initial_sess = None
        if payload.create_initial_session and proj.get("id"):
            p = rt.personas.get("age")
            _wall_check_session(p, payload.backend)
            initial_sess = rt.db.create_session(
                "age",
                title="New Chat",
                project_id=proj["id"],
                workspace_dir=proj["workspace_dir"],
                auto_workspace=False,
                model=(payload.model or p.model or "").strip(),
                backend=(payload.backend or p.backend or "ollama").strip(),
                effort=(payload.effort or "medium").strip().lower(),
                permission_mode=(payload.permission_mode or "auto").strip().lower(),
                harness_mode=(payload.harness_mode or "auto").strip().lower(),
            )
        await rt.bus.publish("session_updated", {"persona_id": "age", "project": proj, "session": initial_sess})
        return {"project": proj, "session": initial_sess}

    @app.patch("/api/projects/{project_id}")
    async def update_project(project_id: str, payload: ProjectPatchPayload, _sess=Depends(_require_auth)):
        updated = rt.db.update_project(
            project_id,
            name=payload.name,
            workspace_dir=payload.workspace_dir,
            description=payload.description,
            pinned=payload.pinned,
            archived=payload.archived,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Project not found.")
        await rt.bus.publish("session_updated", {"persona_id": "age", "project": updated})
        return updated

    @app.post("/api/projects/{project_id}/open-in")
    async def open_project_in_app(project_id: str, payload: ProjectOpenInPayload, _sess=Depends(_require_auth)):
        import platform as _platform
        import shutil as _shutil
        import subprocess as _subprocess

        proj = rt.db.get_project(project_id)
        if not proj:
            raise HTTPException(status_code=404, detail="Project not found.")
        ws = (proj.get("workspace_dir") or "").strip()
        if not ws or not Path(ws).is_dir():
            raise HTTPException(status_code=400, detail="Project directory does not exist on disk.")
        tgt = (payload.target or "file_manager").strip().lower()
        sys_name = _platform.system().lower()
        cmd: list[str] = []
        if tgt == "file_manager":
            if sys_name == "darwin":
                cmd = ["open", ws]
            elif sys_name == "windows":
                cmd = ["explorer", ws]
            else:
                opener = _shutil.which("xdg-open") or _shutil.which("nautilus") or _shutil.which("dolphin") or _shutil.which("thunar")
                if not opener:
                    raise HTTPException(status_code=404, detail="No file manager found (xdg-open).")
                cmd = [opener, ws]
        elif tgt == "vscode":
            editor = _shutil.which("code") or _shutil.which("codium") or _shutil.which("cursor")
            if not editor:
                raise HTTPException(status_code=404, detail="VS Code (`code`) is not installed in PATH.")
            cmd = [editor, ws]
        else:
            raise HTTPException(status_code=400, detail=f"Unsupported target: {tgt}")
        try:
            _subprocess.Popen(
                cmd,
                stdout=_subprocess.DEVNULL,
                stderr=_subprocess.DEVNULL,
                start_new_session=True,
            )
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Failed to launch {cmd[0]}: {exc}")
        return {"ok": True, "target": tgt, "command": cmd[0], "path": ws}

    @app.delete("/api/projects/{project_id}")
    async def delete_project(project_id: str, _sess=Depends(_require_auth)):
        ok = rt.db.delete_project(project_id)
        await rt.bus.publish("session_updated", {"persona_id": "age"})
        return {"ok": ok}

    @app.get("/api/projects/{project_id}/memory")
    async def get_project_memory(project_id: str, _sess=Depends(_require_auth)):
        from core.project_memory import ensure_project_md, read_project_md

        proj = rt.db.get_project(project_id)
        if not proj:
            raise HTTPException(status_code=404, detail="Project not found.")
        path = ensure_project_md(proj["workspace_dir"], project_name=proj["name"])
        return {
            "project_id": proj["id"],
            "name": proj["name"],
            "workspace_dir": proj["workspace_dir"],
            "path": str(path) if path else "",
            "content": read_project_md(proj["workspace_dir"], max_chars=24000),
        }

    @app.put("/api/projects/{project_id}/memory")
    async def put_project_memory(project_id: str, payload: ProjectMemoryPayload, _sess=Depends(_require_auth)):
        from core.project_memory import write_project_md

        proj = rt.db.get_project(project_id)
        if not proj:
            raise HTTPException(status_code=404, detail="Project not found.")
        path = write_project_md(proj["workspace_dir"], payload.content)
        rt.db.touch_project(project_id)
        return {"ok": True, "path": str(path)}

    # ── Visual Folder Browser, Fast Disk Switcher & Recent 10 Dirs ─

    def _disk_usage_info(path_obj: Path) -> dict[str, Any]:
        try:
            du = shutil.disk_usage(str(path_obj))
            total_gb = round(du.total / (1024 ** 3), 1)
            free_gb = round(du.free / (1024 ** 3), 1)
            used_pct = round(((du.total - du.free) / du.total) * 100.0, 1) if du.total else 0.0
            return {"free_gb": free_gb, "total_gb": total_gb, "used_pct": used_pct}
        except Exception:
            return {"free_gb": 0.0, "total_gb": 0.0, "used_pct": 0.0}

    def _folder_badges(d: Path) -> list[str]:
        badges: list[str] = []
        try:
            if (d / "Cargo.toml").is_file():
                badges.append("Rust")
            if (d / "package.json").is_file():
                badges.append("Node")
            if (d / "pyproject.toml").is_file() or (d / "requirements.txt").is_file():
                badges.append("Python")
            if (d / "CLAUDE.md").is_file() or (d / "AGENTS.md").is_file():
                badges.append("API/Docs")
            if (d / "PROJECT.md").is_file():
                badges.append("PROJECT.md")
            if (d / ".git").exists():
                badges.append("Git")
        except Exception:
            pass
        return badges[:4]

    @app.get("/api/fs/roots")
    async def api_fs_roots(_sess=Depends(_require_auth)):
        home = Path.home().resolve()
        projects_root = rt.db.default_projects_root().resolve()
        disks: list[dict[str, Any]] = []
        seen_paths: set[str] = set()

        def _add_disk(label: str, p: Path, icon: str, kind: str = "disk"):
            try:
                rp = p.resolve()
                if not rp.is_dir() or str(rp) in seen_paths:
                    return
                seen_paths.add(str(rp))
                du = _disk_usage_info(rp)
                disks.append(
                    {
                        "label": label,
                        "path": str(rp),
                        "icon": icon,
                        "kind": kind,
                        **du,
                    }
                )
            except Exception:
                pass

        _add_disk("Home", home, "🏠", "shortcut")
        _add_disk("Projects", projects_root, "📁", "shortcut")
        works_dir = home / "Works"
        if works_dir.is_dir():
            _add_disk("Works", works_dir, "💼", "shortcut")

        # Auto-discover mounted drives under /media/<user> and /mnt — deduplicate by device ID (st_dev)
        # so a bind mount under /mnt never duplicates the same disk under /media/<user>.
        user_name = os.environ.get("USER") or home.name
        seen_devs: set[int] = set()
        for mount_parent in (Path("/media") / user_name, Path("/media"), Path("/mnt")):
            if not mount_parent.is_dir():
                continue
            try:
                for child in sorted(mount_parent.iterdir(), key=lambda x: x.name.lower()):
                    if not child.is_dir() or child.name.startswith("."):
                        continue
                    if mount_parent == Path("/media") and child.name == user_name:
                        continue
                    if not os.path.ismount(str(child)):
                        continue
                    try:
                        dev_id = child.stat().st_dev
                        if dev_id in seen_devs:
                            continue
                        seen_devs.add(dev_id)
                    except Exception:
                        pass
                    _add_disk(child.name, child, "💾", "mount")
            except Exception:
                continue

        _add_disk("/", Path("/"), "🖥️", "root")

        recent = rt.db.get_recent_project_dirs(limit=10)
        for item in recent:
            item["badges"] = _folder_badges(Path(item["path"]))

        default_path = rt.db.get_last_workspace("age") or str(projects_root)
        if not Path(default_path).is_dir():
            default_path = str(projects_root)

        return {
            "disks": disks,
            "recent": recent,
            "default_path": default_path,
            "projects_root": str(projects_root),
        }

    @app.get("/api/fs/browse")
    async def api_fs_browse(
        path: str = "",
        show_hidden: bool = False,
        _sess=Depends(_require_auth),
    ):
        raw = (path or "").strip() or str(rt.db.default_projects_root())
        p = Path(raw).expanduser()
        try:
            p = p.resolve()
        except Exception:
            pass
        if not p.exists() or not p.is_dir():
            raise HTTPException(status_code=404, detail=f"Folder not found: {raw}")

        # Build clickable breadcrumb chain
        crumbs: list[dict[str, str]] = []
        parts = p.parts
        acc = Path(parts[0]) if parts else Path("/")
        crumbs.append({"name": parts[0] if parts else "/", "path": str(acc)})
        for seg in parts[1:]:
            acc = acc / seg
            crumbs.append({"name": seg, "path": str(acc)})

        dirs: list[dict[str, Any]] = []
        try:
            entries = sorted(p.iterdir(), key=lambda x: x.name.lower())
        except PermissionError:
            raise HTTPException(status_code=403, detail=f"Permission denied: {p}")

        for item in entries:
            if not show_hidden and item.name.startswith("."):
                continue
            try:
                if not item.is_dir():
                    continue
                sub_cnt = 0
                try:
                    for sub in item.iterdir():
                        if not sub.name.startswith(".") and sub.is_dir():
                            sub_cnt += 1
                            if sub_cnt >= 99:
                                break
                except Exception:
                    sub_cnt = -1
                dirs.append(
                    {
                        "name": item.name,
                        "path": str(item),
                        "badges": _folder_badges(item),
                        "sub_dirs": sub_cnt,
                    }
                )
                if len(dirs) >= 300:
                    break
            except Exception:
                continue

        parent = str(p.parent) if p.parent != p else None
        return {
            "path": str(p),
            "name": p.name or str(p),
            "parent": parent,
            "breadcrumbs": crumbs,
            "dirs": dirs,
            "badges": _folder_badges(p),
            "disk": _disk_usage_info(p),
        }

    @app.post("/api/fs/mkdir")
    async def api_fs_mkdir(payload: FsMkdirPayload, _sess=Depends(_require_auth)):
        parent = Path((payload.parent or "").strip()).expanduser().resolve()
        name = (payload.name or "").strip()
        if not parent.is_dir():
            raise HTTPException(status_code=404, detail="Parent folder not found.")
        if not name or "/" in name or "\\" in name or name in (".", ".."):
            raise HTTPException(status_code=400, detail="Invalid folder name.")
        target = parent / name
        try:
            target.mkdir(parents=False, exist_ok=True)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Could not create folder: {exc}")
        return {"ok": True, "path": str(target), "name": target.name}

    @app.get("/api/personas/{pid}/sessions")
    async def list_persona_sessions(pid: str, project_id: str | None = None, sess=Depends(_require_auth)):
        _check_persona_pin(pid, sess)
        p = rt.personas.get(pid)
        return {
            "persona_id": p.id,
            "sessions": rt.db.list_sessions(p.id, project_id=project_id),
            "projects": rt.db.list_projects(persona_id=p.id) if p.id == "age" else [],
            "last_workspace": rt.db.get_last_workspace(p.id),
            "default_projects_dir": str(rt.db.default_projects_root()),
        }

    @app.post("/api/personas/{pid}/sessions")
    async def create_persona_session(pid: str, payload: SessionCreatePayload, sess=Depends(_require_auth)):
        _check_persona_pin(pid, sess)
        p = rt.personas.get(pid)
        _wall_check_session(p, payload.backend)
        proj_id = (payload.project_id or "").strip()
        ws = (payload.workspace_dir or "").strip()
        auto_ws = False if payload.standalone else True
        if payload.standalone:
            proj_id = ""
            ws = ""
            auto_ws = False
        elif proj_id:
            auto_ws = False
        elif ws:
            auto_ws = False
        elif payload.use_last_workspace:
            last_ws = rt.db.get_last_workspace(p.id)
            if last_ws:
                ws = last_ws
                auto_ws = False
        created = rt.db.create_session(
            p.id,
            title=payload.title or "New Chat",
            workspace_dir=ws,
            project_id=proj_id,
            auto_workspace=auto_ws,
            model=(payload.model or p.model or "").strip(),
            backend=(payload.backend or p.backend or "ollama").strip(),
            effort=(payload.effort or "medium").strip().lower(),
            permission_mode=(payload.permission_mode or "auto").strip().lower(),
            harness_mode=(payload.harness_mode or "auto").strip().lower(),
        )
        await rt.bus.publish("session_updated", {"persona_id": p.id, "session": created})
        return created

    @app.patch("/api/personas/{pid}/sessions/{sid}")
    async def update_persona_session(pid: str, sid: str, payload: SessionPatchPayload, sess=Depends(_require_auth)):
        _check_persona_pin(pid, sess)
        _wall_check_session(rt.personas.get(pid), payload.backend)
        prev = rt.db.get_session(sid)
        prev_model = (prev or {}).get("model", "")
        prev_backend = (prev or {}).get("backend", "")
        updated = rt.db.update_session(
            sid,
            title=payload.title,
            workspace_dir=payload.workspace_dir,
            project_id=payload.project_id,
            auto_workspace=False if (payload.workspace_dir and payload.workspace_dir.strip()) else None,
            pinned=payload.pinned,
            archived=payload.archived,
            unread=payload.unread,
            model=payload.model,
            backend=payload.backend,
            effort=payload.effort,
            permission_mode=payload.permission_mode,
            harness_mode=payload.harness_mode,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Session not found.")
        unloaded_models: list[str] = []
        # Only unload Ollama VRAM if the previous backend on THIS chat was actually a local Ollama model!
        prev_was_local = (prev_backend or "ollama").strip().lower() == "ollama"
        if prev_was_local and (
            (payload.model is not None and updated.get("model") != prev_model)
            or (payload.backend is not None and updated.get("backend") != prev_backend)
        ):
            try:
                unloaded_models = await rt.vram.unload_ollama_models()
                gpu = rt.vram.get_gpu_stats()
                await rt.bus.publish("vram_status", gpu)
            except Exception as exc_v:
                log.warning("VRAM unload on per-chat model switch failed: %s", exc_v)
        updated["unloaded_models"] = unloaded_models
        await rt.bus.publish("session_updated", {"persona_id": pid, "session": updated})
        return updated

    @app.post("/api/personas/{pid}/sessions/{sid}/fork")
    async def fork_persona_session(
        pid: str,
        sid: str,
        payload: SessionForkPayload = SessionForkPayload(),
        sess=Depends(_require_auth),
    ):
        _check_persona_pin(pid, sess)
        forked = rt.db.fork_session(sid, new_title=payload.title)
        if not forked:
            raise HTTPException(status_code=404, detail="Session not found.")
        await rt.bus.publish("session_updated", {"persona_id": pid, "session": forked})
        return forked

    @app.get("/api/personas/{pid}/sessions/{sid}/export")
    async def export_persona_session(pid: str, sid: str, sess=Depends(_require_auth)):
        _check_persona_pin(pid, sess)
        p = rt.personas.get(pid)
        filename, content = rt.db.export_session_markdown(p.id, sid)
        return {"filename": filename, "content": content}

    @app.delete("/api/personas/{pid}/sessions/{sid}")
    async def delete_persona_session(pid: str, sid: str, sess=Depends(_require_auth)):
        _check_persona_pin(pid, sess)
        ok = rt.db.delete_session(sid)
        await rt.bus.publish("session_updated", {"persona_id": pid})
        return {"ok": ok}

    @app.get("/api/personas/{pid}/context")
    async def get_persona_context(
        pid: str,
        session_id: str | None = None,
        sess=Depends(_require_auth),
    ):
        _check_persona_pin(pid, sess)
        p = rt.personas.get(pid)
        return rt.orchestrator.get_context_stats(p.id, session_id)

    @app.post("/api/personas/{pid}/compact")
    async def compact_persona_session(
        pid: str,
        payload: CompactPayload = CompactPayload(),
        sess=Depends(_require_auth),
    ):
        _check_persona_pin(pid, sess)
        p = rt.personas.get(pid)
        return await rt.orchestrator.compact_session(
            persona_id=p.id,
            session_id=payload.session_id,
            focus=payload.focus,
            use_llm=rt.ai_powered_on,
        )

    @app.post("/api/personas/{pid}/clear")
    async def clear_persona_with_memory(
        pid: str,
        session_id: str | None = None,
        sess=Depends(_require_auth),
    ):
        _check_persona_pin(pid, sess)
        p = rt.personas.get(pid)
        return await rt.orchestrator.clear_session_with_memory(
            persona_id=p.id,
            session_id=session_id,
            use_llm=False,
        )

    # ── MCP server: other agents use Blob Assistant's tools (core/mcp_server.py) ───

    from core.mcp_server import MCPServer

    _mcp_server = MCPServer(rt)

    @app.post("/mcp")
    async def mcp_endpoint(request: Request):
        from core import mcp_server as mcps

        if not mcps.enabled():
            raise HTTPException(status_code=404, detail="MCP server is off (Settings → Add-ons → MCP server).")
        auth_hdr = request.headers.get("Authorization", "")
        tok = auth_hdr[7:].strip() if auth_hdr.startswith("Bearer ") else ""
        expected = mcps.get_token(rt.db)
        if not expected or not tok or not hmac.compare_digest(tok, expected):
            return JSONResponse({"error": "unauthorized"}, status_code=401, headers={"WWW-Authenticate": "Bearer"})
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}, status_code=400)
        result = await _mcp_server.handle_body(body)
        if result is None:
            return Response(status_code=202)
        return JSONResponse(result)

    @app.get("/mcp")
    async def mcp_endpoint_get():
        return Response(status_code=405, headers={"Allow": "POST"})

    def _mcp_state(request: Request, *, with_secret: bool = True) -> dict[str, Any]:
        from capabilities.registry import registry
        from core import mcp_server as mcps

        on = mcps.enabled()
        tok = mcps.get_token(rt.db) if on else ""
        port = request.url.port or int(settings.get("app.port", 8090))
        all_groups = sorted({s.group for s in registry.list_tools()} - set(mcps.NEVER_GROUPS))
        return {
            "enabled": on,
            "groups": mcps.groups(),
            "all_groups": all_groups,
            "tools": [t["name"] for t in mcps.tool_list()] if on else [],
            "token_hint": (tok[:9] + "…" + tok[-4:]) if tok else "",
            "token_file": str(mcps.token_file()),
            "snippets": mcps.client_snippets(port, tok) if (on and with_secret and tok) else {},
        }

    @app.get("/api/mcp-server")
    async def get_mcp_server(request: Request, _sess=Depends(_require_auth)):
        return _mcp_state(request)

    @app.post("/api/mcp-server")
    async def set_mcp_server(payload: MCPServerPayload, request: Request, _sess=Depends(_require_auth)):
        from core import mcp_server as mcps

        if payload.groups is not None:
            settings.set_local("mcp_server.groups", [str(g) for g in payload.groups if str(g) not in mcps.NEVER_GROUPS])
        if payload.enabled is not None:
            settings.set_local("mcp_server.enabled", bool(payload.enabled))
            if payload.enabled:
                tok = mcps.get_token(rt.db, create=True)
                mcps._write_token_file(tok)
            else:
                mcps.remove_token_file()
        if payload.rotate and mcps.enabled():
            mcps.rotate_token(rt.db)
        return _mcp_state(request)

    # ── Scheduled tasks (core/scheduler.py) ───

    def _sched_public(t: dict[str, Any]) -> dict[str, Any]:
        from core import scheduler as sch

        try:
            desc = sch.describe(t["schedule"])
        except Exception:
            desc = t["schedule"]
        out = {**t, "schedule_text": desc, "running": rt.scheduler.is_running(t["id"])}
        if sch.is_contact_task(t):
            tids = sch.message_targets(t)
            names = []
            for cid in tids:
                c = rt.db.get_contact(cid)
                names.append(c["name"] if c else "?")
            out["targets"] = names
            out["target_ids"] = tids
            out["mode"] = "ai" if t.get("persona_id") != sch.MESSAGE_RUNNER else "static"
            out["deliver"] = ""
        return out

    @app.get("/api/schedules")
    async def list_schedules(_sess=Depends(_require_auth)):
        targets = {ch: bool(rt.db.get_kv(f"owner_target:{ch}", "")) for ch in ("telegram", "signal", "whatsapp")}
        return {"tasks": [_sched_public(t) for t in rt.db.list_scheduled_tasks()], "channels": targets}

    def _validated_schedule_fields(
        payload: SchedulePayload, *, creating: bool, min_seconds: int | None = None
    ) -> dict[str, Any]:
        from core import scheduler as sch

        min_sec = sch.MIN_INTERVAL_MIN * 60 if min_seconds is None else min_seconds
        out: dict[str, Any] = {}
        if creating and not ((payload.prompt or "").strip() and (payload.schedule or "").strip()):
            raise HTTPException(status_code=400, detail="A prompt and a schedule are required.")
        if payload.schedule is not None:
            try:
                out["schedule"] = sch.validate(payload.schedule, min_seconds=min_sec)
                nxt = sch.next_run(out["schedule"], min_seconds=min_sec)
            except sch.ScheduleError as exc:
                raise HTTPException(status_code=400, detail=f"Schedule: {exc}") from exc
            if not nxt:
                raise HTTPException(status_code=400, detail="That time is already in the past.")
            out["next_run_ts"] = nxt
        if payload.name is not None:
            out["name"] = payload.name.strip()[:120] or "Task"
        if payload.prompt is not None:
            out["prompt"] = payload.prompt.strip()[:8000]
        if payload.persona_id is not None:
            out["persona_id"] = rt.personas.get(payload.persona_id).id
            if out["persona_id"] == sch.MESSAGE_RUNNER:  # timed messages are made only from the contacts screen
                raise HTTPException(status_code=400, detail="Choose an assistant for this task.")
        if payload.deliver is not None:
            d = payload.deliver.strip().lower()
            if d not in ("", "chat", *sch.CHANNELS):
                raise HTTPException(status_code=400, detail="deliver must be chat, telegram, signal or whatsapp")
            out["deliver"] = "" if d == "chat" else d
        if payload.workspace_dir is not None:
            out["workspace_dir"] = payload.workspace_dir.strip()
        if payload.enabled is not None:
            out["enabled"] = bool(payload.enabled)
        return out

    @app.post("/api/schedules")
    async def create_schedule(payload: SchedulePayload, _sess=Depends(_require_auth)):
        fields = _validated_schedule_fields(payload, creating=True)
        fields.setdefault("name", (payload.prompt or "Task").strip().splitlines()[0][:40])
        t = rt.db.add_scheduled_task(**fields)
        rt.scheduler.wake()
        return _sched_public(t)

    @app.patch("/api/schedules/{task_id}")
    async def update_schedule(task_id: str, payload: SchedulePayload, _sess=Depends(_require_auth)):
        from core import scheduler as sch

        cur = rt.db.get_scheduled_task(task_id)
        if not cur:
            raise HTTPException(status_code=404, detail="Scheduled task not found.")
        is_contact = sch.is_contact_task(cur)
        req_mode = (payload.mode or "").strip().lower() if payload.mode else ""
        if is_contact and req_mode in ("static", "ai"):
            target_is_ai = req_mode == "ai"
        else:
            target_is_ai = cur.get("persona_id") != sch.MESSAGE_RUNNER
        if is_contact:
            min_sec = sch.MIN_AI_CONTACT_INTERVAL_SEC if target_is_ai else sch.MIN_MSG_INTERVAL_SEC
        else:
            min_sec = sch.MIN_INTERVAL_MIN * 60
        fields = _validated_schedule_fields(payload, creating=False, min_seconds=min_sec)
        if is_contact:  # a contact timed message keeps its people; mode toggles between static ("msg") and local AI ("ass")
            fields.pop("deliver", None)
            if req_mode in ("static", "ai"):
                fields["persona_id"] = "ass" if target_is_ai else sch.MESSAGE_RUNNER
            else:
                fields.pop("persona_id", None)
            if payload.msg_format is not None:
                fields["msg_format"] = sch.normalize_msg_format(payload.msg_format)
            if payload.allow_stop is not None:
                fields["allow_stop"] = bool(payload.allow_stop)
        if fields.get("enabled") and "next_run_ts" not in fields:
            nxt = sch.next_run(fields.get("schedule") or cur["schedule"], min_seconds=min_sec)
            if not nxt:
                raise HTTPException(status_code=400, detail="This one-time task is over; give it a new time.")
            fields["next_run_ts"] = nxt
        elif req_mode in ("static", "ai") and "schedule" not in fields:
            try:
                sch.validate(cur["schedule"], min_seconds=min_sec)
            except sch.ScheduleError as exc:
                raise HTTPException(status_code=400, detail=f"Schedule: {exc}") from exc
        if fields.get("enabled") is True and cur.get("last_status") == "stopped_by_recipient":
            fields["last_status"] = ""
        updated = rt.db.update_scheduled_task(task_id, **fields)
        if fields.get("enabled") is False:
            rt.scheduler.cancel_task(task_id)
        rt.scheduler.wake()
        await rt.bus.publish("schedule_updated", {"id": task_id})
        return _sched_public(updated)

    @app.delete("/api/schedules/{task_id}")
    async def delete_schedule(task_id: str, _sess=Depends(_require_auth)):
        rt.scheduler.cancel_task(task_id)
        ok = rt.db.delete_scheduled_task(task_id)
        await rt.bus.publish("schedule_updated", {"id": task_id})
        return {"ok": ok}

    @app.post("/api/schedules/{task_id}/run")
    async def run_schedule_now(task_id: str, _sess=Depends(_require_auth)):
        if not rt.db.get_scheduled_task(task_id):
            raise HTTPException(status_code=404, detail="Scheduled task not found.")
        return {"ok": rt.scheduler.run_now(task_id)}

    # ── Agent Skills (SKILL.md) ───

    @app.get("/api/skills")
    async def list_skills(session_id: str = "", _sess=Depends(_require_auth)):
        from core import skills

        ws = ""
        if session_id:
            srow = rt.db.get_session(session_id) or {}
            ws = srow.get("workspace_dir") or ""
        return {
            "skills": [s.public() for s in skills.discover(ws, max_age_s=0)],
            "user_dir": str(skills.user_skills_dir()),
        }

    # ── Safety settings: sandbox, checkpoints, outbound guard ───

    def _safety_state() -> dict[str, Any]:
        from capabilities import sandbox as sbx

        return {
            "sandbox": sbx.status(),
            "checkpoints": {"enabled": bool(settings.get("checkpoints.enabled", True))},
            "outbound_guard": {"enabled": bool(settings.get("security.outbound_guard", True))},
            "contacts_wall": {"remote_screen": bool(settings.get("security.remote_screen_with_contacts", False))},
        }

    @app.get("/api/safety")
    async def get_safety(_sess=Depends(_require_auth)):
        return _safety_state()

    @app.post("/api/safety")
    async def set_safety(payload: SafetyPayload, _sess=Depends(_require_auth)):
        if payload.sandbox_mode is not None:
            m = payload.sandbox_mode.strip().lower()
            if m not in ("workspace", "off"):
                raise HTTPException(status_code=400, detail="sandbox_mode must be 'workspace' or 'off'")
            settings.set_local("sandbox.mode", m)
        if payload.sandbox_network is not None:
            settings.set_local("sandbox.network", bool(payload.sandbox_network))
        if payload.checkpoints is not None:
            settings.set_local("checkpoints.enabled", bool(payload.checkpoints))
        if payload.outbound_guard is not None:
            settings.set_local("security.outbound_guard", bool(payload.outbound_guard))
        if payload.remote_screen_with_contacts is not None:
            settings.set_local("security.remote_screen_with_contacts", bool(payload.remote_screen_with_contacts))
            rt.db.log_audit("owner", "contacts_wall", "remote_screen", {"allowed": bool(payload.remote_screen_with_contacts)})
        return _safety_state()

    # ── Checkpoints: undo the file changes of an Agent turn ───

    @app.get("/api/personas/{pid}/checkpoints")
    async def list_persona_checkpoints(pid: str, session_id: str | None = None, sess=Depends(_require_auth)):
        _check_persona_pin(pid, sess)
        p = rt.personas.get(pid)
        return {"checkpoints": await rt.orchestrator.list_checkpoints(p.id, session_id)}

    @app.post("/api/checkpoints/{checkpoint_id}/restore")
    async def restore_persona_checkpoint(checkpoint_id: str, sess=Depends(_require_auth)):
        cp = rt.db.get_checkpoint(checkpoint_id)
        if not cp:
            raise HTTPException(status_code=404, detail="Checkpoint not found.")
        _check_persona_pin(cp["persona_id"] or "age", sess)
        busy = [
            r for r in rt._live_runs.values()
            if r.get("persona_id") == cp["persona_id"] and (r.get("session_id") or "") == (cp["session_id"] or "")
        ]
        if busy:
            raise HTTPException(status_code=409, detail="This chat is still working. Stop it first, then restore.")
        try:
            info = await rt.orchestrator.restore_checkpoint(checkpoint_id)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {**info, "message": rt.orchestrator._restore_reply(info)}

    # ── Interactive Workspace Terminal & Live Browser Panel API ───

    @app.get("/api/terminal/info")
    async def api_terminal_info(session_id: str = "", _sess=Depends(_require_auth)):
        import getpass as _getpass
        import platform as _platform
        import socket as _socket

        work_dir = ""
        if session_id:
            srow = rt.db.get_session(session_id)
            if srow and srow.get("workspace_dir"):
                work_dir = srow["workspace_dir"]
        if not work_dir:
            work_dir = rt.db.get_last_workspace("age") or str(Path.home())
        p_cwd = Path(work_dir).expanduser()
        if not p_cwd.is_dir():
            p_cwd = Path.home()
        return {
            "user": os.environ.get("USER") or _getpass.getuser(),
            "host": _socket.gethostname().split(".")[0],
            "os": _platform.system().lower(),
            "home": str(Path.home().resolve()),
            "shell": os.environ.get("SHELL", "/bin/bash"),
            "cwd": str(p_cwd.resolve()),
        }

    def _allowed_media_roots() -> list[Path]:
        roots = [
            Path.home().resolve(),
            Path(settings.get("app.data_dir", "~/.my_assistant/data")).expanduser().resolve(),
            Path("/tmp").resolve(),
        ]
        _u = os.environ.get("USER") or ""
        if _u and Path(f"/media/{_u}").is_dir():
            roots.append(Path(f"/media/{_u}").resolve())
        for extra in settings.get("capabilities.allowed_paths", []) or []:
            try:
                roots.append(Path(str(extra)).expanduser().resolve())
            except Exception:
                pass
        for proj in rt.db.list_projects(limit=100):
            ws = proj.get("workspace_dir")
            if ws:
                try:
                    roots.append(Path(ws).expanduser().resolve())
                except Exception:
                    pass
        return roots

    def _is_in_allowed_roots(p: Path) -> bool:
        return any((p == root or str(p).startswith(str(root) + os.sep)) for root in _allowed_media_roots())

    @app.get("/api/media/preview")
    async def api_media_preview(path: str, _sess=Depends(_require_auth)):
        raw = (path or "").strip()
        if not raw:
            raise HTTPException(status_code=400, detail="Missing path")
        p = Path(raw).expanduser()
        try:
            p = p.resolve()
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid path")
        if p.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg"}:
            raise HTTPException(status_code=403, detail="Only image files can be previewed.")
        if not p.is_file():
            raise HTTPException(status_code=404, detail="Image not found.")
        if not _is_in_allowed_roots(p):
            raise HTTPException(status_code=403, detail="Path outside allowed workspace roots.")
        return FileResponse(str(p))

    @app.get("/api/media/file")
    async def api_media_local_file(path: str, _sess=Depends(_require_auth)):
        raw = (path or "").strip()
        if not raw:
            raise HTTPException(status_code=400, detail="Missing path")
        p = Path(raw).expanduser()
        try:
            p = p.resolve()
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid path")
        if not p.is_file():
            raise HTTPException(status_code=404, detail="File not found.")
        if not _is_in_allowed_roots(p):
            raise HTTPException(status_code=403, detail="Path outside allowed workspace roots.")
        return FileResponse(str(p), filename=p.name)

    @app.post("/api/media/reattach")
    async def api_media_reattach(payload: MediaReattachPayload, _sess=Depends(_require_auth)):
        from urllib.parse import parse_qs as _parse_qs, quote as _url_quote, urlparse as _urlparse

        cand = (payload.path or "").strip()
        raw_url = (payload.url or "").strip()
        if not cand and raw_url:
            parsed = _urlparse(raw_url)
            if parsed.path in ("/api/media/preview", "/api/media/file"):
                qs = _parse_qs(parsed.query)
                cand = (qs.get("path") or [""])[0]
            elif parsed.path.startswith("/api/media/s/"):
                sid = parsed.path.rsplit("/", 1)[-1]
                existing = rt.db.get_media_share(sid)
                if existing:
                    cand = existing["path"]
            elif parsed.path.startswith("/api/media/"):
                parts = [x for x in parsed.path.split("/") if x]
                # ["api", "media", folder, filename]
                if len(parts) == 4 and parts[2] in ("images", "renders", "audio", "screenshots", "uploads"):
                    cand = str(settings.data_path(parts[2], parts[3]))
        if not cand:
            raise HTTPException(status_code=400, detail="Missing media path or URL.")
        p = Path(cand).expanduser()
        try:
            p = p.resolve()
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid media path.")
        if not p.is_file():
            raise HTTPException(status_code=404, detail="Media file not found on disk.")
        if not _is_in_allowed_roots(p):
            raise HTTPException(status_code=403, detail="Media path outside allowed workspace roots.")

        image_exts = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
        is_img = p.suffix.lower() in image_exts
        fname = (payload.filename or p.name).strip() or p.name
        dd = Path(settings.get("app.data_dir", "")).resolve()
        if str(p).startswith(str(dd) + os.sep) and p.parent.name in ("images", "renders", "audio", "screenshots", "uploads"):
            serve_url = f"/api/media/{p.parent.name}/{p.name}"
        elif is_img:
            serve_url = f"/api/media/preview?path={_url_quote(str(p))}"
        else:
            serve_url = f"/api/media/file?path={_url_quote(str(p))}"
        return {
            "ok": True,
            "path": str(p),
            "filename": fname,
            "size_bytes": p.stat().st_size,
            "kind": "image" if is_img else "file",
            "url": serve_url,
        }

    # ── Cross-Project Shareable Media Links (`mya-media://m_xxxx/file`) ─

    @app.post("/api/media/share")
    async def api_media_create_share(payload: MediaReattachPayload, _sess=Depends(_require_auth)):
        from urllib.parse import parse_qs as _parse_qs, urlparse as _urlparse

        cand = (payload.path or "").strip()
        raw_url = (payload.url or "").strip()
        if not cand and raw_url:
            parsed = _urlparse(raw_url)
            if parsed.path in ("/api/media/preview", "/api/media/file"):
                qs = _parse_qs(parsed.query)
                cand = (qs.get("path") or [""])[0]
            elif parsed.path.startswith("/api/media/s/"):
                sid = parsed.path.rsplit("/", 1)[-1]
                existing = rt.db.get_media_share(sid)
                if existing:
                    cand = existing["path"]
            elif parsed.path.startswith("/api/media/"):
                parts = [x for x in parsed.path.split("/") if x]
                if len(parts) == 4 and parts[2] in ("images", "renders", "audio", "screenshots", "uploads"):
                    cand = str(settings.data_path(parts[2], parts[3]))
        if not cand:
            raise HTTPException(status_code=400, detail="Missing media path or URL.")
        p = Path(cand).expanduser()
        try:
            p = p.resolve()
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid media path.")
        if not p.is_file():
            raise HTTPException(status_code=404, detail="Media file not found on disk.")
        if not _is_in_allowed_roots(p):
            raise HTTPException(status_code=403, detail="Media path outside allowed workspace roots.")

        image_exts = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg"}
        kind = "image" if p.suffix.lower() in image_exts else "file"
        fname = (payload.filename or p.name).strip() or p.name
        rec = rt.db.create_or_get_media_share(
            path=str(p),
            filename=fname,
            kind=kind,
            size_bytes=p.stat().st_size,
            source_project=payload.source_project or "",
        )
        sid = rec["id"]
        safe_fn = fname.replace(" ", "_")
        return {
            "ok": True,
            "id": sid,
            "share_ref": f"mya-media://{sid}/{safe_fn}",
            "url": f"/api/media/s/{sid}",
            "filename": rec["filename"],
            "kind": rec["kind"],
            "size_bytes": rec["size_bytes"],
            "source_project": rec.get("source_project", ""),
        }

    @app.get("/api/media/share/{share_id}")
    async def api_media_share_meta(share_id: str, _sess=Depends(_require_auth)):
        rec = rt.db.get_media_share(share_id)
        if not rec or not Path(rec["path"]).is_file():
            raise HTTPException(status_code=404, detail="Shared media not found.")
        return {
            "ok": True,
            "id": rec["id"],
            "url": f"/api/media/s/{rec['id']}",
            "filename": rec["filename"],
            "kind": rec["kind"],
            "size_bytes": rec["size_bytes"],
            "source_project": rec.get("source_project", ""),
        }

    @app.get("/api/media/s/{share_id}")
    async def api_media_share_serve(share_id: str, _sess=Depends(_require_auth)):
        rec = rt.db.get_media_share(share_id)
        if not rec:
            raise HTTPException(status_code=404, detail="Shared media not found.")
        p = Path(rec["path"]).expanduser().resolve()
        if not p.is_file() or not _is_in_allowed_roots(p):
            raise HTTPException(status_code=404, detail="Shared media unavailable.")
        if rec.get("kind") == "image":
            return FileResponse(str(p))
        return FileResponse(str(p), filename=rec.get("filename") or p.name)

    # ── Encrypted Remote LLM Providers & API Key Vault ────────────

    @app.get("/api/providers")
    async def api_list_providers(_sess=Depends(_require_auth)):
        return {"providers": await rt.llm_factory.list_remote_providers()}

    @app.post("/api/providers/{provider_id}/key")
    async def api_save_provider_key(provider_id: str, payload: ProviderKeyPayload, _sess=Depends(_require_auth)):
        from core.llm.remote_providers import REMOTE_PROVIDER_MAP

        pid = (provider_id or "").lower().strip()
        if pid not in REMOTE_PROVIDER_MAP:
            raise HTTPException(status_code=404, detail=f"Unknown provider: {pid}")
        spec = REMOTE_PROVIDER_MAP[pid]
        if spec.get("auth") == "subscription":
            raise HTTPException(status_code=400, detail=f"{spec['name']} uses sign-in, not an API key.")
        key_val = (payload.api_key or "").strip()
        base_val = (payload.base_url or "").strip() if payload.base_url is not None else None
        if pid == "custom" and not (base_val or (rt.db.get_provider_secret(pid) or {}).get("base_url")):
            raise HTTPException(status_code=400, detail="Custom provider requires a Base URL (e.g. https://.../v1).")
        if pid != "custom" and not key_val:
            raise HTTPException(status_code=400, detail=f"API key cannot be empty for {spec['name']}.")

        # Stored encrypted at rest via Fernet (AES-128-CBC + HMAC-SHA256)
        rt.db.set_provider_secret(pid, api_key=key_val if key_val else None, base_url=base_val)
        rt.llm_factory.invalidate_provider(pid)
        providers = await rt.llm_factory.list_remote_providers(fetch_live_for=pid)
        entry = next((p for p in providers if p["id"] == pid), None)
        return {"ok": True, "provider": entry, "providers": providers}

    @app.post("/api/providers/{provider_id}/cli-config")
    async def api_save_cli_config(provider_id: str, payload: CliConfigPayload, _sess=Depends(_require_auth)):
        from core.cli_harnesses import clear_probe_cache, is_cli_harness

        pid = (provider_id or "").lower().strip()
        if not is_cli_harness(pid):
            raise HTTPException(status_code=404, detail=f"Unknown CLI harness: {pid}")
        exe_val = (payload.exe or "").strip()
        if exe_val:
            rt.db.set_provider_secret(pid, api_key="", base_url=exe_val)
        else:
            rt.db.delete_provider_secret(pid)
        clear_probe_cache(pid)
        providers = await rt.llm_factory.list_remote_providers(fetch_live_for=pid)
        entry = next((p for p in providers if p["id"] == pid), None)
        return {"ok": True, "provider": entry, "providers": providers}

    @app.post("/api/providers/{provider_id}/refresh")
    async def api_refresh_provider_models(provider_id: str, _sess=Depends(_require_auth)):
        from core.cli_harnesses import clear_probe_cache, is_cli_harness
        from core.llm.remote_providers import REMOTE_PROVIDER_MAP

        pid = (provider_id or "").lower().strip()
        if pid not in REMOTE_PROVIDER_MAP and not is_cli_harness(pid):
            raise HTTPException(status_code=404, detail=f"Unknown provider: {pid}")
        if is_cli_harness(pid):
            clear_probe_cache(pid)
        else:
            rt.llm_factory.invalidate_provider(pid)
        providers = await rt.llm_factory.list_remote_providers(fetch_live_for=pid)
        entry = next((p for p in providers if p["id"] == pid), None)
        return {"ok": True, "provider": entry, "providers": providers}

    @app.delete("/api/providers/{provider_id}/key")
    async def api_delete_provider_key(provider_id: str, _sess=Depends(_require_auth)):
        pid = (provider_id or "").lower().strip()
        if rt.llm_factory.subscriptions.is_subscription(pid):
            await rt.llm_factory.subscriptions.sign_out(pid)
        else:
            rt.db.delete_provider_secret(pid)
        rt.llm_factory.invalidate_provider(pid)
        providers = await rt.llm_factory.list_remote_providers()
        return {"ok": True, "providers": providers}

    # ── Subscription sign-in (ChatGPT, GitHub Copilot, …; see core/subscriptions) ──

    def _subscription_error(exc: Exception) -> HTTPException:
        from core.subscriptions.base import SubscriptionError

        if isinstance(exc, SubscriptionError):
            return HTTPException(status_code=400, detail=str(exc))
        log.exception("subscription sign-in error")
        return HTTPException(status_code=500, detail=f"{type(exc).__name__}: {exc}")

    @app.post("/api/subscriptions/{provider_id}/login")
    async def api_subscription_login(
        provider_id: str, payload: SubscriptionLoginPayload | None = None, _sess=Depends(_require_auth)
    ):
        mgr = rt.llm_factory.subscriptions
        pid = (provider_id or "").lower().strip()
        if not mgr.is_subscription(pid):
            raise HTTPException(status_code=404, detail=f"Unknown subscription: {pid}")
        try:
            return {"ok": True, "login": await mgr.start_login(pid, fresh=bool(payload and payload.fresh))}
        except Exception as exc:
            raise _subscription_error(exc) from exc

    @app.get("/api/subscriptions/login/{login_id}")
    async def api_subscription_login_status(login_id: str, _sess=Depends(_require_auth)):
        mgr = rt.llm_factory.subscriptions
        try:
            login = mgr.login_status(login_id)
        except Exception as exc:
            raise _subscription_error(exc) from exc
        out: dict[str, Any] = {"ok": True, "login": login}
        if login["status"] == "done":
            pid = login["provider"]
            providers = await rt.llm_factory.list_remote_providers(fetch_live_for=pid)
            out["providers"] = providers
            out["provider"] = next((p for p in providers if p["id"] == pid), None)
        return out

    @app.post("/api/subscriptions/login/{login_id}/redirect")
    async def api_subscription_login_paste(login_id: str, payload: SubscriptionPastePayload, _sess=Depends(_require_auth)):
        mgr = rt.llm_factory.subscriptions
        try:
            return {"ok": True, "login": mgr.submit_redirect(login_id, payload.redirect)}
        except Exception as exc:
            raise _subscription_error(exc) from exc

    @app.delete("/api/subscriptions/login/{login_id}")
    async def api_subscription_login_cancel(login_id: str, _sess=Depends(_require_auth)):
        rt.llm_factory.subscriptions.cancel_login(login_id)
        return {"ok": True}

    @app.delete("/api/subscriptions/{provider_id}")
    async def api_subscription_sign_out(provider_id: str, _sess=Depends(_require_auth)):
        mgr = rt.llm_factory.subscriptions
        pid = (provider_id or "").lower().strip()
        if not mgr.is_subscription(pid):
            raise HTTPException(status_code=404, detail=f"Unknown subscription: {pid}")
        res = await mgr.sign_out(pid)
        rt.llm_factory.invalidate_provider(pid)
        return {"ok": True, "note": res.get("note", ""), "providers": await rt.llm_factory.list_remote_providers()}

    @app.post("/api/terminal/exec")
    async def api_terminal_exec(payload: TerminalExecPayload, _sess=Depends(_require_auth)):
        import os as _os

        cmd = (payload.command or "").strip()
        if not cmd:
            raise HTTPException(status_code=400, detail="Command cannot be empty.")

        work_dir = (payload.cwd or "").strip()
        if not work_dir and payload.session_id:
            srow = rt.db.get_session(payload.session_id)
            if srow and srow.get("workspace_dir"):
                work_dir = srow["workspace_dir"]
        if not work_dir:
            work_dir = rt.db.get_last_workspace("age") or str(Path.home())
        p_cwd = Path(work_dir).expanduser()
        if not p_cwd.is_dir():
            p_cwd = Path.home()

        sentinel = "__MYA_PWD_END__"
        env = _os.environ.copy()
        env["TMPDIR"] = settings.get("app.tmp_dir", "/tmp")
        env["TERM"] = "dumb"
        if _os.name == "nt":
            wrapped = (
                f"{cmd}\n$__mya_ok = $?\n$__mya_rc = if ($LASTEXITCODE) {{ $LASTEXITCODE }} elseif ($__mya_ok) {{ 0 }} else {{ 1 }}\n"
                f"Write-Output (\"`n{sentinel}\" + (Get-Location).Path)\nexit $__mya_rc\n"
            )
            shell_argv = ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", wrapped]
        else:
            wrapped = f"{cmd}\n__mya_rc=$?\nprintf '\\n{sentinel}%s\\n' \"$PWD\"\nexit $__mya_rc\n"
            shell_argv = ["/bin/bash", "-lc", wrapped]

        t0 = time.monotonic()
        proc = await asyncio.create_subprocess_exec(
            *shell_argv,
            cwd=str(p_cwd),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=60.0)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.communicate()
            return {
                "ok": False,
                "command": cmd,
                "cwd": str(p_cwd),
                "exit_code": 124,
                "stdout": "",
                "stderr": "Command timed out after 60s.",
                "elapsed_ms": int((time.monotonic() - t0) * 1000),
            }

        raw_out = stdout_b.decode("utf-8", errors="replace")
        err_out = stderr_b.decode("utf-8", errors="replace").strip()
        new_cwd = str(p_cwd)
        if sentinel in raw_out:
            before, after = raw_out.rsplit(sentinel, 1)
            cand_cwd = after.strip().splitlines()[0].strip() if after.strip() else ""
            if cand_cwd and Path(cand_cwd).is_dir():
                new_cwd = cand_cwd
            raw_out = before.rstrip("\n")

        res = {
            "ok": proc.returncode == 0,
            "source": "user",
            "command": cmd,
            "cwd": new_cwd,
            "exit_code": int(proc.returncode or 0),
            "stdout": raw_out[:12000],
            "stderr": err_out[:4000],
            "elapsed_ms": int((time.monotonic() - t0) * 1000),
        }
        return res

    @app.get("/api/browser/state")
    async def api_browser_state(_sess=Depends(_require_auth)):
        from capabilities.browser_controller import browser_ctrl

        return browser_ctrl.get_cached_state()

    @app.get("/api/browser/screenshot")
    async def api_browser_screenshot(_sess=Depends(_require_auth)):
        from fastapi.responses import Response
        from capabilities.browser_controller import browser_ctrl

        raw = browser_ctrl.get_live_jpeg_bytes()
        if not raw:
            raise HTTPException(status_code=404, detail="No browser screenshot yet.")
        return Response(content=raw, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.post("/api/browser/navigate")
    async def api_browser_navigate(payload: BrowserNavigatePayload, _sess=Depends(_require_auth)):
        from capabilities.browser_controller import browser_ctrl

        browser_ctrl.attach_bus(rt.bus)
        try:
            st, _, _ = await browser_ctrl.navigate(payload.url, save_tool_copy=False, fast_ui=True)
            return st
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc))

    @app.post("/api/browser/action")
    async def api_browser_action(payload: BrowserActionPayload, _sess=Depends(_require_auth)):
        from capabilities.browser_controller import browser_ctrl

        browser_ctrl.attach_bus(rt.bus)
        act = (payload.action or "").strip().lower()
        try:
            if act == "back":
                st, _, _ = await browser_ctrl.go_back(save_tool_copy=False, fast_ui=True)
            elif act == "forward":
                st, _, _ = await browser_ctrl.go_forward(fast_ui=True)
            elif act == "reload":
                st, _, _ = await browser_ctrl.reload(fast_ui=True)
            elif act == "scroll":
                st, _, _ = await browser_ctrl.scroll(payload.direction, payload.amount, save_tool_copy=False, fast_ui=True)
            elif act == "click_xy":
                st, _, _ = await browser_ctrl.click(x=payload.x, y=payload.y, save_tool_copy=False, fast_ui=True)
            elif act == "click_ref":
                st, _, _ = await browser_ctrl.click(ref=payload.ref, save_tool_copy=False, fast_ui=True)
            elif act == "type":
                st, _, _ = await browser_ctrl.type_text(
                    payload.text, ref=payload.ref, press_enter=payload.press_enter, save_tool_copy=False, fast_ui=True
                )
            elif act == "key":
                st, _, _ = await browser_ctrl.press_key(payload.key or "Enter", fast_ui=True)
            elif act == "resize":
                st = await browser_ctrl.resize(payload.width or 1200, payload.height or 760)
            elif act == "new_tab":
                st, _, _ = await browser_ctrl.new_tab(payload.url or "", save_tool_copy=False, fast_ui=True)
            elif act == "switch_tab":
                st, _, _ = await browser_ctrl.switch_tab(payload.tab_id, save_tool_copy=False, fast_ui=True)
            elif act == "close_tab":
                st = await browser_ctrl.close_tab(payload.tab_id or "")
            elif act == "toggle_mute":
                st = await browser_ctrl.set_muted(None)
            elif act == "set_mute":
                st = await browser_ctrl.set_muted(bool(payload.muted))
            elif act == "toggle_gpu":
                st = await browser_ctrl.set_gpu_mode(None)
            elif act == "set_gpu":
                st = await browser_ctrl.set_gpu_mode(bool(payload.gpu_enabled))
            elif act == "close":
                st = await browser_ctrl.close()
            else:
                raise HTTPException(status_code=400, detail=f"Unknown browser action: {act}")
            return st
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc))

    @app.get("/api/logs/recent")
    async def api_recent_logs(
        persona_id: str = "age",
        session_id: str | None = None,
        limit: int = 120,
        _sess=Depends(_require_auth),
    ):
        from core.orchestrator import _trace_paths, read_recent_trace_logs

        _, sess_path = _trace_paths(persona_id, session_id)
        return {
            "persona_id": persona_id,
            "session_id": session_id or "default",
            "log_file": str(sess_path),
            "logs": read_recent_trace_logs(persona_id=persona_id, session_id=session_id, limit=limit),
        }

    # ── Interactive ask_user Cards, Reactive OS Watchers & Active-Chat Proactive Pulse ─

    @app.get("/api/interaction/pending")
    async def api_interaction_pending(
        persona_id: str = "",
        session_id: str = "",
        _sess=Depends(_require_auth),
    ):
        from capabilities.interaction_tools import interaction_broker

        return interaction_broker.list_pending(persona_id=persona_id, session_id=session_id)

    @app.post("/api/interaction/answer")
    async def api_interaction_answer(payload: InteractionAnswerPayload, _sess=Depends(_require_auth)):
        from capabilities.interaction_tools import interaction_broker

        ok = interaction_broker.answer_question(
            payload.id,
            choice=payload.choice,
            custom_text=payload.custom_text,
            skipped=payload.skipped,
        )
        return {"ok": ok, "id": payload.id}

    @app.post("/api/interaction/watcher")
    async def api_interaction_watcher(payload: InteractionWatcherPayload, _sess=Depends(_require_auth)):
        from capabilities.interaction_tools import interaction_broker

        ok = interaction_broker.resolve_watcher(payload.id, action=payload.action)
        return {"ok": ok, "id": payload.id, "action": payload.action}

    @app.get("/api/proactive/config")
    async def api_get_proactive_config(_sess=Depends(_require_auth)):
        return rt.get_proactive_config()

    @app.post("/api/proactive/config")
    async def api_set_proactive_config(payload: ProactiveConfigPayload, _sess=Depends(_require_auth)):
        cfg = rt.set_proactive_config(
            enabled=payload.enabled,
            idle_minutes=payload.idle_minutes,
            watch_processes=payload.watch_processes,
        )
        await rt.bus.publish("proactive_config", cfg)
        return cfg

    @app.get("/api/personas/{pid}/tasks")
    async def get_persona_tasks(
        pid: str,
        session_id: str | None = None,
        sess=Depends(_require_auth),
    ):
        from capabilities.task_tools import get_session_tasks

        _check_persona_pin(pid, sess)
        p = rt.personas.get(pid)
        scope = rt.db.persona_scope(p.id, session_id)
        return {"tasks": get_session_tasks(rt.db, scope)}

    @app.delete("/api/personas/{pid}/tasks")
    async def clear_persona_tasks(
        pid: str,
        session_id: str | None = None,
        sess=Depends(_require_auth),
    ):
        from capabilities.task_tools import _kv_key

        _check_persona_pin(pid, sess)
        p = rt.personas.get(pid)
        scope = rt.db.persona_scope(p.id, session_id)
        rt.db.set_kv(_kv_key(scope), [])
        return {"ok": True, "tasks": []}

    @app.get("/api/personas/{pid}/messages")
    async def get_persona_messages(
        pid: str,
        limit: int = 80,
        session_id: str | None = None,
        sess=Depends(_require_auth),
    ):
        _check_persona_pin(pid, sess)
        p = rt.personas.get(pid)
        return rt.db.get_recent_messages(rt.db.persona_scope(p.id, session_id), limit=limit)

    @app.delete("/api/personas/{pid}/messages")
    async def clear_persona_messages(
        pid: str,
        session_id: str | None = None,
        from_message_id: str | None = None,
        sess=Depends(_require_auth),
    ):
        _check_persona_pin(pid, sess)
        p = rt.personas.get(pid)
        scope = rt.db.persona_scope(p.id, session_id)
        if from_message_id:
            deleted = rt.db.delete_messages_from(scope, from_message_id)
        else:
            deleted = rt.db.clear_scope_messages(scope)
        return {"ok": True, "deleted": deleted}

    @app.post("/api/personas/{pid}/sessions/{sid}/side")
    async def open_side_chat(pid: str, sid: str, sess=Depends(_require_auth)):
        """The read-only side chat next to a main chat (created on first use)."""
        _check_persona_pin(pid, sess)
        p = rt.personas.get(pid)
        main = rt.db.get_session(sid)
        if not main or main.get("persona_id") != p.id:
            raise HTTPException(status_code=404, detail="Chat not found")
        side = rt.db.get_or_create_side_session(sid)
        if not side:
            raise HTTPException(status_code=400, detail="A side chat cannot have its own side chat.")
        msgs = rt.db.get_recent_messages(rt.db.persona_scope(p.id, side["id"]), limit=80)
        return {"session": side, "messages": msgs}

    @app.post("/api/personas/{pid}/chat")
    async def chat_with_persona(pid: str, payload: ChatPayload, sess=Depends(_require_auth)):
        _check_persona_pin(pid, sess)
        p = rt.personas.get(pid)
        await rt.orchestrator.ensure_auto_model(p)
        text = (payload.text or "").strip()
        low_cmd = text.lower()
        is_remote_chat = rt.is_session_remote(p.id, payload.session_id)
        if not rt.ai_powered_on and not is_remote_chat and low_cmd not in ("/clear", "/reset", "/compact", "/undo", "/geri", "/geri-al") and not low_cmd.startswith("/compact "):
            raise HTTPException(
                status_code=503,
                detail="Local GPU/VRAM is in Standby (OFF). Turn Local GPU ON or switch this chat to a Remote API model.",
            )
        img = Path(payload.image_path) if payload.image_path else None
        imgs = [Path(p) for p in (payload.image_paths or []) if p]
        fpath = Path(payload.file_path) if payload.file_path else None
        fpaths = [(Path(item["path"]), item.get("name") or "") for item in (payload.file_paths or []) if item.get("path")]
        if not text:
            if img or imgs:
                text = "Inspect these images." if len(imgs) > 1 else "Inspect this image."
            elif fpath or fpaths:
                text = f"Inspect attached file(s): {payload.file_name or (fpath.name if fpath else fpaths[0][1])}"
        rt.touch_focused_chat(p.id, payload.session_id)
        result = await rt.orchestrator.chat_persona(
            persona_id=p.id,
            user_text=text,
            channel="web",
            image_path=img,
            image_paths=imgs,
            file_path=fpath,
            file_paths=fpaths,
            file_name=payload.file_name,
            language=payload.lang,
            stt_lang=payload.stt_lang,
            session_id=payload.session_id,
            effort=payload.effort,
            permission_mode=payload.permission_mode,
            harness_mode=payload.harness_mode,
        )
        audio_url = None
        used_eng = None
        if payload.wants_voice and result.text:
            chosen_eng = payload.tts_engine or p.tts_engine
            audio_path, used_eng = await rt.tts.synthesize(
                result.text, lang=payload.lang, engine=chosen_eng, voice=p.tts_voice, output_format="mp3"
            )
            if audio_path:
                audio_url = f"/api/media/audio/{audio_path.name}"
        att_url = None
        if result.attachment and result.attachment.exists():
            from urllib.parse import quote as _url_quote
            _dd = Path(settings.get("app.data_dir", "")).resolve()
            _ap = result.attachment.resolve()
            if str(_ap).startswith(str(_dd) + os.sep) and _ap.parent.name in ("images", "renders", "audio", "screenshots", "uploads"):
                att_url = f"/api/media/{_ap.parent.name}/{_ap.name}"
            else:
                att_url = f"/api/media/preview?path={_url_quote(str(_ap))}"
        meta = result.meta or {}
        return {
            "persona_id": p.id,
            "text": result.text,
            "kind": result.kind,
            "attachment_url": att_url,
            "audio_url": audio_url,
            "tts_engine": used_eng,
            "message_id": meta.get("message_id"),
            "user_message_id": meta.get("user_message_id"),
            "created_at": meta.get("created_at"),
            "tool_count": int(meta.get("tool_count") or 0),
            "tools_summary": meta.get("tools_summary") or "",
            "thinking": meta.get("thinking") or "",
            "steps": meta.get("steps") or [],
            "outputs": meta.get("outputs") or [],
            "compacted": bool(meta.get("compacted")),
            "context": rt.orchestrator.get_context_stats(p.id, payload.session_id),
        }

    @app.get("/api/personas/{pid}/facts")
    async def list_persona_facts(pid: str, sess=Depends(_require_auth)):
        _check_persona_pin(pid, sess)
        p = rt.personas.get(pid)
        return rt.db.list_facts(rt.db.persona_scope(p.id))

    @app.post("/api/personas/{pid}/facts")
    async def add_persona_fact(pid: str, payload: FactCreatePayload, sess=Depends(_require_auth)):
        _check_persona_pin(pid, sess)
        p = rt.personas.get(pid)
        return rt.db.add_fact(
            scope=rt.db.persona_scope(p.id),
            content=payload.content,
            category=payload.category,
            pinned=payload.pinned,
        )

    @app.delete("/api/facts/{fact_id}")
    async def delete_fact(fact_id: str, _sess=Depends(_require_auth)):
        return {"ok": rt.db.delete_fact(fact_id)}

    # ── Live Unified Contacts & Inbox (Signal + WhatsApp + Telegram) ─

    @app.get("/api/contacts")
    async def api_list_contacts(_sess=Depends(_require_auth)):
        previews = rt.db.last_message_previews()
        out = []
        for c in rt.db.list_contacts(include_admin=False):
            c["last"] = previews.get(c["id"])
            out.append(c)
        return out

    @app.delete("/api/contacts/{cid}")
    async def api_delete_contact(cid: str, _sess=Depends(_require_auth)):
        """Remove a contact from Blob Assistant (messages on the phone stay); imports will not bring it back."""
        contact = rt.db.get_contact(cid)
        if not contact:
            raise HTTPException(status_code=404, detail="Contact not found.")
        for ident in contact.get("identities", []):
            rt.db.ignore_identity(ident["channel"], ident["external_id"])
        rt.db.delete_contact(cid)
        _avatar_cache.pop(cid, None)
        groups = _groups()
        if any(cid in g.get("members", []) for g in groups):
            for g in groups:
                g["members"] = [m for m in g.get("members", []) if m != cid]
            _save_groups(groups)
        await rt.bus.publish("contact_updated", {"id": cid, "deleted": True})
        return {"ok": True}

    # ── People groups, bulk actions and timed messages ──

    def _groups() -> list[dict[str, Any]]:
        g = rt.db.get_kv("contact_groups", []) or []
        return g if isinstance(g, list) else []

    def _save_groups(groups: list[dict[str, Any]]) -> None:
        rt.db.set_kv("contact_groups", groups, encrypt=True)

    def _known_ids(ids: list[str]) -> list[str]:
        out: list[str] = []
        for cid in ids or []:
            if cid not in out and rt.db.get_contact(str(cid)):
                out.append(str(cid))
        return out

    @app.get("/api/contact-groups")
    async def api_contact_groups(_sess=Depends(_require_auth)):
        return _groups()

    @app.post("/api/contact-groups")
    async def api_contact_group_create(payload: ContactGroupPayload, _sess=Depends(_require_auth)):
        name = (payload.name or "").strip()[:60]
        if not name:
            raise HTTPException(status_code=400, detail="Give the group a name.")
        groups = _groups()
        if any(g["name"].lower() == name.lower() for g in groups):
            raise HTTPException(status_code=409, detail="A group with this name already exists.")
        g = {"id": f"g_{uuid.uuid4().hex[:8]}", "name": name, "members": _known_ids(payload.add or [])}
        groups.append(g)
        _save_groups(groups)
        await rt.bus.publish("contact_groups_updated", {})
        return g

    @app.patch("/api/contact-groups/{gid}")
    async def api_contact_group_update(gid: str, payload: ContactGroupPayload, _sess=Depends(_require_auth)):
        groups = _groups()
        g = next((x for x in groups if x["id"] == gid), None)
        if not g:
            raise HTTPException(status_code=404, detail="Group not found.")
        if payload.name is not None and payload.name.strip():
            g["name"] = payload.name.strip()[:60]
        for cid in _known_ids(payload.add or []):
            if cid not in g["members"]:
                g["members"].append(cid)
        drop = set(payload.remove or [])
        g["members"] = [m for m in g["members"] if m not in drop]
        _save_groups(groups)
        await rt.bus.publish("contact_groups_updated", {})
        return g

    @app.delete("/api/contact-groups/{gid}")
    async def api_contact_group_delete(gid: str, _sess=Depends(_require_auth)):
        groups = [g for g in _groups() if g["id"] != gid]
        _save_groups(groups)
        await rt.bus.publish("contact_groups_updated", {})
        return {"ok": True}

    @app.post("/api/contacts/bulk-mode")
    async def api_contacts_bulk_mode(payload: BulkContactsPayload, _sess=Depends(_require_auth)):
        mode = (payload.mode or "").strip()
        if mode not in ("off", "draft", "auto"):
            raise HTTPException(status_code=400, detail="mode must be off, draft or auto")
        n = 0
        for cid in _known_ids(payload.ids):
            if rt.db.set_contact_reply_mode(cid, mode):
                n += 1
        await rt.bus.publish("contact_updated", {"bulk": True})
        return {"ok": True, "changed": n}

    @app.post("/api/contacts/bulk-send")
    async def api_contacts_bulk_send(payload: BulkContactsPayload, _sess=Depends(_require_auth)):
        """The same text to each person separately (never a group chat), one after the other."""
        text = (payload.text or "").strip()
        if not text:
            raise HTTPException(status_code=400, detail="Write the message first.")
        ids = _known_ids(payload.ids)
        if not ids:
            raise HTTPException(status_code=400, detail="Choose at least one person.")
        if len(ids) > 200:
            raise HTTPException(status_code=400, detail="At most 200 people at once.")
        sent, failed = 0, []
        for cid in ids:
            c = rt.db.get_contact(cid)
            ident = (c or {}).get("identities", [None])[0] if c and c.get("identities") else None
            if not ident:
                failed.append({"name": (c or {}).get("name", "?"), "why": "no messaging channel"})
                continue
            why = rt.channels.send_problem(ident["channel"])
            if why:
                failed.append({"name": c["name"], "why": why})
                continue
            ok = await rt.channels.send_outbound(
                OutboundMessage(channel=ident["channel"], target_external_id=ident["external_id"], text=text),
                contact_id=cid,
                sender_role="owner",
            )
            if ok:
                sent += 1
            else:
                ad = rt.channels.get_adapter(ident["channel"])
                failed.append({"name": c["name"], "why": (ad.status().get("last_error") if ad else "") or "not sent"})
            await asyncio.sleep(0.4)  # one by one, like a person would
        return {"ok": not failed, "sent": sent, "failed": failed}

    @app.post("/api/contacts/timed-message")
    async def api_contacts_timed_message(payload: TimedMessagePayload, _sess=Depends(_require_auth)):
        """A timed message to contacts: either fixed text (mode='static') or generated by the local AI (mode='ai')."""
        from core import scheduler as sch

        text = (payload.text or "").strip()
        ids = _known_ids(payload.ids)
        if not text or not ids:
            raise HTTPException(status_code=400, detail="Write the message and choose at least one person.")
        is_ai = (payload.mode or "static").strip().lower() == "ai"
        min_sec = sch.MIN_AI_CONTACT_INTERVAL_SEC if is_ai else sch.MIN_MSG_INTERVAL_SEC
        try:
            schedule = sch.validate(payload.schedule or "", min_seconds=min_sec)
            nxt = sch.next_run(schedule, min_seconds=min_sec)
        except sch.ScheduleError as exc:
            raise HTTPException(status_code=400, detail=f"Schedule: {exc}") from exc
        if not nxt:
            raise HTTPException(status_code=400, detail="That time is already in the past.")
        names = [rt.db.get_contact(i)["name"] for i in ids]
        prefix = "🤖 " if is_ai else "✉️ "
        label = (payload.name or "").strip() or (prefix + ", ".join(names[:3]) + (f" +{len(names) - 3}" if len(names) > 3 else ""))
        task = rt.db.add_scheduled_task(
            name=label[:120],
            prompt=text[:4000],
            persona_id="ass" if is_ai else sch.MESSAGE_RUNNER,
            schedule=schedule,
            deliver="contacts:" + ",".join(ids),
            next_run_ts=nxt,
            msg_format=sch.normalize_msg_format(payload.msg_format),
            allow_stop=(payload.allow_stop if payload.allow_stop is not None else is_ai),
        )
        rt.scheduler.wake()
        await rt.bus.publish("schedule_updated", {"id": task["id"]})
        return _sched_public(task)

    @app.delete("/api/contacts/{cid}/profile")
    async def api_clear_contact_profile(cid: str, _sess=Depends(_require_auth)):
        updated = rt.db.update_contact(cid, profile={}, owner_style={})
        if not updated:
            raise HTTPException(status_code=404, detail="Contact not found.")
        await rt.bus.publish("contact_updated", updated)
        return updated

    _avatar_cache: dict[str, tuple[float, bytes, str]] = {}

    def _image_type(data: bytes) -> str:
        if data[:3] == b"\xff\xd8\xff":
            return "image/jpeg"
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            return "image/png"
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return "image/webp"
        if data[:6] in (b"GIF87a", b"GIF89a"):
            return "image/gif"
        return ""

    _avatar_inflight: dict[str, asyncio.Task] = {}
    # At most two photo look-ups at a time: Signal answers requests one after another, and a message you send should
    # not wait behind a hundred profile photos
    _avatar_gate = asyncio.Semaphore(2)

    async def _fetch_avatar(cid: str) -> None:
        data, ctype = b"", ""
        try:
            contact = rt.db.get_contact(cid)
            ad = rt.channels.get_adapter("signal")
            ident = next((i for i in (contact or {}).get("identities", []) if i["channel"] == "signal"), None)
            if ident and ad and ad.status().get("connected") and hasattr(ad, "avatar"):
                async with _avatar_gate:
                    try:
                        data = await ad.avatar(ident["external_id"])  # type: ignore[attr-defined]
                    except Exception:
                        data = b""
                ctype = _image_type(data) if data else ""
                if not ctype:
                    data = b""
            _avatar_cache[cid] = (time.time(), data, ctype)
        finally:
            _avatar_inflight.pop(cid, None)

    @app.get("/api/contacts/{cid}/avatar")
    async def api_contact_avatar(cid: str, _sess=Depends(_require_auth)):
        """The contact's profile photo from Signal (stays on this computer); 404 when there is none (yet)."""
        hit = _avatar_cache.get(cid)
        if not (hit and time.time() - hit[0] < (6 * 3600 if hit[1] else 3 * 3600)):
            task = _avatar_inflight.get(cid)
            if not task:
                task = asyncio.create_task(_fetch_avatar(cid))
                _avatar_inflight[cid] = task
            try:
                # Never hold the browser's connection for long: the photo keeps loading in the background and is
                # there the next time the list is drawn
                await asyncio.wait_for(asyncio.shield(task), timeout=2.5)
            except asyncio.TimeoutError:
                return Response(status_code=404, headers={"Cache-Control": "no-store"})
            hit = _avatar_cache.get(cid)
        data, ctype = (hit[1], hit[2]) if hit else (b"", "")
        if not data:
            return Response(status_code=404, headers={"Cache-Control": "private, max-age=1800"})
        return Response(content=data, media_type=ctype, headers={"Cache-Control": "private, max-age=3600"})

    def _attachment_roots() -> list[Path]:
        roots = [Path(settings.data_path("contact_media", "x")).parent]
        for p in (
            Path.home() / ".local/share/signal-cli/attachments",
            Path.home() / ".signal-cli/data/attachments",
            Path(settings.data_path("telegram", "x")).parent,
            Path(settings.data_path("whatsapp", "x")).parent,
            Path(settings.data_path("media", "x")).parent,
        ):
            roots.append(p)
        return [r.resolve() for r in roots]

    @app.get("/api/contacts/{cid}/messages/{mid}/file")
    async def api_contact_message_file(cid: str, mid: str, _sess=Depends(_require_auth)):
        m = rt.db.get_message(mid)
        if not m or m["scope"] != rt.db.contact_scope(cid) or not m.get("attachment_path"):
            raise HTTPException(status_code=404, detail="No file for this message.")
        p = Path(m["attachment_path"]).expanduser()
        try:
            rp = p.resolve(strict=True)
        except (OSError, RuntimeError):
            raise HTTPException(status_code=404, detail="The file is no longer on this computer.")
        if not any(rp == r or r in rp.parents for r in _attachment_roots()):
            raise HTTPException(status_code=403, detail="This file is outside the message folders.")
        return FileResponse(str(rp), headers={"Cache-Control": "private, max-age=86400"})

    @app.post("/api/contacts/{cid}/send-media")
    async def api_contact_send_media(
        cid: str,
        file: UploadFile = File(...),
        text: str = Form(""),
        channel: str = Form(""),
        _sess=Depends(_require_auth),
    ):
        contact = rt.db.get_contact(cid)
        if not contact:
            raise HTTPException(status_code=404, detail="Contact not found.")
        idents = contact.get("identities", [])
        chosen = next((i for i in idents if i["channel"] == channel), None) if channel else (idents[0] if idents else None)
        if not chosen:
            raise HTTPException(status_code=400, detail="This contact has no messaging channel.")
        problem = rt.channels.send_problem(chosen["channel"])
        if problem:
            raise HTTPException(status_code=409, detail=problem)
        limit = 95 * 1024 * 1024
        data = await file.read(limit + 1)
        if len(data) > limit:
            raise HTTPException(status_code=413, detail="The file is larger than 95 MB.")
        if not data:
            raise HTTPException(status_code=400, detail="The file is empty.")
        safe = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(file.filename or "file").name)[-80:] or "file"
        dest = Path(settings.data_path("contact_media", cid, f"{uuid.uuid4().hex[:10]}_{safe}"))
        dest.write_bytes(data)
        ctype = (file.content_type or "").lower()
        kind = "image" if (ctype.startswith("image/") or _image_type(data)) else ("audio" if ctype.startswith("audio/") else ("video" if ctype.startswith("video/") else "file"))
        ok = await rt.channels.send_outbound(
            OutboundMessage(
                channel=chosen["channel"], target_external_id=chosen["external_id"], text=text.strip(),
                attachment_path=dest, attachment_kind=kind,
            ),
            contact_id=cid,
            sender_role="owner",
        )
        if not ok:
            dest.unlink(missing_ok=True)
            ad = rt.channels.get_adapter(chosen["channel"])
            why = (ad.status().get("last_error") if ad else "") or "the file could not be sent"
            raise HTTPException(status_code=502, detail=f"Not sent: {why}")
        return {"ok": True, "channel": chosen["channel"], "kind": kind}

    @app.post("/api/contacts")
    async def api_create_contact(payload: ContactCreatePayload, _sess=Depends(_require_auth)):
        contact = rt.db.upsert_contact(
            channel=payload.channel,
            external_id=payload.external_id,
            name=payload.name,
            default_reply_mode=payload.reply_mode,
        )
        await rt.bus.publish("contact_updated", contact)
        return contact

    @app.get("/api/contacts/{cid}/messages")
    async def api_contact_messages(cid: str, limit: int = 80, _sess=Depends(_require_auth)):
        return rt.db.get_recent_messages(rt.db.contact_scope(cid), limit=limit)

    @app.get("/api/contacts/{cid}/facts")
    async def api_contact_facts(cid: str, _sess=Depends(_require_auth)):
        return rt.db.list_facts(rt.db.contact_scope(cid))

    @app.patch("/api/contacts/{cid}/mode")
    async def api_contact_mode(cid: str, patch: ContactModePatch, _sess=Depends(_require_auth)):
        try:
            updated = rt.db.set_contact_reply_mode(cid, patch.mode, duration_minutes=patch.duration_minutes)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        if not updated:
            raise HTTPException(status_code=404, detail="Kişi bulunamadı.")
        await rt.bus.publish("contact_updated", updated)
        return updated

    @app.patch("/api/contacts/{cid}")
    async def api_contact_update(cid: str, patch: ContactUpdatePayload, _sess=Depends(_require_auth)):
        updated = rt.db.update_contact(
            cid,
            name=patch.name,
            notes=patch.notes,
            lang=patch.lang,
            profile=patch.profile,
            owner_style=patch.owner_style,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Kişi bulunamadı.")
        await rt.bus.publish("contact_updated", updated)
        return updated

    @app.post("/api/contacts/{cid}/send")
    async def api_contact_send(cid: str, payload: ContactSendPayload, _sess=Depends(_require_auth)):
        contact = rt.db.get_contact(cid)
        if not contact:
            raise HTTPException(status_code=404, detail="Kişi bulunamadı.")
        idents = contact.get("identities", [])
        chosen = next((i for i in idents if i["channel"] == payload.channel), None) if payload.channel else (idents[0] if idents else None)
        if not chosen:
            raise HTTPException(status_code=400, detail="Kişiye bağlı kanal yok.")
        problem = rt.channels.send_problem(chosen["channel"])
        if problem:
            raise HTTPException(status_code=409, detail=problem)
        ok = await rt.channels.send_outbound(
            OutboundMessage(channel=chosen["channel"], target_external_id=chosen["external_id"], text=payload.text),
            contact_id=cid,
            sender_role="owner",
        )
        if not ok:
            ad = rt.channels.get_adapter(chosen["channel"])
            why = (ad.status().get("last_error") if ad else "") or "the message could not be sent"
            raise HTTPException(status_code=502, detail=f"Not sent: {why}")
        return {"ok": ok, "channel": chosen["channel"]}

    @app.post("/api/contacts/{cid}/profile/refresh")
    async def api_contact_profile_refresh(cid: str, _sess=Depends(_require_auth)):
        ok = await rt.profiler.profile_contact(cid)
        contact = rt.db.get_contact(cid)
        if contact:
            await rt.bus.publish("contact_updated", contact)
        return {"ok": ok, "contact": contact}

    # ── Drafts & Risk Approvals ────────────────────────────────────

    @app.get("/api/drafts")
    async def api_list_drafts(_sess=Depends(_require_auth)):
        return rt.db.list_drafts(status="pending")

    @app.post("/api/drafts/{did}/approve")
    async def api_approve_draft(did: str, payload: DraftActionPayload, _sess=Depends(_require_auth)):
        res = await rt.channels.approve_draft(did, edited_text=payload.edited_text)
        if not res:
            raise HTTPException(status_code=400, detail="Taslak onaylanamadı (kanal kapalı veya taslak yok).")
        return res

    @app.post("/api/drafts/{did}/reject")
    async def api_reject_draft(did: str, _sess=Depends(_require_auth)):
        res = await rt.channels.reject_draft(did)
        return res or {"ok": False}

    @app.get("/api/approvals")
    async def api_list_approvals(_sess=Depends(_require_auth)):
        return rt.orchestrator.approvals.list_pending()

    @app.post("/api/approvals/{aid}/resolve")
    async def api_resolve_approval(aid: str, payload: ApprovalActionPayload, _sess=Depends(_require_auth)):
        return {"ok": rt.orchestrator.approvals.resolve(aid, payload.approved)}

    # ── Zero-Knowledge Blind Secret Prompt & Vault ─────────────────

    @app.get("/api/secrets/pending")
    async def api_list_pending_secrets(_sess=Depends(_require_auth)):
        from capabilities.secret_vault import secret_vault

        return {"pending": secret_vault.list_pending()}

    @app.post("/api/secrets/resolve/{req_id}")
    async def api_resolve_secret(req_id: str, payload: SecretResolvePayload, _sess=Depends(_require_auth)):
        from capabilities.secret_vault import secret_vault

        res = secret_vault.resolve(
            req_id,
            value=payload.value,
            cancelled=payload.cancelled,
            persist=payload.persist,
            db=rt.db,
        )
        await rt.bus.publish("secret_resolved", {"id": req_id, "ok": bool(res.get("ok") and not res.get("cancelled")), "env_var": res.get("env_var", "")})
        return res

    @app.get("/api/secrets/names")
    async def api_list_secret_names(_sess=Depends(_require_auth)):
        from capabilities.secret_vault import secret_vault

        # NEVER returns secret values — only variable names & storage status!
        return {"secrets": secret_vault.list_secret_names(rt.db)}

    @app.delete("/api/secrets/{env_var}")
    async def api_delete_secret(env_var: str, _sess=Depends(_require_auth)):
        from capabilities.secret_vault import secret_vault

        return {"ok": secret_vault.delete_secret(env_var, rt.db)}

    # ── Voice Lab (STT + TTS + A/B Benchmark) ──────────────────────

    @app.post("/api/voice/stt")
    async def api_voice_stt(file: UploadFile = File(...), _sess=Depends(_require_auth)):
        if not rt.ai_powered_on:
            raise HTTPException(status_code=503, detail="AI Engine is in Standby (VRAM unloaded). Turn Power ON first.")
        suffix = Path(file.filename or "audio.webm").suffix or ".webm"
        tmp = settings.tmp_path(f"upload_{int(time.time()*1000)}{suffix}")
        tmp.write_bytes(await file.read())
        try:
            text, lang = await rt.stt.transcribe(tmp)
            return {"text": text, "lang": lang}
        finally:
            tmp.unlink(missing_ok=True)

    @app.post("/api/voice/tts")
    async def api_voice_tts(payload: TTSPayload, _sess=Depends(_require_auth)):
        if not rt.ai_powered_on:
            raise HTTPException(status_code=503, detail="AI Engine is in Standby (VRAM unloaded). Turn Power ON first.")
        try:
            path, eng = await rt.tts.synthesize(
                payload.text, lang=payload.lang, engine=payload.engine, voice=payload.voice, output_format="mp3"
            )
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc))
        if not path:
            raise HTTPException(status_code=500, detail="Ses sentezlenemedi.")
        return {"audio_url": f"/api/media/audio/{path.name}", "engine": eng}

    @app.post("/api/voice/benchmark")
    async def api_voice_benchmark(payload: BenchmarkPayload, _sess=Depends(_require_auth)):
        res = await run_voice_benchmark(rt.tts, text=payload.text, lang=payload.lang)
        for item in res:
            if item.get("audio_file"):
                item["audio_url"] = f"/api/media/audio/{item['audio_file']}"
        return res

    @app.get("/api/voice/profiles")
    async def api_voice_profiles(_sess=Depends(_require_auth)):
        return rt.tts.list_voice_profiles()

    @app.get("/api/voice/profiles/file/{rel_path:path}")
    async def api_voice_profile_file(rel_path: str, _sess=Depends(_require_auth)):
        base = rt.tts.sounds_dir.resolve()
        target = (base / rel_path).resolve()
        if not target.is_relative_to(base) or not target.is_file():
            raise HTTPException(status_code=404, detail="Ses dosyası bulunamadı.")
        return FileResponse(str(target))

    @app.post("/api/voice/profiles/upload")
    async def api_voice_profile_upload(
        file: UploadFile = File(...),
        profile_name: str = Form(""),
        lang: str = Form(""),
        _sess=Depends(_require_auth),
    ):
        import re as _re

        raw_name = (profile_name or Path(file.filename or "yeni_ses").stem).strip()
        safe_name = _re.sub(r"[^a-zA-Z0-9_-]+", "_", raw_name).strip("_") or f"voice_{int(time.time())}"
        ext = (Path(file.filename or ".mp3").suffix or ".mp3").lower()
        if ext not in {".mp3", ".wav", ".ogg", ".flac", ".m4a"}:
            raise HTTPException(status_code=400, detail="Desteklenen formatlar: mp3, wav, ogg, flac, m4a")

        base = rt.tts.sounds_dir
        base.mkdir(parents=True, exist_ok=True)
        clean_lang = _re.sub(r"[^a-z]", "", (lang or "").lower())[:2]
        if clean_lang:
            folder = base / safe_name
            folder.mkdir(parents=True, exist_ok=True)
            dst = folder / f"{safe_name}_{clean_lang}{ext}"
        else:
            dst = base / f"{safe_name}{ext}"

        data = await file.read()
        if not data:
            raise HTTPException(status_code=400, detail="Boş ses dosyası.")
        dst.write_bytes(data)

        # Optionally generate transcript sidecar if small (< 600KB) so S1-mini can clone it too
        transcript = ""
        if len(data) <= 600_000:
            try:
                transcript, _ = await rt.stt.transcribe(dst)
                if transcript:
                    dst.with_suffix(".txt").write_text(transcript.strip() + "\n", encoding="utf-8")
            except Exception:
                pass

        return {"ok": True, "profile_id": safe_name, "file": str(dst.relative_to(base)), "transcript": transcript}

    # ── WhatsApp Webhook & QR ──────────────────────────────────────

    @app.post("/api/webhooks/whatsapp")
    async def api_whatsapp_webhook(request: Request):
        # Optional shared webhook secret check
        expected = settings.env("WHATSAPP_WEBHOOK_SECRET", "").strip()
        if expected and request.headers.get("X-Webhook-Secret") != expected:
            raise HTTPException(status_code=403, detail="Forbidden")
        body = await request.json()
        ok = await rt.whatsapp_adapter.ingest_webhook(body)
        return {"ok": ok}

    # ── Signal setup: connect an account signal-cli already knows, or link to the phone with a QR code ──

    def _signal_state() -> dict[str, Any]:
        from channels import signal_setup as ss

        ad = rt.channels.get_adapter("signal")
        return {
            "status": ad.status() if ad else {},
            "cli_installed": ss.cli_installed(),
            "accounts": [a["number"] for a in ss.account_details() if a["registered"]],
            "stale_accounts": [a["number"] for a in ss.account_details() if not a["registered"]],
            "link": ss.link_state(),
        }

    @app.get("/api/channels/signal")
    async def signal_state(_sess=Depends(_require_auth)):
        return _signal_state()

    _signal_connect_lock = asyncio.Lock()

    @app.post("/api/channels/signal/connect")
    async def signal_connect(payload: SignalConnectPayload, _sess=Depends(_require_auth)):
        account = re.sub(r"[\s()-]", "", payload.account or "")
        if not re.fullmatch(r"\+\d{6,15}", account):
            raise HTTPException(status_code=400, detail="Give the Signal number in international form, e.g. +4917012345678.")
        ad = rt.channels.get_adapter("signal")
        if not ad:
            raise HTTPException(status_code=404, detail="Signal is not available in this app.")
        async with _signal_connect_lock:  # a second click or poll waits for the first instead of restarting signal-cli
            st = ad.status()
            if not (st.get("connected") and st.get("account") == account):
                settings.set_local("channels.signal.account", account)
                settings.set_local("channels.signal.enabled", True)
                ok = await ad.connect(account, rt.channels.handle_inbound)  # type: ignore[attr-defined]
                if not ok:
                    raise HTTPException(status_code=502, detail=ad.status().get("last_error") or "Signal could not start.")
            try:
                imported: dict[str, Any] = await rt.channels.import_signal_contacts()
            except Exception as exc:
                imported = {"error": str(exc)}
            rt.channels.follow_up_signal_import()  # the phone keeps sending contacts for a few minutes after linking
            await rt.bus.publish("channels_updated", {"signal": ad.status()})
            return {**_signal_state(), "imported": imported}

    @app.post("/api/channels/signal/disconnect")
    async def signal_disconnect(_sess=Depends(_require_auth)):
        ad = rt.channels.get_adapter("signal")
        settings.set_local("channels.signal.enabled", False)
        if ad:
            await ad.stop()
        await rt.bus.publish("channels_updated", {"signal": ad.status() if ad else {}})
        return _signal_state()

    @app.post("/api/channels/signal/link")
    async def signal_link_start(_sess=Depends(_require_auth)):
        from channels import signal_setup as ss

        try:
            await ss.start_link("Blob Assistant")
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _signal_state()

    @app.delete("/api/channels/signal/link")
    async def signal_link_cancel(_sess=Depends(_require_auth)):
        from channels import signal_setup as ss

        await ss.cancel_link()
        return _signal_state()

    @app.post("/api/channels/signal/import-contacts")
    async def signal_import_contacts(_sess=Depends(_require_auth)):
        try:
            return await rt.channels.import_signal_contacts()
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/channels/whatsapp/qr")
    async def api_whatsapp_qr(_sess=Depends(_require_auth)):
        return await rt.whatsapp_adapter.fetch_qr()

    # ── Chat Photo & File Upload + Safe Media Serving (Data Disk) ──

    @app.post("/api/upload")
    async def api_upload_file(file: UploadFile = File(...), _sess=Depends(_require_auth)):
        import re as _re

        orig_name = Path(file.filename or "dosya").name
        ext = Path(orig_name).suffix.lower()
        stem = _re.sub(r"[^a-zA-Z0-9._-]+", "_", Path(orig_name).stem).strip("._") or "dosya"
        safe_ext = _re.sub(r"[^a-z0-9.]", "", ext)[:12]
        stored_name = f"{int(time.time()*1000)}_{stem[:60]}{safe_ext}"
        uploads_dir = settings.data_path("uploads")
        uploads_dir.mkdir(parents=True, exist_ok=True)
        dst = uploads_dir / stored_name

        data = await file.read()
        if not data:
            raise HTTPException(status_code=400, detail="Boş dosya yüklenemez.")
        if len(data) > 50 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Maksimum dosya boyutu 50 MB.")
        dst.write_bytes(data)

        image_exts = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
        kind = "image" if safe_ext in image_exts or (file.content_type or "").startswith("image/") else "file"
        return {
            "ok": True,
            "path": str(dst),
            "filename": orig_name,
            "stored_name": stored_name,
            "size_bytes": len(data),
            "kind": kind,
            "url": f"/api/media/uploads/{stored_name}",
        }

    @app.get("/api/media/{folder}/{filename}")
    async def api_media(folder: str, filename: str, _sess=Depends(_require_auth)):
        if folder not in ("images", "renders", "audio", "screenshots", "uploads") or "/" in filename or ".." in filename:
            raise HTTPException(status_code=400, detail="Geçersiz dosya yolu.")
        path = settings.data_path(folder, filename)
        if not path.exists():
            raise HTTPException(status_code=404, detail="Dosya bulunamadı.")
        return FileResponse(path)

    # ── High-FPS Binary Video Stream WebSocket (30-60 FPS Browser Canvas) ─

    @app.websocket("/ws/browser")
    async def ws_browser_binary(ws: WebSocket):
        from capabilities.browser_controller import browser_ctrl

        token = ws.cookies.get(SESSION_COOKIE) or ws.query_params.get("token")
        session = rt.auth.verify_token(token) if settings.get("security.require_auth", True) else {"pin": True}
        if not session and _is_localhost(ws.client.host if ws.client else "", ws.headers) and bool(rt.db.get_kv("auth_local_bypass", False)):
            session = {"pin": not rt.auth.has_pin(), "local": True}
        if not session:
            await ws.close(code=4401)
            return

        await ws.accept()
        q = browser_ctrl.subscribe_binary_frames()
        recv_task: asyncio.Task | None = None
        get_task: asyncio.Task | None = None
        try:
            initial = browser_ctrl.get_live_jpeg_bytes()
            if initial and browser_ctrl.get_cached_state().get("open"):
                await ws.send_bytes(initial)
            # Watch for the client going away too — otherwise a closed tab stays "subscribed" forever
            # (keeps the browser counted as watched and blocks a clean shutdown).
            recv_task = asyncio.create_task(ws.receive())
            while True:
                get_task = asyncio.create_task(q.get())
                done, _ = await asyncio.wait({get_task, recv_task}, return_when=asyncio.FIRST_COMPLETED)
                if recv_task in done:
                    if recv_task.result().get("type") == "websocket.disconnect":
                        break
                    recv_task = asyncio.create_task(ws.receive())
                if get_task in done:
                    await ws.send_bytes(get_task.result())
                else:
                    get_task.cancel()
        except (Exception, asyncio.CancelledError):
            pass
        finally:
            for t in (recv_task, get_task):
                if t is not None and not t.done():
                    t.cancel()
            browser_ctrl.unsubscribe_binary_frames(q)

    # ── Interactive PTY Terminal WebSocket (Real bash PTY, live streaming, sudo password masking, Ctrl+C) ─

    @app.websocket("/ws/terminal")
    async def ws_terminal(ws: WebSocket):
        import os as _os
        import re as _re
        import signal as _sig
        import struct as _struct
        import subprocess as _sub

        token = ws.cookies.get(SESSION_COOKIE) or ws.query_params.get("token")
        session = rt.auth.verify_token(token) if settings.get("security.require_auth", True) else {"pin": True}
        if not session and _is_localhost(ws.client.host if ws.client else "", ws.headers) and bool(rt.db.get_kv("auth_local_bypass", False)):
            session = {"pin": not rt.auth.has_pin(), "local": True}
        if not session:
            await ws.close(code=4401)
            return

        await ws.accept()
        if _os.name == "nt":
            await ws.send_json({"type": "unsupported", "reason": "pty_unavailable_on_windows"})
            await ws.close()
            return

        import fcntl as _fcntl
        import pty as _pty
        import termios as _termios

        def _resolve_cwd(req_cwd: str, req_sid: str) -> str:
            wd = (req_cwd or "").strip()
            if not wd and req_sid:
                srow = rt.db.get_session(req_sid)
                if srow and srow.get("workspace_dir"):
                    wd = srow["workspace_dir"]
            if not wd:
                wd = rt.db.get_last_workspace("age") or str(Path.home())
            p = Path(wd).expanduser()
            return str(p if p.is_dir() else Path.home())

        init_cwd = _resolve_cwd(ws.query_params.get("cwd", ""), ws.query_params.get("session_id", ""))
        init_cols = max(40, min(300, int(ws.query_params.get("cols") or 110)))
        init_rows = max(10, min(120, int(ws.query_params.get("rows") or 30)))

        loop = asyncio.get_running_loop()
        out_q: asyncio.Queue[bytes | None] = asyncio.Queue()
        master_fd: int | None = None
        proc: _sub.Popen | None = None
        at_prompt = False
        last_secret = False
        osc_re = _re.compile(r"\x1b\]777;(CWD|READY);([^\x07]*)\x07")
        carry = ""

        def _set_winsize(fd: int, rows: int, cols: int) -> None:
            try:
                _fcntl.ioctl(fd, _termios.TIOCSWINSZ, _struct.pack("HHHH", rows, cols, 0, 0))
            except Exception:
                pass

        def _cleanup_pty() -> None:
            nonlocal master_fd, proc
            if master_fd is not None:
                try:
                    loop.remove_reader(master_fd)
                except Exception:
                    pass
                try:
                    _os.close(master_fd)
                except Exception:
                    pass
                master_fd = None
            if proc is not None:
                try:
                    if proc.poll() is None:
                        try:
                            _os.killpg(_os.getpgid(proc.pid), _sig.SIGHUP)
                        except Exception:
                            proc.terminate()
                        try:
                            proc.wait(timeout=0.8)
                        except Exception:
                            try:
                                _os.killpg(_os.getpgid(proc.pid), _sig.SIGKILL)
                            except Exception:
                                proc.kill()
                            try:
                                proc.wait(timeout=0.5)
                            except Exception:
                                pass
                except Exception:
                    pass
                proc = None

        def _spawn_pty(cwd_path: str, cols: int, rows: int) -> None:
            nonlocal master_fd, proc, at_prompt, last_secret, carry
            _cleanup_pty()
            at_prompt = False
            last_secret = False
            carry = ""
            mfd, sfd = _pty.openpty()
            _set_winsize(mfd, rows, cols)
            rc_cmd = (
                "exec /bin/bash --rcfile <( "
                "[ -f ~/.bashrc ] && cat ~/.bashrc; "
                'printf "\\nbind \'set enable-bracketed-paste off\' 2>/dev/null\\n'
                '__mya_pc() { printf \\"\\033]777;CWD;%%s\\007\\" \\"\\$PWD\\"; }\\n'
                'PROMPT_COMMAND=\\"__mya_pc\\${PROMPT_COMMAND:+;\\$PROMPT_COMMAND}\\"\\n'
                'PS1=\\"\\[\\033]777;READY;\\w\\007\\]\\"\\n" ) -i'
            )
            env = _os.environ.copy()
            env["TERM"] = "xterm-256color"
            env["COLORTERM"] = "truecolor"
            env["TMPDIR"] = settings.get("app.tmp_dir", "/tmp")
            proc = _sub.Popen(
                ["/bin/bash", "-c", rc_cmd],
                stdin=sfd,
                stdout=sfd,
                stderr=sfd,
                cwd=cwd_path,
                env=env,
                start_new_session=True,
                close_fds=True,
            )
            _os.close(sfd)
            _os.set_blocking(mfd, False)
            master_fd = mfd

            def _on_read() -> None:
                if master_fd is None:
                    return
                try:
                    chunk = _os.read(master_fd, 8192)
                    if not chunk:
                        out_q.put_nowait(None)
                        return
                    out_q.put_nowait(chunk)
                except BlockingIOError:
                    pass
                except OSError:
                    out_q.put_nowait(None)

            loop.add_reader(master_fd, _on_read)

        def _check_secret() -> bool:
            if master_fd is None or at_prompt:
                return False
            try:
                lflag = _termios.tcgetattr(master_fd)[3]
                echo_on = bool(lflag & _termios.ECHO)
                icanon = bool(lflag & _termios.ICANON)
                return (not echo_on) and icanon
            except Exception:
                return False

        async def _send_secret_if_changed() -> None:
            nonlocal last_secret
            sec = _check_secret()
            if sec != last_secret:
                last_secret = sec
                await ws.send_json({"type": "secret", "enabled": sec})

        async def _pump_output() -> None:
            nonlocal at_prompt, carry
            while True:
                try:
                    chunk = await asyncio.wait_for(out_q.get(), timeout=0.14)
                except asyncio.TimeoutError:
                    await _send_secret_if_changed()
                    continue
                if chunk is None:
                    code = proc.poll() if proc else 0
                    await ws.send_json({"type": "exit", "code": int(code or 0)})
                    break
                text = carry + chunk.decode("utf-8", errors="replace")
                carry = ""
                # Hold back an incomplete OSC-777 sequence split across chunks
                esc_idx = text.rfind("\x1b]777;")
                if esc_idx != -1 and "\x07" not in text[esc_idx:]:
                    carry = text[esc_idx:]
                    text = text[:esc_idx]
                events: list[dict[str, Any]] = []
                clean_parts: list[str] = []
                pos = 0
                for m in osc_re.finditer(text):
                    if m.start() > pos:
                        clean_parts.append(text[pos : m.start()])
                    kind, val = m.group(1), m.group(2)
                    if kind == "CWD":
                        events.append({"type": "cwd", "cwd": val})
                    elif kind == "READY":
                        at_prompt = True
                        events.append({"type": "prompt"})
                    pos = m.end()
                if pos < len(text):
                    clean_parts.append(text[pos:])
                cleaned = "".join(clean_parts)
                if cleaned:
                    await ws.send_json({"type": "data", "text": cleaned})
                for ev in events:
                    await ws.send_json(ev)
                await _send_secret_if_changed()

        pump_task: asyncio.Task | None = None
        try:
            _spawn_pty(init_cwd, init_cols, init_rows)
            await ws.send_json({"type": "ready", "cwd": init_cwd, "pty": True})
            pump_task = asyncio.create_task(_pump_output())
            while True:
                msg = await ws.receive_json()
                mtype = str((msg or {}).get("type") or "")
                if mtype == "input" and master_fd is not None:
                    data = str(msg.get("data") or "")
                    if data:
                        if "\n" in data or "\r" in data or data == "\x03":
                            at_prompt = False
                        _os.write(master_fd, data.encode("utf-8"))
                        await _send_secret_if_changed()
                elif mtype == "resize" and master_fd is not None:
                    c = max(40, min(300, int(msg.get("cols") or 110)))
                    r = max(10, min(120, int(msg.get("rows") or 30)))
                    _set_winsize(master_fd, r, c)
                elif mtype == "restart":
                    new_cwd = _resolve_cwd(str(msg.get("cwd") or init_cwd), "")
                    if pump_task and not pump_task.done():
                        pump_task.cancel()
                    while not out_q.empty():
                        try:
                            out_q.get_nowait()
                        except Exception:
                            break
                    _spawn_pty(new_cwd, init_cols, init_rows)
                    await ws.send_json({"type": "ready", "cwd": new_cwd, "pty": True})
                    pump_task = asyncio.create_task(_pump_output())
        except (WebSocketDisconnect, asyncio.CancelledError, Exception):
            pass
        finally:
            if pump_task and not pump_task.done():
                pump_task.cancel()
            _cleanup_pty()

    # ── Real-Time WebSocket (Live Chat Streaming + Live Inbox Push) ─

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket):
        token = ws.cookies.get(SESSION_COOKIE) or ws.query_params.get("token")
        session = rt.auth.verify_token(token) if settings.get("security.require_auth", True) else {"pin": True}
        if not session and _is_localhost(ws.client.host if ws.client else "", ws.headers) and bool(rt.db.get_kv("auth_local_bypass", False)):
            session = {"pin": not rt.auth.has_pin(), "local": True}
        if not session:
            await ws.close(code=4401)
            return

        await ws.accept()
        queue = rt.bus.subscribe()

        async def _push_events():
            try:
                while True:
                    evt = await queue.get()
                    await ws.send_json(evt)
            except Exception:
                pass

        pusher = asyncio.create_task(_push_events())
        br_input_q: asyncio.Queue | None = None
        br_input_task: asyncio.Task | None = None
        try:
            while True:
                data = await ws.receive_json()
                action = data.get("action")
                if action == "refresh_auth":
                    new_tok = data.get("token")
                    verified = rt.auth.verify_token(new_tok)
                    if verified:
                        session = verified
                        await ws.send_json({"type": "auth_refreshed", "data": {"pin_unlocked": bool(session.get("pin"))}})
                    continue
                if action == "cancel_chat":
                    req_target = str(data.get("req_id") or "").strip()
                    p_target = str(data.get("persona_id") or "").strip()
                    s_target = str(data.get("session_id") or "").strip()
                    cancelled_ids: list[str] = []
                    if req_target and req_target in rt._live_tasks:
                        t = rt._live_tasks.get(req_target)
                        if t and not t.done():
                            rt._user_cancelled_reqs.add(req_target)
                            t.cancel()
                            cancelled_ids.append(req_target)
                    elif p_target:
                        for rid, run in list(rt._live_runs.items()):
                            if run.get("persona_id") == p_target and (not s_target or (run.get("session_id") or "") == s_target):
                                t = rt._live_tasks.get(rid)
                                if t and not t.done():
                                    rt._user_cancelled_reqs.add(rid)
                                    t.cancel()
                                    cancelled_ids.append(rid)
                    else:
                        for rid, t in list(rt._live_tasks.items()):
                            if t and not t.done():
                                rt._user_cancelled_reqs.add(rid)
                                t.cancel()
                                cancelled_ids.append(rid)
                    await ws.send_json({"type": "chat_cancel_ack", "data": {"cancelled": cancelled_ids}})
                    continue
                if action == "active_focus":
                    rt.touch_focused_chat(str(data.get("persona_id") or "age"), data.get("session_id") or "")
                    continue
                if action == "chat":
                    pid = str(data.get("persona_id", "ass"))
                    p = rt.personas.get(pid)
                    if p.pin_protected and rt.auth.has_pin() and not session.get("pin"):
                        await ws.send_json({"type": "error", "data": {"code": "PIN_REQUIRED", "persona_id": pid}})
                        continue
                    req_id = data.get("req_id", secrets.token_hex(4))
                    text = str(data.get("text", "")).strip()
                    wants_voice = bool(data.get("wants_voice", False))
                    tts_engine_override = data.get("tts_engine") or None
                    lang_override = data.get("lang") or None
                    stt_lang = data.get("stt_lang") or None
                    img_raw = data.get("image_path") or None
                    imgs_raw = data.get("image_paths") or []
                    file_raw = data.get("file_path") or None
                    files_raw = data.get("file_paths") or []
                    file_name = data.get("file_name") or None
                    session_id = data.get("session_id") or None
                    effort = str(data.get("effort") or "medium")
                    permission_mode = str(data.get("permission_mode") or "auto")
                    harness_mode = data.get("harness_mode") or None
                    rt.touch_focused_chat(p.id, session_id)
                    img_path = Path(str(img_raw)) if img_raw else None
                    img_paths = [Path(str(x)) for x in imgs_raw if x]
                    file_path = Path(str(file_raw)) if file_raw else None
                    file_paths = [(Path(str(it["path"])), str(it.get("name") or "")) for it in files_raw if isinstance(it, dict) and it.get("path")]
                    if not text and not img_path and not img_paths and not file_path and not file_paths:
                        continue
                    if not text:
                        if img_path or img_paths:
                            text = "Inspect these images." if len(img_paths) > 1 else "Inspect this image."
                        elif file_path or file_paths:
                            text = f"Inspect attached file(s): {file_name or (file_path.name if file_path else file_paths[0][1])}"

                    await rt.start_chat_run(
                        persona=p,
                        text=text,
                        session_id=session_id,
                        req_id=req_id,
                        effort=effort,
                        permission_mode=permission_mode,
                        harness_mode=harness_mode,
                        wants_voice=wants_voice,
                        tts_engine_override=tts_engine_override,
                        lang_override=lang_override,
                        stt_lang=stt_lang,
                        img_path=img_path,
                        img_paths=img_paths,
                        file_path=file_path,
                        file_paths=file_paths,
                        file_name=file_name,
                    )
                elif action == "browser_input":
                    # Live-view input: one worker per connection keeps events in order; mouse moves are coalesced
                    if br_input_q is None:
                        br_input_q = asyncio.Queue(maxsize=400)

                        async def _br_input_worker(_q=br_input_q):
                            from capabilities.browser_controller import browser_ctrl

                            browser_ctrl.attach_bus(rt.bus)
                            while True:
                                ev = await _q.get()
                                if ev.get("kind") == "move" and not _q.empty():
                                    continue  # a newer position is already waiting
                                try:
                                    if ev.get("kind") == "resize":
                                        await browser_ctrl.resize(int(ev.get("width", 1200)), int(ev.get("height", 760)))
                                    else:
                                        await browser_ctrl.input_event(ev)
                                except Exception as exc_in:
                                    log.debug("Browser input %s failed: %s", ev.get("kind"), exc_in)

                        br_input_task = asyncio.create_task(_br_input_worker())
                    try:
                        br_input_q.put_nowait(dict(data))
                    except asyncio.QueueFull:
                        pass
                elif action == "ping":
                    await ws.send_json({"type": "pong", "data": {"gpu": rt.vram.get_gpu_stats()}})
        except WebSocketDisconnect:
            pass
        finally:
            pusher.cancel()
            if br_input_task is not None:
                br_input_task.cancel()
            rt.bus.unsubscribe(queue)

    # ── Static WebApp / Mobile PWA ─────────────────────────────────

    web_dir = PROJECT_ROOT / "web"
    if web_dir.exists():
        app.mount("/static", StaticFiles(directory=str(web_dir)), name="static")

        @app.get("/")
        async def index():
            return FileResponse(
                web_dir / "index.html",
                headers={"Cache-Control": "no-cache, no-store, must-revalidate", "Pragma": "no-cache"},
            )

        @app.get("/manifest.json")
        async def manifest():
            return FileResponse(web_dir / "manifest.json")

    return app
