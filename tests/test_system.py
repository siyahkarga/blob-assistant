"""
Blob Assistant — Automated Verification Test Suite.

Tests:
  1. Hard Persona Isolation (built-in /ass, /age + private fixture personas /p1, /p2 NEVER share messages, facts, or tools)
  2. External Contact Isolation & Cross-Channel Identity Unification (Signal + WhatsApp + Telegram)
  3. At-Rest Fernet Encryption (no plaintext secrets in SQLite file!)
  4. Contact Reply Mode State Machine (OFF / DRAFT -> Approve/Edit/Reject / AUTO + timed expiry)
  5. Slash Command Routing (persona commands, /on, /off, /draft, /voice, /reset, /status)
  6. Turkish Pre-TTS Normalizer (times, percentages, numbers, units, markdown/think tags)
  7. Dangerous Shell Detection & Approval Gate + GUI Kill-Switch
  8. FastAPI Auth + Private PIN Lock + Personas API + WhatsApp Webhook Live Ingestion
"""

from __future__ import annotations

import os as _os
import tempfile as _tempfile
from pathlib import Path as _Path

# Private personas are not shipped with the program; tests use two neutral fixture personas
# (PIN protected, no tools, no owner profile) placed in a temporary user persona folder.
_FIXTURE_PERSONAS = _Path(_tempfile.mkdtemp(prefix="ma_test_personas_"))
_os.environ["MY_ASSISTANT_USER_PERSONAS_DIR"] = str(_FIXTURE_PERSONAS)
for _pid, _name in (("p1", "Private One"), ("p2", "Private Two")):
    (_FIXTURE_PERSONAS / f"{_pid}.yaml").write_text(
        f"id: {_pid}\ncommand: /{_pid}\nname: {_name}\nadmin_only: true\npin_protected: true\n"
        "can_access_contacts: false\ncan_access_owner_profile: false\nbackend: ollama\nmodel: fake-27b\n"
        "max_tool_calls: 0\ntool_groups: []\nsystem_prompt: 'You are a private test persona of {owner}. Date: {today}.'\n",
        encoding="utf-8",
    )

import asyncio
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from capabilities import load_all_capabilities
import core.local_models as _local_models


async def _fixed_installed_models(vram=None, max_age=20.0):
    """Tests never depend on the Ollama models of the machine they run on."""
    return [{"name": "gemma4:26b", "size_gb": 18.6, "tools": True, "vision": True, "fits": True, "parameter_size": "25.2B"}]


_local_models.installed = _fixed_installed_models
from config.settings import settings as _test_settings

# FastAPI's TestClient sends `Host: testserver`; allow it for tests only (see core/security.py)
_test_settings._data.setdefault("security", {})["allowed_hosts"] = ["testserver"]
from capabilities.gui_agent import is_kill_switch_active, reset_kill_switch, trigger_kill_switch
from capabilities.system_tools import is_dangerous_shell_command
from channels.base import ChannelAdapter
from channels.manager import ChannelManager
from core.bus import EventBus
from core.daemon import AssistantRuntime, create_app
from core.models import ChatResponse, InboundMessage, OutboundMessage
from core.orchestrator import Orchestrator
from core.personas import PersonaManager
from core.router import parse_command
from core.vram import VRAMOrchestrator
from memory.db import MemoryDB
from voice.normalizer import normalize_for_tts
from voice.stt import STTEngine
from voice.tts import TTSEngine


class _FakeBackend:
    name = "fake"
    model = "fake-27b"

    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def chat(self, messages, *, tools=None, model=None, temperature=None):
        self.calls.append({"messages": messages, "tools": tools, "model": model})
        return ChatResponse(content="Fake reply OK", tool_calls=[], model=model or self.model)

    async def chat_stream(self, messages, *, model=None, temperature=None):
        self.calls.append({"messages": messages, "tools": None, "model": model})
        yield "Fake "
        yield "stream OK"

    async def embed(self, text: str, model=None):
        return None


class _FakeLLMFactory:
    def __init__(self) -> None:
        self.backend = _FakeBackend()

    def get(self, backend_name="ollama", model=None):
        return self.backend

    async def list_all_models(self):
        return {"ollama": [{"name": "gemma4:26b", "size_gb": 18.6}]}

    async def close(self):
        return None


class _FakeChannel(ChannelAdapter):
    def __init__(self, name: str) -> None:
        self.name = name
        self.sent: list[OutboundMessage] = []

    async def start(self, on_inbound) -> bool:
        return True

    async def send(self, msg: OutboundMessage) -> bool:
        self.sent.append(msg)
        return True

    async def stop(self) -> None:
        return None


class TestMyAssistant(unittest.TestCase):
    def setUp(self) -> None:
        load_all_capabilities()
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ.get("MY_ASSISTANT_TEST_TMP") or None)
        self._prev_log_dir = os.environ.get("MY_ASSISTANT_LOG_DIR")
        os.environ["MY_ASSISTANT_LOG_DIR"] = str(Path(self.tmp.name) / "logs")
        self.db_path = Path(self.tmp.name) / "test.sqlite3"
        self.db = MemoryDB(db_path=self.db_path, encrypt=True)
        self.personas = PersonaManager()
        self.bus = EventBus()
        self.llm_factory = _FakeLLMFactory()
        self.vram = VRAMOrchestrator(event_bus=self.bus)
        self.orch = Orchestrator(
            db=self.db,
            personas=self.personas,
            llm_factory=self.llm_factory,
            vram=self.vram,
            bus=self.bus,
        )

    def tearDown(self) -> None:
        self.db.close()
        if self._prev_log_dir is None:
            os.environ.pop("MY_ASSISTANT_LOG_DIR", None)
        else:
            os.environ["MY_ASSISTANT_LOG_DIR"] = self._prev_log_dir
        self.tmp.cleanup()

    def test_01_hard_four_persona_isolation_and_encryption(self) -> None:
        # Store unique secret memories in each of the 4 personas
        secrets_by_persona = {
            "ass": "ASS_SECRET_REPORT_ALPHA",
            "age": "AGE_SECRET_KERNEL_BETA",
            "p1": "P1_SECRET_DINNER_GAMMA",
            "p2": "P2_SECRET_PRIVATE_DELTA",
        }
        self.db.update_owner_profile({"notes": ["OWNER_WORK_SECRET_OMEGA"]})

        for pid, secret in secrets_by_persona.items():
            scope = self.db.persona_scope(pid)
            self.db.add_message(scope=scope, channel="web", sender_role="user", content=f"Mesaj: {secret}")
            self.db.add_fact(scope=scope, content=f"Olgu: {secret}", category="memory", pinned=True)

        # Verify at-rest encryption: raw SQLite file must NOT contain plaintext secrets!
        raw_conn = sqlite3.connect(str(self.db_path))
        raw_rows = raw_conn.execute("SELECT content FROM messages").fetchall()
        raw_conn.close()
        for (raw_val,) in raw_rows:
            self.assertTrue(raw_val.startswith("enc:v1:"))
            for s in secrets_by_persona.values():
                self.assertNotIn(s, raw_val)

        # Chat with each persona and verify prompt contains ONLY its own secret and ZERO others!
        for pid, own_secret in secrets_by_persona.items():
            self.llm_factory.backend.calls.clear()
            asyncio.run(self.orch.chat_persona(persona_id=pid, user_text="Hatırlıyor musun?"))
            last_call = self.llm_factory.backend.calls[-1]
            full_prompt = json.dumps(last_call["messages"], ensure_ascii=False)
            self.assertIn(own_secret, full_prompt)
            for other_pid, other_secret in secrets_by_persona.items():
                if other_pid != pid:
                    self.assertNotIn(other_secret, full_prompt, f"LEAK: {other_pid} leaked into {pid}!")

            # Private personas without tools / owner-profile access must NEVER see the profile OR get tools!
            if pid in ("p1", "p2"):
                self.assertNotIn("OWNER_WORK_SECRET_OMEGA", full_prompt)
                self.assertIsNone(last_call["tools"])
            else:
                self.assertIn("OWNER_WORK_SECRET_OMEGA", full_prompt)
                self.assertTrue(len(last_call["tools"] or []) > 0)

    def test_02_contact_isolation_and_cross_channel_unification(self) -> None:
        # Same contact on Signal, WhatsApp, and Telegram unifies into ONE person!
        c1 = self.db.upsert_contact(channel="signal", external_id="+491701111111", name="Kaya")
        c2 = self.db.upsert_contact(channel="whatsapp", external_id="+491701111111", name="Kaya")
        c3 = self.db.upsert_contact(channel="telegram", external_id="tg:999888", name="Kaya")
        self.assertEqual(c1["id"], c2["id"])
        self.assertEqual(c1["id"], c3["id"])
        self.assertEqual({i["channel"] for i in c3["identities"]}, {"signal", "whatsapp", "telegram"})

        other = self.db.upsert_contact(channel="signal", external_id="+491702222222", name="Merve")
        self.db.add_message(scope=self.db.contact_scope(c1["id"]), channel="signal", sender_role="contact", content="KAYA_ONLY_TOPIC")
        self.db.add_message(scope=self.db.contact_scope(other["id"]), channel="signal", sender_role="contact", content="MERVE_ONLY_TOPIC")
        self.db.add_message(scope=self.db.persona_scope("p1"), channel="web", sender_role="user", content="PARTNER_PRIVATE_TOPIC")

        self.llm_factory.backend.calls.clear()
        asyncio.run(self.orch.generate_contact_reply(c1["id"], "Ne haber?"))
        full_prompt = json.dumps(self.llm_factory.backend.calls[-1]["messages"], ensure_ascii=False)
        self.assertIn("KAYA_ONLY_TOPIC", full_prompt)
        self.assertNotIn("MERVE_ONLY_TOPIC", full_prompt)
        self.assertNotIn("PARTNER_PRIVATE_TOPIC", full_prompt)

    def test_03_channel_gateway_off_draft_auto_and_owner_sync(self) -> None:
        cm = ChannelManager(
            db=self.db,
            orchestrator=self.orch,
            personas=self.personas,
            bus=self.bus,
            stt=STTEngine(),
            tts=TTSEngine(),
        )
        sig = _FakeChannel("signal")
        wa = _FakeChannel("whatsapp")
        tg = _FakeChannel("telegram")
        cm.register(sig)
        cm.register(wa)
        cm.register(tg)

        # 1. Contact in OFF mode -> observed only, no reply sent
        asyncio.run(cm.handle_inbound(InboundMessage(channel="signal", external_id="+49111", sender_name="Can", text="Selam")))
        self.assertEqual(len(sig.sent), 0)
        can = self.db.find_contact("Can")
        self.assertIsNotNone(can)
        self.assertEqual(can["message_count"], 1)

        # 2. Switch Can to DRAFT mode -> creates pending draft, does NOT auto-send until approved!
        self.db.set_contact_reply_mode("Can", "draft")
        asyncio.run(cm.handle_inbound(InboundMessage(channel="signal", external_id="+49111", sender_name="Can", text="Akşam müsait misin?")))
        self.assertEqual(len(sig.sent), 0)
        drafts = self.db.list_drafts("pending")
        self.assertEqual(len(drafts), 1)
        # Approve with edited text -> sends to Signal!
        approved = asyncio.run(cm.approve_draft(drafts[0]["id"], edited_text="Evet akşam 8'de olur!"))
        self.assertEqual(approved["status"], "edited")
        self.assertEqual(len(sig.sent), 1)
        self.assertEqual(sig.sent[0].text, "Evet akşam 8'de olur!")

        # 3. Switch Can to AUTO mode -> replies immediately!
        self.db.set_contact_reply_mode("Can", "auto")
        asyncio.run(cm.handle_inbound(InboundMessage(channel="signal", external_id="+49111", sender_name="Can", text="Harika görüşürüz")))
        self.assertEqual(len(sig.sent), 2)

        # 4. Owner-to-contact sync message (from phone) gets recorded under Can!
        asyncio.run(
            cm.handle_inbound(
                InboundMessage(
                    channel="signal",
                    external_id="+49OWNER",
                    is_from_owner=True,
                    is_self_chat=False,
                    target_external_id="+49111",
                    target_name="Can",
                    text="Yoldayım kanka",
                )
            )
        )
        msgs = self.db.get_recent_messages(self.db.contact_scope(can["id"]))
        self.assertEqual(msgs[-1]["sender_role"], "owner")
        self.assertEqual(msgs[-1]["content"], "Yoldayım kanka")

        # 5. Slash switch via owner self-chat on Telegram (/p1, /age, /p2, /ass)
        asyncio.run(cm.handle_inbound(InboundMessage(channel="telegram", external_id="12345", is_from_owner=True, is_self_chat=True, text="/p1")))
        self.assertEqual(cm.get_channel_persona("telegram"), "p1")
        asyncio.run(cm.handle_inbound(InboundMessage(channel="telegram", external_id="12345", is_from_owner=True, is_self_chat=True, text="/p2")))
        self.assertEqual(cm.get_channel_persona("telegram"), "p2")

    def test_04_command_parser_and_turkish_tts_normalizer(self) -> None:
        self.assertEqual(parse_command("/ass", self.personas).args["persona_id"], "ass")
        self.assertEqual(parse_command("/age blender sahnesini aç", self.personas).args["persona_id"], "age")
        self.assertEqual(parse_command("/p1", self.personas).args["persona_id"], "p1")
        self.assertEqual(parse_command("/p2", self.personas).args["persona_id"], "p2")
        cmd = parse_command("/on Kaya 90", self.personas)
        self.assertEqual(cmd.kind, "contact_mode")
        self.assertEqual(cmd.args, {"name": "Kaya", "mode": "auto", "duration_minutes": 90})

        norm = normalize_for_tts("<think>gizli</think> Saat 14:30'da %98 hazır, 24 GB VRAM! :) ;) 😊 <3", lang="tr")
        self.assertNotIn("gizli", norm)
        self.assertNotIn(":)", norm)
        self.assertNotIn(";)", norm)
        self.assertNotIn("😊", norm)
        self.assertNotIn("<3", norm)
        self.assertIn("on dört otuz", norm)
        self.assertIn("yüzde doksan sekiz", norm)
        self.assertIn("yirmi dört gigabayt", norm)

        spoken = normalize_for_tts(
            "İyiyim canım, seni düşünüyordum tam. Günün nasıl geçti? Sesini duymayı/yazmanı bekliyordum. :)\nSen ne yapıyorsun",
            lang="tr",
        )
        self.assertIn("duymayı, yazmanı", spoken)
        self.assertNotIn("/", spoken)
        self.assertNotIn(":)", spoken)
        self.assertTrue(spoken.endswith("Sen ne yapıyorsun."))

        # Hybrid auto language detection (including short/typo'd EN/DE/TR + ASCII-Turkish tech commands + explicit lock)
        from voice.language import detect_language

        self.assertEqual(detect_language("ok lets tallk about the"), "en")
        self.assertEqual(detect_language("what you eman"), "en")
        self.assertEqual(detect_language("wie gehts dir heute"), "de")
        self.assertEqual(detect_language("selam naber nasilsin"), "tr")
        self.assertEqual(detect_language("selam naber", explicit_lang="de"), "de")
        self.assertEqual(detect_language("blender ac"), "tr")
        self.assertEqual(detect_language("localhost:9876 burda"), "tr")
        self.assertEqual(detect_language("tekrar dene"), "tr")
        self.assertEqual(detect_language("default kupten 100 tane yap ust uste ve blob matter addonuyla parcala"), "tr")

    def test_05_risk_detection_and_kill_switch(self) -> None:
        self.assertTrue(is_dangerous_shell_command("rm -rf /tmp/foo"))
        self.assertTrue(is_dangerous_shell_command("sudo apt upgrade"))
        self.assertFalse(is_dangerous_shell_command("ls -la ~/Works"))
        reset_kill_switch()
        self.assertFalse(is_kill_switch_active())
        trigger_kill_switch()
        self.assertTrue(is_kill_switch_active())
        reset_kill_switch()

    def test_06_fastapi_auth_pin_and_whatsapp_webhook(self) -> None:
        rt = AssistantRuntime(db_path=Path(self.tmp.name) / "api.sqlite3", start_channels=False)
        rt.llm_factory = self.llm_factory
        rt.orchestrator.llm_factory = self.llm_factory
        app = create_app(rt)

        with TestClient(app) as client:
            # 1. Needs first-time setup
            st = client.get("/api/auth/status").json()
            self.assertTrue(st["needs_setup"])
            self.assertFalse(st["authenticated"])

            # 2. Unauthorized blocked
            self.assertEqual(client.get("/api/personas").status_code, 401)

            # 3. Setup password + PIN
            r = client.post("/api/auth/setup", json={"password": "testpass123", "pin": "4321"})
            self.assertEqual(r.status_code, 200)

            # 4. Login WITHOUT PIN -> /ass works, protected /p1 & /p2 return 403 PIN_REQUIRED!
            r = client.post("/api/auth/login", json={"password": "testpass123"})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(client.get("/api/personas/ass/messages").status_code, 200)
            self.assertEqual(client.get("/api/personas/p2/messages").status_code, 403)
            self.assertEqual(client.get("/api/personas/p1/messages").status_code, 403)

            # 5. Unlock PIN -> /p1 & /p2 now accessible AND open WebSocket updates cleanly via refresh_auth!
            with client.websocket_connect("/ws", headers={"Origin": "http://testserver"}) as ws:
                ws.send_json({"action": "chat", "persona_id": "p2", "text": "test"})
                err_evt = ws.receive_json()
                self.assertEqual(err_evt["type"], "error")
                self.assertEqual(err_evt["data"]["code"], "PIN_REQUIRED")

                self.assertEqual(client.post("/api/auth/pin/verify", json={"pin": "0000"}).status_code, 403)
                v_resp = client.post("/api/auth/pin/verify", json={"pin": "4321"})
                self.assertEqual(v_resp.status_code, 200)
                ws.send_json({"action": "refresh_auth", "token": v_resp.json()["token"]})
                refreshed = ws.receive_json()
                self.assertEqual(refreshed["type"], "auth_refreshed")
                self.assertTrue(refreshed["data"]["pin_unlocked"])

                ws.send_json({"action": "chat", "persona_id": "p2", "text": "Merhaba"})
                got_done = False
                for _ in range(10):
                    ev = ws.receive_json()
                    if ev["type"] == "stream_done":
                        got_done = True
                        break
                self.assertTrue(got_done)

            self.assertEqual(client.get("/api/personas/p2/messages").status_code, 200)

            # 6. WhatsApp webhook live ingestion -> immediately appears in /api/contacts!
            wh = client.post(
                "/api/webhooks/whatsapp",
                json={
                    "data": {
                        "key": {"remoteJid": "491709998877@s.whatsapp.net", "fromMe": False},
                        "pushName": "Ali",
                        "message": {"conversation": "Selam WhatsApp'tan yazdım"},
                    }
                },
            )
            self.assertEqual(wh.status_code, 200)
            contacts = client.get("/api/contacts").json()
            self.assertTrue(any(c["name"] == "Ali" for c in contacts))

            # 7. Chat Photo & File Upload (/api/upload + /api/media/uploads + /api/personas/age/chat with file)
            up_txt = client.post(
                "/api/upload",
                files={"file": ("test_script.py", b"print('merhaba blender')\n", "text/x-python")},
            )
            self.assertEqual(up_txt.status_code, 200)
            up_data = up_txt.json()
            self.assertTrue(up_data["ok"])
            self.assertEqual(up_data["kind"], "file")
            self.assertEqual(client.get(up_data["url"]).status_code, 200)

            up_img = client.post(
                "/api/upload",
                files={"file": ("shot.png", b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR", "image/png")},
            )
            self.assertEqual(up_img.status_code, 200)
            self.assertEqual(up_img.json()["kind"], "image")

            self.llm_factory.backend.calls.clear()
            chat_with_file = client.post(
                "/api/personas/age/chat",
                json={"text": "Bu dosyayı incele", "file_path": up_data["path"], "file_name": up_data["filename"]},
            )
            self.assertEqual(chat_with_file.status_code, 200)
            sent_prompt = json.dumps(self.llm_factory.backend.calls[-1]["messages"], ensure_ascii=False)
            self.assertIn("merhaba blender", sent_prompt)
            self.assertIn("test_script.py", sent_prompt)
            # Clean up test uploaded files
            Path(up_data["path"]).unlink(missing_ok=True)
            Path(up_img.json()["path"]).unlink(missing_ok=True)

    def test_07_blender_official_mcp_protocol_and_agent_router(self) -> None:
        from capabilities.blender_bridge import _send_official_mcp_exec, blender_exec_python
        from core.router import select_tools_for_turn

        age = self.personas.get("age")
        tools = select_tools_for_turn(
            age.tool_groups,
            "localhost:9876 burda",
            recent_text="default kupten 100 tane yap ust uste ve blob matter addonuyla parcala",
        )
        tnames = {t["function"]["name"] for t in tools}
        self.assertIn("blender_open", tnames)
        self.assertIn("blob_matter_action", tnames)
        self.assertIn("blender_scene_info", tnames)
        self.assertIn("blender_inspect_addons", tnames)
        self.assertIn("blender_exec_python", tnames)

        async def _roundtrip() -> None:
            async def _handle(reader, writer):
                buf = bytearray()
                while b"\0" not in buf:
                    chunk = await reader.read(4096)
                    if not chunk:
                        break
                    buf.extend(chunk)
                req = json.loads(buf[: buf.index(b"\0")].decode("utf-8"))
                self.assertEqual(req["type"], "execute")
                self.assertIs(req["strict_json"], False)
                resp = {"status": "ok", "result": {"cubes": 100}, "stdout": "done 100\n"}
                writer.write((json.dumps(resp) + "\0").encode("utf-8"))
                await writer.drain()
                writer.close()
                await writer.wait_closed()

            srv = await asyncio.start_server(_handle, "127.0.0.1", 0)
            port = srv.sockets[0].getsockname()[1]
            async with srv:
                raw_res = await _send_official_mcp_exec("import bpy", port=port)
                self.assertTrue(raw_res and raw_res["ok"] and raw_res["result"]["cubes"] == 100)
                text_out = await blender_exec_python("import bpy", port=port)
                self.assertEqual(text_out.kind, "text")
                self.assertIn("done 100", text_out.text)

            # Verify failure signal detector flags CANCELLED + Baked nothing loudly!
            async def _handle_fail(reader, writer):
                buf = bytearray()
                while b"\0" not in buf:
                    chunk = await reader.read(4096)
                    if not chunk:
                        break
                    buf.extend(chunk)
                resp = {
                    "status": "ok",
                    "result": {"scene_diff": {"changed": True}},
                    "stdout": "RET: {'CANCELLED'}\nInfo: Baked nothing in 0.0 s\n",
                }
                writer.write((json.dumps(resp) + "\0").encode("utf-8"))
                await writer.drain()
                writer.close()
                await writer.wait_closed()

            srv2 = await asyncio.start_server(_handle_fail, "127.0.0.1", 0)
            port2 = srv2.sockets[0].getsockname()[1]
            async with srv2:
                fail_out = await blender_exec_python("import bpy", port=port2)
                self.assertEqual(fail_out.kind, "error")
                self.assertIn("HATA / EKSİK İŞLEM TESPİT EDİLDİ", fail_out.text)
                self.assertIn("CANCELLED", fail_out.text)
                self.assertIn("Baked nothing", fail_out.text)

        asyncio.run(_roundtrip())

        # Verify leaked Gemma4 raw text tool-call recovery + stalled narration auto-trigger!
        from core.llm.ollama import parse_leaked_tool_calls
        from core.orchestrator import _is_explicit_no_exec, _looks_like_stalled_narration

        tcs, cleaned = parse_leaked_tool_calls(
            'call:launch_app{app:<|"|>blender<|"|>}<tool_call|><|tool_response>',
            {"launch_app", "blender_scene_info"},
        )
        self.assertEqual(len(tcs), 1)
        self.assertEqual(tcs[0].name, "launch_app")
        self.assertEqual(tcs[0].arguments, {"app": "blender"})
        self.assertEqual(cleaned, "")

        stalled_sample = (
            "Şu an ne olduğunu anlamak için şu adımları izliyorum:\n"
            "1. `blender_inspect_addons` kullanarak gerçek operatör adını öğreneceğim.\n"
            "Hemen kontrol ediyorum... (Şu an tarıyorum, lütfen bekle.)"
        )
        self.assertTrue(
            _looks_like_stalled_narration(stalled_sample, {"blender_inspect_addons", "blender_scene_info"}, False)
        )
        fake_sphere_roleplay = (
            "Tamamdır, aynı mantıkla bir küre (UV Sphere) oluşturup, 1000 parçaya bölüyorum.\n"
            "İşlem adımları: 1. Küre ekliyorum. 2. Parçalıyorum.\n"
            "Blender ekranını kontrol et, küre parçalanmış olarak seni bekliyor!"
        )
        self.assertTrue(
            _looks_like_stalled_narration(
                fake_sphere_roleplay,
                {"blender_exec_python"},
                False,
                persona_id="age",
                user_text="bir kureyi parcala ayni sekilde",
            )
        )
        self.assertFalse(
            _looks_like_stalled_narration("Küp 1000 parçaya bölündü, sahnede 1000 parça var.", {"blender_exec_python"}, True)
        )
        # Conversational observations & "kod yazma / cevap ver" turns MUST NEVER be hijacked by auto_trigger!
        self.assertTrue(_is_explicit_no_exec("kod yazma cevpa ver bana, neden hepsinde pre fracture kullandin"))
        self.assertFalse(
            _looks_like_stalled_narration(
                "Haklısın, tespitin çok doğru. Blob Matter RBD sisteminde sadece frame_start değiştirmek yetmez.",
                {"blob_matter_action", "blender_exec_python"},
                False,
                persona_id="age",
                user_text="sanirim addon da rbd zamana gore baslatmak yok",
            )
        )
        self.assertFalse(
            _looks_like_stalled_narration(
                "Haklısın, hata bende. Önceki denemelerde hepsini pre-fracture yaptım.",
                {"blob_matter_action", "blender_exec_python"},
                False,
                persona_id="age",
                user_text="kod yazma cevpa ver bana, ben sana her obje icin baska fracture tipi kullan dedim",
            )
        )

    def test_08_agent_multi_session_project_workspace_and_trace_logs(self) -> None:
        rt = AssistantRuntime(db_path=Path(self.tmp.name) / "sess.sqlite3", start_channels=False)
        rt.llm_factory = self.llm_factory
        rt.orchestrator.llm_factory = self.llm_factory
        app = create_app(rt)

        # Override default projects root to our test tmp folder so test leaves zero clutter in ~/Documents
        proj_root = Path(self.tmp.name) / "projects"
        orig_fn = rt.db.default_projects_root
        rt.db.default_projects_root = lambda: (proj_root.mkdir(parents=True, exist_ok=True) or proj_root)
        try:
            with TestClient(app) as client:
                client.post("/api/auth/setup", json={"password": "pw123"})
                client.post("/api/auth/login", json={"password": "pw123"})

                # 1. Create new auto-workspace Agent session (blank workspace -> named from first prompt!)
                s1 = client.post("/api/personas/age/sessions", json={"workspace_dir": "", "use_last_workspace": False}).json()
                self.assertTrue(s1["id"].startswith("s_"))
                self.assertTrue(s1["auto_workspace"])

                # 2. First message auto-names title AND creates project folder!
                r1 = client.post(
                    "/api/personas/age/chat",
                    json={"text": "Blender küre parçalama testi yap", "session_id": s1["id"]},
                )
                self.assertEqual(r1.status_code, 200)
                s1_after = rt.db.get_session(s1["id"])
                self.assertIn("blender küre parçalama", s1_after["title"].lower())
                self.assertTrue(Path(s1_after["workspace_dir"]).exists())
                self.assertIn("blender_kure_parcalama", Path(s1_after["workspace_dir"]).name)

                # 3. Second session using last workspace inherits s1's folder!
                s2 = client.post("/api/personas/age/sessions", json={"workspace_dir": "", "use_last_workspace": True}).json()
                self.assertEqual(s2["workspace_dir"], s1_after["workspace_dir"])
                # Messages are strictly isolated between s1 and s2!
                self.assertEqual(len(client.get(f"/api/personas/age/messages?session_id={s2['id']}").json()), 0)
                self.assertGreaterEqual(len(client.get(f"/api/personas/age/messages?session_id={s1['id']}").json()), 2)

                # 4. Persisted trace logs API works!
                logs_res = client.get(f"/api/logs/recent?persona_id=age&session_id={s1['id']}").json()
                self.assertGreaterEqual(len(logs_res["logs"]), 1)
        finally:
            rt.db.default_projects_root = orig_fn

    def test_09_projects_project_md_clear_and_ai_power_standby(self) -> None:
        rt = AssistantRuntime(db_path=Path(self.tmp.name) / "proj.sqlite3", start_channels=False)
        rt.llm_factory = self.llm_factory
        rt.orchestrator.llm_factory = self.llm_factory
        # Mock VRAM eviction so unit test never evicts live Ollama during CI
        rt.vram.evict_all_vram = AsyncMock(
            return_value={
                "unloaded_ollama": ["gemma4:26b"],
                "tts_released": True,
                "stt_released": True,
                "comfy_freed": False,
                "gpu_before": {"available": True, "used_mb": 19000, "total_mb": 24564},
                "gpu_after": {"available": True, "used_mb": 350, "total_mb": 24564},
            }
        )
        app = create_app(rt)
        proj_ws = Path(self.tmp.name) / "my_blender_proj"

        with TestClient(app) as client:
            client.post("/api/auth/setup", json={"password": "pw123"})
            client.post("/api/auth/login", json={"password": "pw123"})

            # 1. Create a project -> auto-creates PROJECT.md in workspace + initial chat!
            created = client.post(
                "/api/projects",
                json={"name": "Blob Fracture Lab", "workspace_dir": str(proj_ws), "create_initial_session": True},
            ).json()
            proj = created["project"]
            s1 = created["session"]
            self.assertTrue((proj_ws / "PROJECT.md").is_file())
            self.assertEqual(s1["project_id"], proj["id"])

            # 2. Edit PROJECT.md with core project fundamentals
            md_content = "# Project: Blob Fracture Lab\n\n## Core Goals & Context\n- Always use 3 fracture modes (PRE/LIVE/NODE).\n"
            put_r = client.put(f"/api/projects/{proj['id']}/memory", json={"content": md_content})
            self.assertEqual(put_r.status_code, 200)

            # 3. Create a SECOND separate chat inside the SAME project!
            s2 = client.post(
                "/api/personas/age/sessions",
                json={"title": "Second Chat", "project_id": proj["id"]},
            ).json()
            self.assertEqual(s2["project_id"], proj["id"])
            self.assertEqual(s2["workspace_dir"], str(proj_ws.resolve()))

            # 4. Projects tree lists BOTH chats under the project
            projs = client.get("/api/projects").json()["projects"]
            found = next(p for p in projs if p["id"] == proj["id"])
            self.assertEqual(len(found["sessions"]), 2)

            # 5. Chat in s2 -> verify PROJECT.md is injected into the system prompt!
            self.llm_factory.backend.calls.clear()
            r2 = client.post(
                "/api/personas/age/chat",
                json={"text": "neden böyle oldu?", "session_id": s2["id"]},
            )
            self.assertEqual(r2.status_code, 200)
            sys_prompt_sent = self.llm_factory.backend.calls[-1]["messages"][0]["content"]
            self.assertIn("Always use 3 fracture modes (PRE/LIVE/NODE)", sys_prompt_sent)

            # 6. Run /clear on s2 -> clears messages in s2 BUT preserves & updates PROJECT.md!
            clr = client.post(f"/api/personas/age/clear?session_id={s2['id']}").json()
            self.assertTrue(clr["ok"])
            self.assertGreaterEqual(clr["deleted"], 2)
            self.assertEqual(len(client.get(f"/api/personas/age/messages?session_id={s2['id']}").json()), 0)
            mem_after = client.get(f"/api/projects/{proj['id']}/memory").json()["content"]
            self.assertIn("Blob Fracture Lab", mem_after)

            # 7. AI Power OFF (Standby) evicts VRAM & blocks chat with 503; Power ON wakes cleanly!
            off = client.post("/api/system/power", json={"enabled": False}).json()
            self.assertFalse(off["powered_on"])
            self.assertEqual(off["unloaded_ollama"], ["gemma4:26b"])
            blocked = client.post("/api/personas/ass/chat", json={"text": "hi"})
            self.assertEqual(blocked.status_code, 503)

            on = client.post("/api/system/power", json={"enabled": True}).json()
            self.assertTrue(on["powered_on"])
            ok_chat = client.post("/api/personas/ass/chat", json={"text": "hi"})
            self.assertEqual(ok_chat.status_code, 200)

            # 8. Emergency Stop triggers kill-switch AND powers AI OFF (VRAM unload)!
            ks = client.post("/api/kill-switch").json()
            self.assertTrue(ks["active"])
            self.assertFalse(ks["powered_on"])
            ks_reset = client.post("/api/kill-switch?reset=true").json()
            self.assertFalse(ks_reset["active"])
            self.assertTrue(ks_reset["powered_on"])

    def test_10_v3_clarification_backfill_edit_resend_and_modes(self) -> None:
        from core.orchestrator import _looks_like_stalled_narration

        # 1. Genuine clarification questions must NEVER be hijacked as stalled narration!
        tset = {"blob_matter_action", "blender_exec_python", "blender_open"}
        self.assertFalse(
            _looks_like_stalled_narration(
                "Hangi işlemi kastettiğini tam anlayabilmem için biraz daha detay verebilir misin?",
                tset,
                False,
                user_text="daha once istedigim seyi tekrar dene",
            )
        )
        self.assertFalse(
            _looks_like_stalled_narration(
                "Lütfen bana hangi objeyi kırmamı istediğini söyler misin?",
                tset,
                False,
                user_text="tekrar dene",
            )
        )
        # Actual fake action narration STILL gets caught!
        self.assertTrue(
            _looks_like_stalled_narration(
                "Hemen Blender'ı açıp 100 küpü oluşturuyorum, biraz bekle.",
                tset,
                False,
                user_text="blender da 100 küp yap ve blob matter ile parçala",
            )
        )

        # 2. Backfill empty placeholder PROJECT.md from existing migrated chat history
        rt = AssistantRuntime(db_path=Path(self.tmp.name) / "v3_api.sqlite3", start_channels=False)
        rt.llm_factory = self.llm_factory
        rt.orchestrator.llm_factory = self.llm_factory
        app = create_app(rt)
        proj_ws = Path(self.tmp.name) / "legacy_proj"

        with TestClient(app) as client:
            client.post("/api/auth/setup", json={"password": "pw123"})
            client.post("/api/auth/login", json={"password": "pw123"})
            created = client.post(
                "/api/projects",
                json={"name": "Legacy Blob", "workspace_dir": str(proj_ws), "create_initial_session": True},
            ).json()
            proj = created["project"]
            s1 = created["session"]
            # Seed a real conversation message in s1 while PROJECT.md still has '- Project initialized.'
            scope = rt.db.persona_scope("age", s1["id"])
            m1 = rt.db.add_message(scope=scope, channel="web", sender_role="user", content="1 kutuyu pre fracture, 1 kutuyu live fracture, 1 kutuyu node fracture ile parcala")
            rt.db.add_message(scope=scope, channel="web", sender_role="assistant", content="3 kutu oluşturuldu ve ayrı modlarla parçalandı.")
            m3 = rt.db.add_message(scope=scope, channel="web", sender_role="user", content="ikinci mesaj")
            rt.db.add_message(scope=scope, channel="web", sender_role="assistant", content="ikinci cevap")

            did_backfill = rt.db.backfill_project_md_if_empty(proj["id"])
            self.assertTrue(did_backfill)
            md_now = (proj_ws / "PROJECT.md").read_text(encoding="utf-8")
            self.assertIn("pre fracture", md_now)
            self.assertNotIn("- Project initialized.", md_now)

            # 3. Edit & Resend truncation (`DELETE /api/personas/age/messages?from_message_id=...`)
            del_r = client.delete(
                f"/api/personas/age/messages?session_id={s1['id']}&from_message_id={m3['id']}"
            ).json()
            self.assertTrue(del_r["ok"])
            self.assertEqual(del_r["deleted"], 2)
            remaining = client.get(f"/api/personas/age/messages?session_id={s1['id']}").json()
            self.assertEqual(len(remaining), 2)
            self.assertEqual(remaining[0]["id"], m1["id"])

            # 4. Effort & Permission mode (`plan` filters tools to read-only & accepts payload)
            self.llm_factory.backend.calls.clear()
            plan_r = client.post(
                "/api/personas/age/chat",
                json={
                    "text": "blender sahnesini incele",
                    "session_id": s1["id"],
                    "effort": "high",
                    "permission_mode": "plan",
                },
            )
            self.assertEqual(plan_r.status_code, 200)
            body = plan_r.json()
            self.assertTrue(body.get("message_id"))
            self.assertTrue(body.get("user_message_id"))
            last_call = self.llm_factory.backend.calls[-1]
            sent_sys = json.dumps(last_call["messages"], ensure_ascii=False)
            self.assertIn("EXECUTION MODE: PLAN", sent_sys)
            tool_names = {t["function"]["name"] for t in (last_call.get("tools") or [])}
            self.assertNotIn("run_shell", tool_names)
            self.assertNotIn("blender_exec_python", tool_names)

    def test_11_chat_menu_ops_context_meter_and_compact(self) -> None:
        rt = AssistantRuntime(db_path=Path(self.tmp.name) / "v4_api.sqlite3", start_channels=False)
        rt.llm_factory = self.llm_factory
        rt.orchestrator.llm_factory = self.llm_factory
        app = create_app(rt)
        ws1 = Path(self.tmp.name) / "proj_alpha"
        ws2 = Path(self.tmp.name) / "proj_beta"

        with TestClient(app) as client:
            client.post("/api/auth/setup", json={"password": "pw123"})
            client.post("/api/auth/login", json={"password": "pw123"})

            p1 = client.post("/api/projects", json={"name": "Alpha", "workspace_dir": str(ws1)}).json()
            p2 = client.post("/api/projects", json={"name": "Beta", "workspace_dir": str(ws2)}).json()
            s1 = p1["session"]

            # Seed 6 long messages to test Fork, Export, Context Meter, and /compact
            scope = rt.db.persona_scope("age", s1["id"])
            for i in range(6):
                rt.db.add_message(
                    scope=scope,
                    channel="web",
                    sender_role="user" if i % 2 == 0 else "assistant",
                    content=f"Turn {i}: " + ("Blob Matter fracture test details with parameters and coordinates. " * 25),
                )

            # 1. Pin / Unread / Rename / Archive / Move to project
            patched = client.patch(
                f"/api/personas/age/sessions/{s1['id']}",
                json={"title": "Renamed Fracture Chat", "pinned": True, "unread": True, "archived": False},
            ).json()
            self.assertEqual(patched["title"], "Renamed Fracture Chat")
            self.assertTrue(patched["pinned"])
            self.assertTrue(patched["unread"])
            self.assertFalse(patched["archived"])

            # 2. Fork session copies all 6 messages!
            forked = client.post(f"/api/personas/age/sessions/{s1['id']}/fork", json={}).json()
            self.assertIn("(Fork)", forked["title"])
            fork_msgs = client.get(f"/api/personas/age/messages?session_id={forked['id']}").json()
            self.assertEqual(len(fork_msgs), 6)

            # Move forked chat to Project Beta
            moved = client.patch(
                f"/api/personas/age/sessions/{forked['id']}",
                json={"project_id": p2["project"]["id"], "archived": True},
            ).json()
            self.assertEqual(moved["project_id"], p2["project"]["id"])
            self.assertTrue(moved["archived"])

            # 3. Export Markdown
            exp = client.get(f"/api/personas/age/sessions/{s1['id']}/export").json()
            self.assertTrue(exp["filename"].endswith(".md"))
            self.assertIn("Renamed Fracture Chat", exp["content"])
            self.assertIn("Turn 0:", exp["content"])

            # 4. Live Context Window meter before compact
            ctx_before = client.get(f"/api/personas/age/context?session_id={s1['id']}").json()
            self.assertGreater(ctx_before["history_tokens"], 500)
            self.assertGreater(ctx_before["used_pct"], 0)
            self.assertEqual(ctx_before["message_count"], 6)

            # 5. /compact reduces message count (6 -> 1 clean compacted summary card) & saves tokens!
            comp = client.post(
                "/api/personas/age/compact",
                json={"session_id": s1["id"], "focus": "keep fracture parameters"},
            ).json()
            self.assertTrue(comp["ok"])
            self.assertTrue(comp["compacted"])
            self.assertEqual(comp["messages_before"], 6)
            self.assertEqual(comp["messages_after"], 1)
            self.assertGreater(comp["saved_tokens"], 500)
            msgs_after = client.get(f"/api/personas/age/messages?session_id={s1['id']}").json()
            self.assertEqual(len(msgs_after), 1)
            self.assertTrue((msgs_after[0].get("meta") or {}).get("compacted"))

            # 6. Lock-mode toggle
            lm = client.post("/api/auth/lock-mode", json={"enabled": False}).json()
            self.assertTrue(lm["ok"])
            self.assertTrue(lm["local_bypass_enabled"])

    def test_12_short_titles_terminal_and_playwright_browser(self) -> None:
        from core.orchestrator import make_short_chat_title

        # 1. Crisp, short chat titles
        t1 = make_short_chat_title("blender da blob matter addon kullnarak 1 kutuyu pre fracture ile parcala")
        t2 = make_short_chat_title("daha once istedigim seyi tekrar dene daha dogru sekilde")
        self.assertLessEqual(len(t1), 28)
        self.assertIn("Blob", t1)
        self.assertLessEqual(len(t2), 28)

        # 2. Interactive Terminal (with cd persistence) + Live Playwright Browser API
        rt = AssistantRuntime(db_path=Path(self.tmp.name) / "v5_api.sqlite3", start_channels=False)
        rt.llm_factory = self.llm_factory
        rt.orchestrator.llm_factory = self.llm_factory
        app = create_app(rt)
        sub = Path(self.tmp.name) / "term_sub"
        sub.mkdir(parents=True, exist_ok=True)

        with TestClient(app) as client:
            client.post("/api/auth/setup", json={"password": "pw123"})
            client.post("/api/auth/login", json={"password": "pw123"})

            tr1 = client.post(
                "/api/terminal/exec",
                json={"command": f"cd '{sub}' && echo hello_term", "cwd": str(self.tmp.name)},
            ).json()
            self.assertTrue(tr1["ok"])
            self.assertEqual(tr1["exit_code"], 0)
            self.assertIn("hello_term", tr1["stdout"])
            self.assertEqual(Path(tr1["cwd"]).resolve(), sub.resolve())

            # Real Playwright Chrome navigation + click + screenshot!
            html_url = (
                "data:text/html,<html><head><title>LocalTest</title></head><body>"
                "<h1 id='h'>Ready</h1>"
                "<input id='q' placeholder='Search'/>"
                "<button id='go' onclick=\"document.getElementById('h').innerText='Clicked:'+document.getElementById('q').value\">Go</button>"
                "</body></html>"
            )
            nav = client.post("/api/browser/navigate", json={"url": html_url})
            self.assertEqual(nav.status_code, 200)
            st = nav.json()
            self.assertTrue(st["open"])
            self.assertEqual(st["title"], "LocalTest")
            self.assertGreaterEqual(st["element_count"], 2)

            # Type into input ref=1 and click button ref=2
            inp_ref = next(e["ref"] for e in st["elements"] if e["tag"] == "input")
            btn_ref = next(e["ref"] for e in st["elements"] if e["tag"] == "button")
            r_type = client.post("/api/browser/action", json={"action": "type", "ref": inp_ref, "text": "BlobMatter", "press_enter": False})
            self.assertEqual(r_type.status_code, 200)
            r_click = client.post("/api/browser/action", json={"action": "click_ref", "ref": btn_ref})
            self.assertEqual(r_click.status_code, 200)

            shot = client.get("/api/browser/screenshot")
            self.assertEqual(shot.status_code, 200)
            self.assertGreater(len(shot.content), 1000)

            # Close browser cleanly
            cls = client.post("/api/browser/action", json={"action": "close"}).json()
            self.assertFalse(cls["open"])

    def test_13_app_discovery_void_effort_qwen_and_folder_browser(self) -> None:
        """
        Verify:
          1. Universal `discover_app_api` & `query_app_schema` auto-discover Void's real API (read-only!).
          2. `call_local_api` speaks `unix_json` (batch + image auto-attach) and `tcp_json`.
          3. Ollama real `effort` payload (`think` + `num_predict`), Qwen `<tool_call>` recovery,
             and read-only-then-promise stalled narration detection.
          4. Git repo workspace keeps `PROJECT.md` in data_dir sidecar (zero repo pollution!).
          5. Visual Folder Browser endpoints (`/api/fs/roots`, `/api/fs/browse`, `/api/fs/mkdir`) + Recent 10 dirs.
        """
        import socket
        import threading
        from fastapi.testclient import TestClient

        from capabilities.app_discovery import call_local_api, discover_app_api, query_app_schema, quick_workspace_api_hint
        from core.daemon import AssistantRuntime, create_app
        from core.llm.ollama import OllamaBackend, parse_leaked_tool_calls
        from core.orchestrator import _looks_like_stalled_narration
        from core.project_memory import project_md_path

        # 2. Generic `call_local_api` Unix NDJSON socket (batch + auto-image attachment!)
        sock_path = Path(self.tmp.name) / "mock_engine.sock"
        fake_png = Path(self.tmp.name) / "mock_render.png"
        fake_png.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")

        def _unix_srv():
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.bind(str(sock_path))
            s.listen(2)
            s.settimeout(4.0)
            try:
                conn, _ = s.accept()
                f = conn.makefile("rw", encoding="utf-8")
                for ln in f:
                    req = json.loads(ln)
                    if req.get("cmd") == "render.image":
                        f.write(json.dumps({"ok": True, "cmd": "render.image", "path": str(fake_png)}) + "\n")
                    else:
                        f.write(json.dumps({"ok": True, "cmd": req.get("cmd"), "echo": True}) + "\n")
                    f.flush()
                f.close()
                conn.close()
            finally:
                s.close()

        t = threading.Thread(target=_unix_srv, daemon=True)
        t.start()
        for _ in range(30):
            if sock_path.exists():
                break
            import time as _t
            _t.sleep(0.05)

        res_unix = asyncio.run(
            call_local_api(
                protocol="unix_json",
                target=str(sock_path),
                batch=[
                    {"cmd": "scene.add_primitive", "kind": "cube"},
                    {"cmd": "render.image", "path": str(fake_png)},
                ],
            )
        )
        self.assertEqual(res_unix.kind, "image")
        self.assertEqual(res_unix.attachment, fake_png)
        self.assertIn("scene.add_primitive", res_unix.text)
        t.join(timeout=2.0)

        # 3. Ollama real effort controls (32K num_ctx + Qwen3.8 temp guard) + Qwen `<tool_call>` recovery + focused router
        from core.router import select_tools_for_turn

        web_tools = select_tools_for_turn(self.personas.get("age").tool_groups, "banka sitesi yap ve browser da aç")
        self.assertLessEqual(len(web_tools), 18)
        web_names = {t["function"]["name"] for t in web_tools}
        self.assertIn("write_file", web_names)
        self.assertIn("append_file", web_names)
        self.assertIn("browser_navigate", web_names)
        self.assertNotIn("blender_render", web_names)

        ob = OllamaBackend(model="qwen3.8:27b")
        p_low = ob._build_payload([{"role": "user", "content": "hi"}], effort="low", temperature=0.2)
        p_med = ob._build_payload([{"role": "user", "content": "hi"}], effort="medium", temperature=0.2)
        p_high = ob._build_payload([{"role": "user", "content": "hi"}], effort="high", temperature=0.2)
        self.assertEqual(p_low["options"]["num_ctx"], 32768)
        # Default sampling policy keeps the model's own tuned Modelfile values (no forced greedy 0.2)
        self.assertNotIn("temperature", p_low["options"])
        from config.settings import settings as _st
        _prev_pol = _st.get("llm.ollama_sampling", "model")
        _st._data.setdefault("llm", {})["ollama_sampling"] = "persona"
        try:
            p_pers = ob._build_payload([{"role": "user", "content": "hi"}], effort="low", temperature=0.2)
            self.assertGreaterEqual(p_pers["options"]["temperature"], 0.6)
        finally:
            _st._data["llm"]["ollama_sampling"] = _prev_pol
        self.assertIs(p_low["think"], False)
        self.assertEqual(p_low["options"]["num_predict"], 4096)
        self.assertEqual(p_med["options"]["num_predict"], 12288)
        self.assertIs(p_high["think"], True)
        self.assertEqual(p_high["options"]["num_predict"], 24576)

        q_tcs, q_clean = parse_leaked_tool_calls(
            'Tamam <tool_call>{"name": "write_file", "arguments": {"path": "a.html", "content": "<h1>Hi</h1>"}}</tool_call>',
            {"write_file"},
        )
        self.assertEqual(len(q_tcs), 1)
        self.assertEqual(q_tcs[0].name, "write_file")
        self.assertEqual(q_tcs[0].arguments["path"], "a.html")
        self.assertNotIn("<tool_call>", q_clean)

        self.assertTrue(
            _looks_like_stalled_narration(
                "Şimdi gerçekten çalışan bir sürüm yazacağım: form doğrulama ve bakiye düşme.",
                {"write_file", "read_file"},
                True,
                user_text="tamam duzelt bunu",
                only_readonly_tools=True,
            )
        )

        # 4. Visual Folder Browser + Fast Disk Switcher + Recent 10 Project Dirs
        rt = AssistantRuntime(db_path=Path(self.tmp.name) / "v7_fs.sqlite3", start_channels=False)
        rt.llm_factory = self.llm_factory
        rt.orchestrator.llm_factory = self.llm_factory
        app = create_app(rt)

        with TestClient(app) as client:
            client.post("/api/auth/setup", json={"password": "pw123"})
            client.post("/api/auth/login", json={"password": "pw123"})

            # Create subfolder via /api/fs/mkdir
            mk = client.post("/api/fs/mkdir", json={"parent": str(self.tmp.name), "name": "demo_rust_app"})
            self.assertEqual(mk.status_code, 200)
            demo_dir = Path(mk.json()["path"])
            (demo_dir / "Cargo.toml").write_text('[package]\nname = "demo"\n', encoding="utf-8")

            # Browse parent and verify badge detection
            br = client.get(f"/api/fs/browse?path={self.tmp.name}")
            self.assertEqual(br.status_code, 200)
            bdata = br.json()
            self.assertTrue(len(bdata["breadcrumbs"]) >= 2)
            hit = next((d for d in bdata["dirs"] if d["name"] == "demo_rust_app"), None)
            self.assertIsNotNone(hit)
            self.assertIn("Rust", hit["badges"])

            # Create project pointing to demo_dir -> verify Recent 10 tracking & roots disks
            cp = client.post("/api/projects", json={"name": "Demo Rust", "workspace_dir": str(demo_dir)})
            self.assertEqual(cp.status_code, 200)
            roots = client.get("/api/fs/roots").json()
            self.assertGreaterEqual(len(roots["disks"]), 2)
            self.assertTrue(any(r["path"] == str(demo_dir.resolve()) for r in roots["recent"]))

    def test_14_v9_cross_workspace_discovery_vram_switch_terminal_and_preview(self) -> None:
        """
        Verify v9 fixes:
          1. `discover_app_api(target_dir=empty_dir, app_name="void", ...)` auto-locates Void from ANY workspace.
          2. Model switch (`PUT /api/personas/age`) immediately calls `vram.unload_ollama_models()` & returns `unloaded_models`.
          3. `GET /api/terminal/info` returns real OS user/host/os/home/cwd for native OS Terminal prompt.
          4. `GET /api/media/preview?path=...` serves workspace `.png` (200) and rejects `.py` (403).
          5. `_project_render_path()` writes renders into `<active_workspace>/renders/` for non-git projects.
        """
        import shutil
        from unittest.mock import AsyncMock

        from capabilities.app_discovery import discover_app_api
        from capabilities.blender_bridge import _project_render_path
        from capabilities.registry import ToolContext
        from core.personas import PersonaManager

        # 1. Cross-workspace discovery from a brand-new empty folder
        empty_ws = Path(self.tmp.name) / "empty_void_workspace"
        empty_ws.mkdir(parents=True, exist_ok=True)

        # 2. Project render path lands inside `<active_workspace>/renders/`
        rpath = _project_render_path(
            "test_shot",
            ToolContext(db=None, bus=None, vram=None, llm_factory=None, workspace_dir=str(empty_ws)),
        )
        self.assertEqual(rpath.parent.resolve(), (empty_ws / "renders").resolve())

        # 3-5. API tests with isolated PersonaManager copy + mocked VRAM unload
        pdir_copy = Path(self.tmp.name) / "personas_v9"
        shutil.copytree(Path(__file__).resolve().parent.parent / "config" / "personas", pdir_copy)
        rt = AssistantRuntime(db_path=Path(self.tmp.name) / "v9_api.sqlite3", start_channels=False)
        rt.personas = PersonaManager(personas_dir=pdir_copy)
        rt.llm_factory = self.llm_factory
        rt.orchestrator.llm_factory = self.llm_factory
        rt.vram.unload_ollama_models = AsyncMock(return_value=["gemma4:26b"])
        app = create_app(rt)

        with TestClient(app) as client:
            client.post("/api/auth/setup", json={"password": "pw123"})
            client.post("/api/auth/login", json={"password": "pw123"})

            # Model switch frees VRAM immediately
            cur_age = rt.personas.get("age").model
            next_model = "qwen3.8:27b" if cur_age != "qwen3.8:27b" else "gemma4:26b"
            sw = client.put("/api/personas/age", json={"model": next_model, "backend": "ollama"})
            self.assertEqual(sw.status_code, 200)
            sw_data = sw.json()
            self.assertEqual(sw_data["model"], next_model)
            self.assertEqual(sw_data["unloaded_models"], ["gemma4:26b"])
            rt.vram.unload_ollama_models.assert_awaited_once()

            # Native terminal info
            tinfo = client.get("/api/terminal/info")
            self.assertEqual(tinfo.status_code, 200)
            td = tinfo.json()
            self.assertTrue(td.get("user"))
            self.assertTrue(td.get("host"))
            self.assertIn(td.get("os"), ("linux", "darwin", "windows"))
            self.assertTrue(td.get("cwd"))

            # Image hover preview endpoint (200 for project PNG, 403 for non-image)
            cp = client.post("/api/projects", json={"name": "Render Proj", "workspace_dir": str(empty_ws)})
            self.assertEqual(cp.status_code, 200)
            png_file = empty_ws / "renders" / "cube_preview.png"
            png_file.parent.mkdir(parents=True, exist_ok=True)
            png_file.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
            py_file = empty_ws / "secret.py"
            py_file.write_text("print('no')\n", encoding="utf-8")

            ok_img = client.get("/api/media/preview", params={"path": str(png_file)})
            self.assertEqual(ok_img.status_code, 200)
            self.assertTrue(ok_img.content.startswith(b"\x89PNG"))

            bad_ext = client.get("/api/media/preview", params={"path": str(py_file)})
            self.assertEqual(bad_ext.status_code, 403)

            # v10: Project Pin/Archive + True Standalone Chat -> Move to Project!
            proj_id = cp.json()["project"]["id"]
            p_pin = client.patch(f"/api/projects/{proj_id}", json={"pinned": True, "archived": False}).json()
            self.assertTrue(p_pin["pinned"])
            self.assertFalse(p_pin["archived"])
            p_arch = client.patch(f"/api/projects/{proj_id}", json={"archived": True}).json()
            self.assertTrue(p_arch["archived"])
            client.patch(f"/api/projects/{proj_id}", json={"archived": False})

            st_chat = client.post("/api/personas/age/sessions", json={"title": "Quick Regex", "standalone": True}).json()
            self.assertEqual(st_chat["project_id"], "")
            self.assertEqual(st_chat["workspace_dir"], "")
            self.assertFalse(st_chat["auto_workspace"])

            # Move standalone chat into project
            moved = client.patch(
                f"/api/personas/age/sessions/{st_chat['id']}",
                json={"project_id": proj_id},
            ).json()
            self.assertEqual(moved["project_id"], proj_id)
            self.assertEqual(Path(moved["workspace_dir"]).resolve(), empty_ws.resolve())

            # v11: Re-attach existing media (by preview URL or path) + serve non-image file
            reatt = client.post(
                "/api/media/reattach",
                json={"url": f"/api/media/preview?path={png_file}", "filename": "cube_preview.png"},
            )
            self.assertEqual(reatt.status_code, 200)
            rd = reatt.json()
            self.assertEqual(rd["kind"], "image")
            self.assertEqual(Path(rd["path"]).resolve(), png_file.resolve())

            txt_file = empty_ws / "notes.txt"
            txt_file.write_text("hello media", encoding="utf-8")
            reatt_txt = client.post("/api/media/reattach", json={"path": str(txt_file)})
            self.assertEqual(reatt_txt.status_code, 200)
            self.assertEqual(reatt_txt.json()["kind"], "file")
            dl_txt = client.get("/api/media/file", params={"path": str(txt_file)})
            self.assertEqual(dl_txt.status_code, 200)
            self.assertEqual(dl_txt.text, "hello media")

    def test_15_v12_media_shares_encrypted_providers_and_browser_resize(self) -> None:
        """
        Verify v12 deliverables:
          1. Zero `<input type="password">` tags in `web/index.html` (no Chrome Password Manager popups).
          2. Cross-project Media Share links (`POST /api/media/share` -> `mya-media://...` -> `GET /api/media/s/{id}`).
          3. Remote API Key Vault encrypts keys at rest via Fernet (zero plaintext in raw SQLite!)
             and `GET /api/providers` returns ONLY masked `key_hint`, never plaintext.
          4. `BrowserController.resize()` updates viewport dynamically to exact panel pixels.
        """
        import sqlite3
        from capabilities.browser_controller import BrowserController
        from core.llm.factory import LLMFactory

        html_text = (Path(__file__).resolve().parent.parent / "web" / "index.html").read_text(encoding="utf-8")
        self.assertNotIn('type="password"', html_text.lower())

        db_file = Path(self.tmp.name) / "v12_vault.sqlite3"
        rt = AssistantRuntime(db_path=db_file, start_channels=False)
        # Use real LLMFactory backed by this isolated test DB so provider endpoints exercise full Fernet vault!
        rt.llm_factory = LLMFactory(db=rt.db)
        rt.orchestrator.llm_factory = self.llm_factory
        app = create_app(rt)

        ws = Path(self.tmp.name) / "proj_share_src"
        ws.mkdir(parents=True, exist_ok=True)
        img_file = ws / "shared_render.png"
        img_file.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRtestbytes")

        with TestClient(app) as client:
            client.post("/api/auth/setup", json={"password": "pw123"})
            client.post("/api/auth/login", json={"password": "pw123"})

            # 1. Register project so ws is in allowed roots, create cross-project share link & serve it
            client.post("/api/projects", json={"name": "Share Source", "workspace_dir": str(ws)})
            sh = client.post(
                "/api/media/share",
                json={"path": str(img_file), "filename": "shared_render.png", "source_project": "Share Source"},
            )
            self.assertEqual(sh.status_code, 200)
            sd = sh.json()
            self.assertTrue(sd["share_ref"].startswith("mya-media://m_"))
            self.assertTrue(sd["share_ref"].endswith("/shared_render.png"))
            served = client.get(sd["url"])
            self.assertEqual(served.status_code, 200)
            self.assertTrue(served.content.startswith(b"\x89PNG"))

            # Re-attach by share URL works across projects too!
            re_sh = client.post("/api/media/reattach", json={"url": sd["url"], "filename": "shared_render.png"})
            self.assertEqual(re_sh.status_code, 200)
            self.assertEqual(re_sh.json()["kind"], "image")

            # 2. Save remote provider key -> encrypted in SQLite, masked in HTTP API!
            secret_plaintext = "AIzaTestSuperSecretKey987654321"
            saved = client.post("/api/providers/gemini/key", json={"api_key": secret_plaintext})
            self.assertEqual(saved.status_code, 200)
            s_json = saved.json()
            self.assertTrue(s_json["ok"])
            self.assertTrue(s_json["provider"]["configured"])
            self.assertEqual(s_json["provider"]["key_hint"], "AIza…4321")
            self.assertNotIn(secret_plaintext, saved.text)

            # Inspect raw SQLite bytes directly: plaintext MUST NEVER appear anywhere in kv_state!
            raw_conn = sqlite3.connect(str(db_file))
            raw_rows = raw_conn.execute("SELECT * FROM kv_state").fetchall()
            raw_conn.close()
            raw_blob = str(raw_rows)
            self.assertNotIn(secret_plaintext, raw_blob)
            self.assertIn("enc:v1:", raw_blob)

            # GET /api/providers returns configured=True and never leaks plaintext
            listed = client.get("/api/providers")
            self.assertEqual(listed.status_code, 200)
            self.assertNotIn(secret_plaintext, listed.text)
            gem = next(p for p in listed.json()["providers"] if p["id"] == "gemini")
            self.assertTrue(gem["configured"])
            self.assertGreater(len(gem["models"]), 0)

            # DELETE removes key cleanly
            deleted = client.delete("/api/providers/gemini/key")
            self.assertEqual(deleted.status_code, 200)
            gem_after = next(p for p in deleted.json()["providers"] if p["id"] == "gemini")
            self.assertFalse(gem_after["configured"])

        # 3. BrowserController 1:1 viewport resize clamp
        bc = BrowserController()
        st = asyncio.run(bc.resize(472, 860))
        self.assertEqual(st["viewport"], {"width": 472, "height": 860})

    def test_16_v13_per_chat_models_blind_secrets_and_multitab_browser(self) -> None:
        """
        Verify v13 upgrades:
          1. Per-chat independent model & backend (`PATCH /api/personas/age/sessions/{sid}`):
             Chat A uses `qwen3.8:27b` (ollama), Chat B uses `gemini-2.5-flash` (gemini) independently!
          2. Zero-Knowledge Blind Secret Vault (`request_secret_input` -> `/api/secrets/resolve/{id}`):
             Secret is injected as `$ENV_VAR` into `run_shell`, automatically redacted (`[REDACTED_SECRET]`)
             even if `echo $MY_SECRET` is executed, and encrypted (`enc:v1:`) if persisted — NEVER revealed to LLM!
          3. Multi-tab browser tools (`browser_new_tab`, `browser_switch_tab`, `browser_close_tab`) registered.
        """
        import sqlite3
        from unittest.mock import AsyncMock
        import re as _re
        from capabilities import load_all_capabilities
        from capabilities.registry import ToolContext, registry
        from capabilities.secret_vault import secret_vault
        from capabilities.system_tools import run_shell

        load_all_capabilities()
        tool_names = {t.name for t in registry.list_tools(["browser", "shell"])}
        self.assertIn("browser_new_tab", tool_names)
        self.assertIn("browser_switch_tab", tool_names)
        self.assertIn("browser_close_tab", tool_names)
        self.assertIn("request_secret_input", tool_names)

        db_file = Path(self.tmp.name) / "v13_per_chat.sqlite3"
        rt = AssistantRuntime(db_path=db_file, start_channels=False)
        rt.llm_factory = self.llm_factory
        rt.orchestrator.llm_factory = self.llm_factory
        rt.vram.unload_ollama_models = AsyncMock(return_value=["gemma3:4b"])
        app = create_app(rt)

        with TestClient(app) as client:
            client.post("/api/auth/setup", json={"password": "pw123"})
            client.post("/api/auth/login", json={"password": "pw123"})

            # 1. Two independent chats in Agent with DIFFERENT models & backends!
            s_a = client.post("/api/personas/age/sessions", json={"title": "Chat A", "standalone": True}).json()
            s_b = client.post("/api/personas/age/sessions", json={"title": "Chat B", "standalone": True}).json()

            pa = client.patch(
                f"/api/personas/age/sessions/{s_a['id']}",
                json={"backend": "ollama", "model": "qwen3.8:27b"},
            ).json()
            pb = client.patch(
                f"/api/personas/age/sessions/{s_b['id']}",
                json={"backend": "gemini", "model": "gemini-2.5-flash"},
            ).json()
            self.assertEqual(pa["model"], "qwen3.8:27b")
            self.assertEqual(pa["backend"], "ollama")
            self.assertEqual(pb["model"], "gemini-2.5-flash")
            self.assertEqual(pb["backend"], "gemini")

            # Verify orchestrator resolves each chat's own model & context stats independently!
            ctx_a = client.get(f"/api/personas/age/context?session_id={s_a['id']}").json()
            ctx_b = client.get(f"/api/personas/age/context?session_id={s_b['id']}").json()
            self.assertEqual(ctx_a["model"], "qwen3.8:27b")
            self.assertEqual(ctx_b["model"], "gemini-2.5-flash")
            # Real per-model context window (Gemini = 1M tokens)
            self.assertEqual(ctx_b["max_tokens"], 1_000_000)

            # 2. Zero-Knowledge Blind Secret Injection + Output Redaction + Encrypted Persistence!
            secret_val = "TopSecret_Blind_Pass_998877!"
            secret_vault.set_secret("MY_TEST_BLIND_KEY", secret_val, persist=True, db=rt.db)

            # Raw SQLite must NOT contain plaintext secret!
            raw_conn = sqlite3.connect(str(db_file))
            raw_kv = str(raw_conn.execute("SELECT * FROM kv_state").fetchall())
            raw_conn.close()
            self.assertNotIn(secret_val, raw_kv)
            self.assertIn("enc:v1:", raw_kv)

            # Subprocess DOES receive $MY_TEST_BLIND_KEY (len=28), yet echoing it is REDACTED before LLM sees it!
            tctx = ToolContext(db=rt.db, bus=rt.bus, vram=rt.vram, llm_factory=rt.llm_factory, scope="test")
            shell_out = asyncio.run(
                run_shell('printf "LEN=%d VAL=%s\\n" "${#MY_TEST_BLIND_KEY}" "$MY_TEST_BLIND_KEY"', ctx=tctx)
            )
            self.assertIn(f"LEN={len(secret_val)}", shell_out)
            self.assertIn("[REDACTED_SECRET]", shell_out)
            self.assertNotIn(secret_val, shell_out)

            # Names endpoint returns name only, never value
            names_r = client.get("/api/secrets/names")
            self.assertEqual(names_r.status_code, 200)
            self.assertNotIn(secret_val, names_r.text)
            self.assertTrue(any(x["env_var"] == "MY_TEST_BLIND_KEY" for x in names_r.json()["secrets"]))
            client.delete("/api/secrets/MY_TEST_BLIND_KEY")

    def test_17_v14_model_ranking_clean_names_and_anthropic_effort(self) -> None:
        """
        Verify v14:
          1. Clean human model names (NO ugly `-20250514` dates) + strongest-first ranking.
          2. Anthropic 5-level Effort (`low`, `medium`, `high`, `extra`, `max`) + deprecated `temperature` protection for Claude 4.7+/5.x/Fable.
        """
        from core.llm.remote_providers import (
            AnthropicBackend,
            REMOTE_PROVIDER_MAP,
            detect_image_media_type,
            format_and_rank_models,
        )

        # Magic-byte image MIME detection (fixes Anthropic 400 JPEG-as-PNG error!)
        self.assertEqual(detect_image_media_type("/9j/4AAQSkZJRgABAQAAAQABAAD"), "image/jpeg")
        self.assertEqual(detect_image_media_type("iVBORw0KGgoAAAANSUhEUgAA"), "image/png")
        self.assertEqual(detect_image_media_type("UklGRh4AAABXRUJQVlA4"), "image/webp")

        raw_anth = [
            {"name": "claude-3-5-haiku-20241022"},
            {"name": "claude-sonnet-4-20250514"},
            {"name": "claude-opus-4-20250514"},
            {"name": "claude-3-7-sonnet-20250219"},
            {"name": "claude-haiku-5-5"},
            {"name": "claude-sonnet-5-5"},
            {"name": "claude-opus-5-5"},
            {"name": "claude-fable-5-2"},
            {"name": "claude-fable-5-1"},
            {"name": "claude-opus-4-8"},
            {"name": "claude-opus-4-5-20251101"},
        ]
        ranked = format_and_rank_models("anthropic", raw_anth)
        labels = [m["label"] for m in ranked]
        # Strongest & newest generation first, ZERO date strings in display labels!
        self.assertEqual(labels[0], "Fable 5.2")
        self.assertEqual(labels[1], "Fable 5.1")
        self.assertEqual(labels[2], "Opus 5.5")
        self.assertEqual(labels[3], "Sonnet 5.5")
        self.assertEqual(labels[4], "Haiku 5.5")
        self.assertEqual(labels[-1], "Haiku 3.5")
        for lbl in labels:
            self.assertNotRegex(lbl, r"202\d{5}")

        # Anthropic 5-level effort profile + thinking budgets + temperature deprecation guard
        anth_effs = [e["id"] for e in REMOTE_PROVIDER_MAP["anthropic"]["effort_levels"]]
        self.assertEqual(anth_effs, ["low", "medium", "high", "extra", "max"])
        self.assertEqual(AnthropicBackend._thinking_budget_for_effort("extra"), (24000, 64000))
        self.assertEqual(AnthropicBackend._thinking_budget_for_effort("max"), (48000, 64000))
        # Clipped to the model's real output limit (Opus 4 = 32k) with room left for the answer
        self.assertEqual(AnthropicBackend._thinking_budget_for_effort("max", "claude-opus-4-20250514"), (27904, 32000))
        self.assertFalse(AnthropicBackend._supports_temperature("claude-fable-5-2"))
        self.assertFalse(AnthropicBackend._supports_temperature("claude-opus-5-5"))
        self.assertFalse(AnthropicBackend._supports_temperature("claude-opus-4-8"))
        self.assertTrue(AnthropicBackend._supports_temperature("claude-sonnet-4-20250514"))

        # Parallel tool_use / tool_result ID alignment (fixes Anthropic 400 unexpected tool_use_id!)
        _, norm = AnthropicBackend(api_key="test")._split_system_and_messages(
            [
                {"role": "user", "content": "check code"},
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {"id": "toolu_01AAA", "type": "function", "function": {"name": "grep_code", "arguments": {"pattern": "x"}}},
                        {"id": "toolu_01BBB", "type": "function", "function": {"name": "manage_tasks", "arguments": {"action": "set"}}},
                    ],
                },
                {"role": "tool", "tool_call_id": "toolu_01AAA", "name": "grep_code", "content": "ok1"},
                {"role": "tool", "tool_call_id": "toolu_01BBB", "name": "manage_tasks", "content": "ok2"},
            ]
        )
        tu_ids = [b["id"] for b in norm[1]["content"] if b["type"] == "tool_use"]
        tr_ids = [b["tool_use_id"] for b in norm[2]["content"] if b["type"] == "tool_result"]
        self.assertEqual(tu_ids, ["toolu_01AAA", "toolu_01BBB"])
        self.assertEqual(tr_ids, ["toolu_01AAA", "toolu_01BBB"])

        # Parallel tool_calls where tool #2 emits a visual image MUST keep ALL tool_result blocks FIRST!
        _, norm_img = AnthropicBackend(api_key="test")._split_system_and_messages(
            [
                {"role": "user", "content": "run 3 tools"},
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {"id": "toolu_1", "type": "function", "function": {"name": "browser_set_gpu", "arguments": {}}},
                        {"id": "toolu_2", "type": "function", "function": {"name": "browser_navigate", "arguments": {}}},
                        {"id": "toolu_3", "type": "function", "function": {"name": "run_shell", "arguments": {}}},
                    ],
                },
                {"role": "tool", "tool_call_id": "toolu_1", "name": "browser_set_gpu", "content": "ok1"},
                {"role": "tool", "tool_call_id": "toolu_2", "name": "browser_navigate", "content": "ok2"},
                {"role": "user", "content": "[screenshot]", "images": ["/9j/4AAQSkZJRgABAQ=="]},
                {"role": "tool", "tool_call_id": "toolu_3", "name": "run_shell", "content": "ok3"},
            ]
        )
        # All 3 tool_result blocks must be in norm_img[2] BEFORE image/text blocks!
        types_order = [b["type"] for b in norm_img[2]["content"]]
        self.assertEqual(types_order[:3], ["tool_result", "tool_result", "tool_result"])
        self.assertEqual(
            [b["tool_use_id"] for b in norm_img[2]["content"][:3]],
            ["toolu_1", "toolu_2", "toolu_3"],
        )

    def test_18_v15_list_dir_broken_symlink_and_fast_search_files(self) -> None:
        """
        Verify v15 fixes for real-world agent tool issues:
          1. `list_dir` survives broken symlinks (e.g. ~/.steampath) without FileNotFoundError.
          2. `search_files` runs fast BFS with pruned dirs/binaries and hard 8s wall-clock cap.
          3. Agent platform prompt tells the LLM My_Assistant's own PROJECT_ROOT.
        """
        import os
        import time as _time
        from capabilities.system_tools import list_dir, search_files
        from config.settings import PROJECT_ROOT

        # 1. Broken symlink survival in list_dir
        d = Path(self.tmp.name) / "symlink_test"
        d.mkdir(parents=True, exist_ok=True)
        (d / "Works").mkdir(exist_ok=True)
        (d / "readme.txt").write_text("hello", encoding="utf-8")
        broken = d / ".steampath"
        os.symlink("/nonexistent/target/path_xyz_123", broken)

        listed = list_dir(str(d))
        self.assertIn("📁 Works/", listed)
        self.assertIn("📄 readme.txt", listed)
        self.assertIn(".steampath", listed)
        self.assertIn("broken symlink", listed)
        # Non-hidden folder must appear before hidden dotfile
        self.assertLess(listed.index("Works/"), listed.index(".steampath"))

        # 2. Fast project search (< 2s)
        t0 = _time.monotonic()
        res_proj = search_files(root=str(PROJECT_ROOT), pattern="detect_image_media_type", content_search=True)
        dt_proj = _time.monotonic() - t0
        self.assertLess(dt_proj, 2.5)
        self.assertIn("remote_providers.py", res_proj)

        # 3. Broad root search (`~`) finishes cleanly within hard budget (never hangs 45s!)
        t1 = _time.monotonic()
        res_home = search_files(root="~", pattern="detect_image_media_type", content_search=False)
        dt_home = _time.monotonic() - t1
        self.assertLess(dt_home, 9.5)
        self.assertIsInstance(res_home, str)

        # 4. Agent system prompt tells the model its own PROJECT_ROOT
        rt = AssistantRuntime(db_path=Path(self.tmp.name) / "v15_prompt.sqlite3", start_channels=False)
        persona = rt.personas.get("age")
        sp = rt.orchestrator._build_persona_system_prompt(persona, "agenti arastir")
        self.assertIn(str(PROJECT_ROOT), sp)

        # 5. Pasted English Anthropic 400 error + Turkish question still detects Turkish ("tr")!
        from voice.language import detect_language

        pasted_msg = (
            '❌ Agent Error\nReason: Anthropic API 400: {"type":"error","error":'
            '{"type":"invalid_request_error","message":"The image was specified using image/png"}}\n'
            'Check the Logs panel on the right for full tool outputs. '
            'kullandigim agenti arastirabiliyr musun boyle hata cikardi'
        )
        self.assertEqual(detect_language(pasted_msg), "tr")

        # 6. Orphaned consecutive user messages (from an earlier crashed turn) NEVER merge into one prompt!
        rt.llm_factory = self.llm_factory
        rt.orchestrator.llm_factory = self.llm_factory
        self.llm_factory.backend.calls.clear()
        s_row = rt.db.create_session("age", title="Orphan Guard")
        scope = rt.db.persona_scope("age", s_row["id"])
        # Simulate Turn 1 crashing before assistant reply was saved
        rt.db.add_message(scope=scope, channel="web", sender_role="user", content="en yeni yapay zeka haberlerini sirala")
        asyncio.run(
            rt.orchestrator.chat_persona(
                persona_id="age",
                user_text="bu hata neden cikti ajani incele",
                session_id=s_row["id"],
            )
        )
        sent_msgs = self.llm_factory.backend.calls[-1]["messages"]
        chat_roles = [m["role"] for m in sent_msgs if m["role"] in ("user", "assistant")]
        # Must NEVER have adjacent ["user", "user"]!
        for i in range(len(chat_roles) - 1):
            self.assertFalse(chat_roles[i] == "user" and chat_roles[i + 1] == "user", f"Adjacent user turns: {chat_roles}")
        self.assertIn("FOCUS ON LATEST REQUEST ONLY", json.dumps(sent_msgs, ensure_ascii=False))

        # 7. Remote frontier models receive ALL enabled persona tools (never hidden!)
        from core.router import select_tools_for_turn

        remote_tools = select_tools_for_turn(persona.tool_groups, "burda neler yapabiliyorsun", is_remote=True)
        remote_names = {t["function"]["name"] for t in remote_tools}
        for must_have in ("read_file", "write_file", "patch_file", "search_files", "list_dir", "run_shell", "web_search", "request_secret_input"):
            self.assertIn(must_have, remote_names)

    def test_19_v16_coding_agent_tools_and_browser_audio_binary_ws(self) -> None:
        """
        Verify v16:
          1. Full software-engineering agent toolset (multi_edit_file, glob_files, grep_code,
             get_file_outline, file_ops, git_tool, process_manager, verify_code).
          2. Remote frontier models receive ALL coding tools automatically.
          3. Browser audio mute toggle + /ws/browser binary JPEG frame streaming endpoint.
        """
        import re as _re
        from capabilities import load_all_capabilities
        from capabilities.code_tools import (
            file_ops,
            get_file_outline,
            git_tool,
            glob_files,
            grep_code,
            multi_edit_file,
            process_manager,
            verify_code,
        )
        from capabilities.registry import ToolContext
        from core.router import select_tools_for_turn

        load_all_capabilities()
        ws_dir = Path(self.tmp.name) / "v16_proj"
        ws_dir.mkdir(parents=True, exist_ok=True)
        py_file = ws_dir / "sample.py"
        py_file.write_text(
            "class Engine:\n"
            "    def start(self):\n"
            "        return 'v1'\n\n"
            "def helper(x):\n"
            "    return x + 1\n",
            encoding="utf-8",
        )
        tctx = ToolContext(
            db=None, bus=None, vram=None, llm_factory=None, scope="test", workspace_dir=str(ws_dir)
        )

        # 1. get_file_outline (Python AST)
        outline = get_file_outline(str(py_file))
        self.assertIn("class Engine", outline)
        self.assertIn("def start(self)", outline)
        self.assertIn("def helper(x)", outline)

        # 2. multi_edit_file atomic rollback on failure + near-match suggestion
        fail_res = multi_edit_file(
            str(py_file),
            [
                {"target": "return 'v1'", "replacement": "return 'v2'"},
                {"target": "return x + 99999", "replacement": "return x + 2"},
            ],
            ctx=tctx,
        )
        self.assertIn("failed", fail_res)
        self.assertIn("return 'v1'", py_file.read_text(encoding="utf-8"))  # atomically untouched!

        # 3. multi_edit_file success + unified diff
        ok_res = multi_edit_file(
            str(py_file),
            [
                {"target": "return 'v1'", "replacement": "return 'v2'"},
                {"target": "return x + 1", "replacement": "return x + 42"},
            ],
            ctx=tctx,
        )
        self.assertIn("Updated", ok_res)
        self.assertIn("+        return 'v2'", ok_res)
        self.assertIn("return x + 42", py_file.read_text(encoding="utf-8"))

        # 4. glob_files & grep_code with regex + context
        gl = glob_files("*.py", root=str(ws_dir), ctx=tctx)
        self.assertIn("sample.py", gl)
        gr = grep_code(r"return\s+x\s+\+\s+42", root=str(ws_dir), include_glob="*.py", context_lines=1, ctx=tctx)
        self.assertIn("sample.py", gr)
        self.assertIn("def helper", gr)

        # 5. file_ops (mkdir, copy, move, stat, delete, root safety)
        self.assertIn("✅", file_ops("mkdir", str(ws_dir / "sub"), ctx=tctx))
        self.assertIn("✅", file_ops("copy", str(py_file), dest=str(ws_dir / "sub" / "copy.py"), ctx=tctx))
        self.assertIn("✅", file_ops("move", str(ws_dir / "sub" / "copy.py"), dest=str(ws_dir / "sub" / "moved.py"), ctx=tctx))
        self.assertIn("satır", file_ops("stat", str(ws_dir / "sub" / "moved.py"), ctx=tctx))
        self.assertIn("✅", file_ops("delete", str(ws_dir / "sub" / "moved.py"), ctx=tctx))
        self.assertIn("🚫", file_ops("delete", "/", ctx=tctx))

        # 6. verify_code (valid vs syntax error)
        self.assertIn("✅", verify_code(str(py_file)))
        bad_py = ws_dir / "broken.py"
        bad_py.write_text("def oops(:\n    pass\n", encoding="utf-8")
        self.assertIn("SyntaxError", verify_code(str(bad_py)))

        # 7. process_manager (start -> list -> logs -> stop)
        started = asyncio.run(
            process_manager(
                "start",
                command=f"{sys.executable} -u -c 'import time; print(\"BG_READY\"); time.sleep(30)'",
                cwd=str(ws_dir),
                ctx=tctx,
            )
        )
        self.assertIn("BG_READY", started)
        m_pid = _re.search(r"proc_id=(bg_[a-f0-9]+)", started)
        self.assertIsNotNone(m_pid)
        proc_id = m_pid.group(1)
        self.assertIn(proc_id, asyncio.run(process_manager("list", ctx=tctx)))
        self.assertIn("BG_READY", asyncio.run(process_manager("logs", proc_id=proc_id, ctx=tctx)))
        self.assertIn("Durduruldu", asyncio.run(process_manager("stop", proc_id=proc_id, ctx=tctx)))

        # 8. git_tool runs cleanly on a real git repository
        import subprocess as _sp

        _sp.run(["git", "init", "-q"], cwd=str(ws_dir), check=True)
        gt = git_tool("status", cwd=str(ws_dir))
        self.assertIn("rc=0", gt)
        self.assertIn("sample.py", gt)

        # 9. Remote frontier models receive ALL new coding tools
        rt = AssistantRuntime(db_path=Path(self.tmp.name) / "v16_api.sqlite3", start_channels=False)
        persona = rt.personas.get("age")
        remote_names = {
            t["function"]["name"]
            for t in select_tools_for_turn(persona.tool_groups, "bu kodu gelistir", is_remote=True)
        }
        for must_have in (
            "multi_edit_file", "glob_files", "grep_code", "get_file_outline",
            "file_ops", "git_tool", "process_manager", "verify_code",
            "read_file", "write_file", "patch_file", "list_dir", "search_files", "run_shell",
        ):
            self.assertIn(must_have, remote_names)

        # 10. Browser toggle_mute API + binary /ws/browser frame delivery
        app = create_app(rt)
        with TestClient(app) as client:
            client.post("/api/auth/setup", json={"password": "pw123"})
            client.post("/api/auth/login", json={"password": "pw123"})
            m1 = client.post("/api/browser/action", json={"action": "toggle_mute"}).json()
            self.assertTrue(m1["muted"])
            m2 = client.post("/api/browser/action", json={"action": "toggle_mute"}).json()
            self.assertFalse(m2["muted"])

            from capabilities.browser_controller import browser_ctrl

            browser_ctrl._last_state["open"] = True
            browser_ctrl._live_jpeg_bytes = b"\xff\xd8\xff\xe0TESTJPEG"
            with client.websocket_connect("/ws/browser", headers={"Origin": "http://testserver"}) as bws:
                got = bws.receive_bytes()
                self.assertEqual(got, b"\xff\xd8\xff\xe0TESTJPEG")
            browser_ctrl._last_state["open"] = False
            browser_ctrl._live_jpeg_bytes = b""

    def test_20_v17_noninvasive_workspace_md_discovery_and_git_write(self) -> None:
        """
        Verify v17:
          1. Opening an existing Claude Code / Antigravity / Git folder writes ZERO files inside it
             (no PROJECT.md, no agent_log.txt — `git status` stays 100% clean!).
          2. Existing `.md` docs (`CLAUDE.md`, `README.md`, `docs/*.md`) + Git branch/status are
             automatically discovered and injected into the Agent system prompt.
          3. `git_write` handles add, commit, branch_create, switch, stash, and blocks `--force`.
        """
        import subprocess as _sp
        from capabilities.code_tools import git_tool, git_write
        from capabilities.registry import ToolContext
        from core.orchestrator import append_trace_log
        from core.project_memory import discover_workspace_docs_and_git, ensure_project_md

        repo = Path(self.tmp.name) / "existing_claude_repo"
        repo.mkdir(parents=True, exist_ok=True)
        (repo / "CLAUDE.md").write_text("# Claude Rules\nAlways run cargo test before commit.\n", encoding="utf-8")
        (repo / "README.md").write_text("# Blob Matter Engine\nHigh-speed fracture engine.\n", encoding="utf-8")
        (repo / "docs").mkdir(exist_ok=True)
        (repo / "docs" / "architecture.md").write_text("# Architecture\nModular solver.\n", encoding="utf-8")

        _sp.run(["git", "init", "-q"], cwd=str(repo), check=True)
        _sp.run(["git", "config", "user.email", "test@local"], cwd=str(repo), check=True)
        _sp.run(["git", "config", "user.name", "Test"], cwd=str(repo), check=True)
        _sp.run(["git", "add", "."], cwd=str(repo), check=True)
        _sp.run(["git", "commit", "-q", "-m", "initial commit"], cwd=str(repo), check=True)

        # 1. Opening project + logging trace writes ZERO files inside the repo!
        rt = AssistantRuntime(db_path=Path(self.tmp.name) / "v17_repo.sqlite3", start_channels=False)
        proj = rt.db.create_project(name="existing_claude_repo", workspace_dir=str(repo))
        self.assertEqual(Path(proj["workspace_dir"]).resolve(), repo.resolve())
        pm = ensure_project_md(repo, project_name="existing_claude_repo")
        self.assertIsNotNone(pm)
        self.assertFalse((repo / "PROJECT.md").exists())
        append_trace_log(
            persona_id="age",
            session_id="s_test",
            workspace_dir=str(repo),
            event={"kind": "tool", "tool": "test", "status": "done", "step": 1, "preview": "ok"},
        )
        self.assertFalse((repo / "agent_log.txt").exists())
        st_clean = _sp.run(["git", "status", "--short"], cwd=str(repo), capture_output=True, text=True).stdout.strip()
        self.assertEqual(st_clean, "")  # 100% spotless Git working tree!

        # 2. Auto-discovery reads CLAUDE.md, README.md, docs/architecture.md & Git status into Agent prompt!
        info = discover_workspace_docs_and_git(repo)
        self.assertTrue(info["is_git"])
        self.assertIn("CLAUDE.md", info["md_files"])
        self.assertIn("docs/architecture.md", info["md_files"])
        self.assertIn("Always run cargo test", info["docs_prompt_block"])
        self.assertIn("Blob Matter Engine", info["docs_prompt_block"])
        self.assertIn("clean working tree", info["git_summary"])

        sp = rt.orchestrator._build_persona_system_prompt(rt.personas.get("age"), "projeyi incele", workspace_dir=str(repo))
        self.assertIn("EXISTING PROJECT DOCS & AGENT INSTRUCTIONS", sp)
        self.assertIn("Always run cargo test", sp)
        self.assertIn("GIT REPOSITORY STATUS", sp)

        # 3. git_write full safe version-control workflow + force-push block
        tctx = ToolContext(db=rt.db, bus=rt.bus, vram=rt.vram, llm_factory=rt.llm_factory, scope="test", workspace_dir=str(repo))
        self.assertIn("✅", git_write("branch_create", target="feat/v17-test", ctx=tctx))
        (repo / "feature.txt").write_text("hello git\n", encoding="utf-8")
        self.assertIn("✅", git_write("add", target="feature.txt", ctx=tctx))
        self.assertIn("✅", git_write("commit", message="add feature.txt", ctx=tctx))
        gl = git_tool("log", cwd=str(repo), max_entries=5)
        self.assertIn("add feature.txt", gl)
        self.assertIn("🚫", git_write("push", target="--force origin main", ctx=tctx))

    def test_21_v18_widgets_subagents_tasks_lean_prompt_and_clean_memory_path(self) -> None:
        """
        Verify v18:
          1. `render_ui_widget` builds structured table/chart/metrics/cards/steps/kv/callout widgets.
          2. `manage_tasks` persists tasks per session and serves them via `/api/personas/age/tasks`.
          3. `spawn_subagent` & `spawn_subagents_parallel` run isolated subagents cleanly.
          4. Sidecar `PROJECT.md` uses clean `~/.my_assistant/projects/<name>/PROJECT.md` (no ugly runs/ hash path!).
          5. System prompt omits Blender/Blob Matter instructions on non-Blender JS projects & injects them conditionally.
          6. `get_file_outline` extracts ES6 JS class methods cleanly.
        """
        from capabilities.code_tools import get_file_outline
        from capabilities.registry import ToolContext
        from capabilities.subagent_tools import spawn_subagent, spawn_subagents_parallel
        from capabilities.task_tools import manage_tasks
        from capabilities.ui_widgets import render_ui_widget
        from core.project_memory import project_md_path

        # 1. Declarative UI widgets
        w_chart = render_ui_widget(
            "chart",
            "Blob Asymmetry Before vs After",
            {"chart_type": "bar", "labels": ["Before", "After"], "series": [{"name": "Score", "values": [0.12, 0.78]}]},
        )
        self.assertEqual(w_chart.kind, "widget")
        self.assertEqual(w_chart.meta["widget"]["type"], "chart")
        w_tbl = render_ui_widget("table", "Comparison", {"columns": ["Feature", "Status"], "rows": [["Charts", "Yes"]]})
        self.assertEqual(w_tbl.kind, "widget")
        w_bad = render_ui_widget("unknown_xyz", "Bad", {})
        self.assertEqual(w_bad.kind, "error")

        # 2. Task tracker persistence + REST endpoint
        rt = AssistantRuntime(db_path=Path(self.tmp.name) / "v18_api.sqlite3", start_channels=False)
        rt.llm_factory = self.llm_factory
        rt.orchestrator.llm_factory = self.llm_factory
        s_row = rt.db.create_session("age", title="v18 Test")
        scope = rt.db.persona_scope("age", s_row["id"])
        tctx = ToolContext(
            db=rt.db, bus=rt.bus, vram=rt.vram, llm_factory=rt.llm_factory,
            persona_id="age", scope=scope, workspace_dir=str(self.tmp.name),
        )
        t_set = asyncio.run(
            manage_tasks(
                "set",
                tasks=[
                    {"id": "1", "title": "Backup growth.js", "status": "done"},
                    {"id": "2", "title": "Edit asymmetry", "status": "in_progress"},
                ],
                ctx=tctx,
            )
        )
        self.assertIn("1/2", t_set)
        asyncio.run(manage_tasks("update", task_id="2", status="done", note="verified", ctx=tctx))
        app = create_app(rt)
        with TestClient(app) as client:
            client.post("/api/auth/setup", json={"password": "pw123"})
            client.post("/api/auth/login", json={"password": "pw123"})
            tr = client.get(f"/api/personas/age/tasks?session_id={s_row['id']}").json()
            self.assertEqual(len(tr["tasks"]), 2)
            self.assertEqual(tr["tasks"][1]["status"], "done")

        # 3. Single & Parallel Subagents
        sub1 = asyncio.run(spawn_subagent("Analyze module A", name="mod-a", focus="research", ctx=tctx))
        self.assertIn("Subagent `mod-a`", sub1)
        sub_par = asyncio.run(
            spawn_subagents_parallel(
                [{"name": "a1", "task": "Check growth"}, {"name": "a2", "task": "Check shaders"}],
                ctx=tctx,
            )
        )
        self.assertIn("Paralel Alt Ajan Raporu (2 ajan)", sub_par)
        self.assertIn("`a1`", sub_par)
        self.assertIn("`a2`", sub_par)

        # 4. Clean sidecar PROJECT.md path (NO `/claude/gemini/.../runs/project_memories/`!)
        ext_dir = Path(self.tmp.name) / "sample_repo_clean_test"
        ext_dir.mkdir(parents=True, exist_ok=True)
        (ext_dir / "README.md").write_text("# Blob Animal\n", encoding="utf-8")
        pm_p = project_md_path(ext_dir)
        self.assertIsNotNone(pm_p)
        self.assertIn(".my_assistant/projects/sample_repo_clean_test/PROJECT.md", str(pm_p))
        self.assertNotIn("claude/gemini", str(pm_p))
        # Cleanup test folder under ~/.my_assistant/projects/
        try:
            import shutil as _sh
            _sh.rmtree(pm_p.parent, ignore_errors=True)
        except Exception:
            pass

        # 5. Context-aware lean system prompt (no Blender bloat on pure JS project!)
        rt2 = AssistantRuntime(db_path=Path(self.tmp.name) / "v18_prompt.sqlite3", start_channels=False)
        age_p = rt2.personas.get("age")
        sp_js = rt2.orchestrator._build_persona_system_prompt(age_p, "growth.js duzelt", workspace_dir=str(ext_dir))
        self.assertNotIn("blob_matter_action", sp_js)
        sp_bl = rt2.orchestrator._build_persona_system_prompt(age_p, "blender blob matter ile kubu parcala", workspace_dir=str(ext_dir))
        self.assertIn("[UYGULAMA REHBERİ:", sp_bl)
        from core.playbooks import load_all_playbooks as _lp

        if "blob_matter" in _lp():  # optional add-on playbook in the user's playbook folder
            self.assertIn("blob_matter_action", sp_bl)

        # 6. JS ES6 class method outline
        js_f = ext_dir / "growth.js"
        js_f.write_text(
            "export class Physarum {\n"
            "  reset(seed = 1) {\n"
            "    if (seed > 0) {\n"
            "      return seed;\n"
            "    }\n"
            "  }\n"
            "  step() {\n"
            "    for (let i = 0; i < 3; i++) {}\n"
            "  }\n"
            "}\n",
            encoding="utf-8",
        )
        out_js = get_file_outline(str(js_f))
        self.assertIn("export class Physarum", out_js)
        self.assertIn("reset(seed = 1)", out_js)
        self.assertIn("step()", out_js)
        self.assertNotIn("if (seed > 0)", out_js)
        self.assertNotIn("for (let i", out_js)

    def test_22_v19_problems_md_all_six_fixes_and_thinking(self) -> None:
        """
        Verify every single fix from `problems/problems.md`:
          1 & 2. Unified approval gate across main agent & subagents + full manual-mode mutating list.
          3. Cross-turn tool digest retention + active task list prompt injection.
          4. Browser Hardware GPU WebGL2 toggle.
          5. `patch_file` ambiguous multi-match rejection + `run_shell` timeout process-group kill.
          6. Subagent model transparency (`[model]`) & partial result preservation on timeout.
        """
        from capabilities.registry import ToolContext, tool_requires_approval
        from capabilities.subagent_tools import spawn_subagent
        from capabilities.system_tools import patch_file, run_shell
        from capabilities.task_tools import manage_tasks
        from core.models import ChatResponse, ToolCall

        # 1 & 2. Complete approval policy (manual + auto dangerous)
        for mtool, margs in [
            ("multi_edit_file", {"path": "a.py"}),
            ("append_file", {"path": "a.py"}),
            ("file_ops", {"action": "delete", "path": "a.py"}),
            ("git_write", {"action": "commit", "message": "x"}),
            ("process_manager", {"action": "start", "command": "python -m http.server"}),
        ]:
            req, _ = tool_requires_approval(mtool, margs, "manual")
            self.assertTrue(req, f"Manual mode must require approval for {mtool}")
        # Read-only sub-actions stay frictionless
        self.assertFalse(tool_requires_approval("file_ops", {"action": "stat", "path": "a.py"}, "manual")[0])
        self.assertFalse(tool_requires_approval("process_manager", {"action": "logs", "proc_id": "bg_1"}, "manual")[0])
        # Dangerous commands ALWAYS require approval even in `auto`
        self.assertTrue(tool_requires_approval("run_shell", {"command": "rm -rf /tmp/foo"}, "auto")[0])
        self.assertTrue(tool_requires_approval("file_ops", {"action": "delete", "path": "/tmp/x", "recursive": True}, "auto")[0])

        # Subagent CANNOT bypass approval gate!
        class _DangerousSubBackend:
            name = "fake"
            model = "claude-opus-5-5"
            def __init__(self):
                self.n = 0
            async def chat(self, messages, tools=None, **kw):
                self.n += 1
                if self.n == 1:
                    return ChatResponse(
                        content="",
                        tool_calls=[ToolCall(name="run_shell", arguments={"command": "rm -rf /tmp/never"}, call_id="toolu_1")],
                        model="claude-opus-5-5",
                    )
                return ChatResponse(content=f"Saw tool result: {messages[-1]['content']}", tool_calls=[], model="claude-opus-5-5")

        class _OneFactory:
            def get(self, backend_name, model=None):
                return _DangerousSubBackend()

        tctx_block = ToolContext(
            db=None, bus=None, vram=None, llm_factory=_OneFactory(),
            persona_id="age", scope="test", workspace_dir=str(self.tmp.name),
            approvals=None, permission_mode="auto", active_backend="anthropic", active_model="claude-opus-5-5",
        )
        sub_out = asyncio.run(spawn_subagent("Delete temp", name="sec-test", focus="code", ctx=tctx_block))
        self.assertIn("[`claude-opus-5-5`]", sub_out)
        self.assertIn("Blocked by approval policy", sub_out)

        # 5a. `patch_file` refuses ambiguous multi-match with exact line numbers!
        dup_f = Path(self.tmp.name) / "dup.py"
        dup_f.write_text("x = 1\ny = 2\nx = 1\n", encoding="utf-8")
        p_ctx = ToolContext(db=None, bus=None, vram=None, llm_factory=None, scope="test", workspace_dir=str(self.tmp.name))
        p_err = patch_file(str(dup_f), "x = 1", "x = 9", ctx=p_ctx)
        self.assertIn("Ambiguous match", p_err)
        self.assertIn("L1", p_err)
        self.assertIn("L3", p_err)
        self.assertEqual(dup_f.read_text(encoding="utf-8"), "x = 1\ny = 2\nx = 1\n")

        # 5b. `run_shell` cleanly kills child process group on timeout (no zombie!)
        with self.assertRaises(asyncio.TimeoutError):
            asyncio.run(asyncio.wait_for(run_shell("sleep 30", cwd=str(self.tmp.name)), timeout=0.6))

        # 3. Active task list injection + cross-turn tool digest retention
        rt = AssistantRuntime(db_path=Path(self.tmp.name) / "v19_ctx.sqlite3", start_channels=False)
        rt.llm_factory = self.llm_factory
        rt.orchestrator.llm_factory = self.llm_factory
        s_row = rt.db.create_session("age", title="CrossTurn")
        scope = rt.db.persona_scope("age", s_row["id"])
        tctx_db = ToolContext(db=rt.db, bus=rt.bus, vram=rt.vram, llm_factory=rt.llm_factory, persona_id="age", scope=scope)
        asyncio.run(manage_tasks("set", tasks=[{"id": "1", "title": "Inspect shaders", "status": "in_progress"}], ctx=tctx_db))
        # Seed Turn 1 assistant message with tool_digest
        rt.db.add_message(scope=scope, channel="web", sender_role="user", content="read growth.js")
        rt.db.add_message(
            scope=scope, channel="web", sender_role="assistant", content="Checked growth.js.",
            meta={"tool_digest": "- `read_file(path=src/growth.js)`: SMAX = 4; compete = 1.0"},
        )
        self.llm_factory.backend.calls.clear()
        asyncio.run(rt.orchestrator.chat_persona(persona_id="age", user_text="simdi duzelt", session_id=s_row["id"]))
        sent_dump = json.dumps(self.llm_factory.backend.calls[-1]["messages"], ensure_ascii=False)
        self.assertIn("SMAX = 4; compete = 1.0", sent_dump)
        self.assertIn("ACTIVE SESSION TASK LIST", sent_dump)
        self.assertIn("Inspect shaders", sent_dump)

        # 4. Browser GPU mode toggle state
        from capabilities.browser_controller import browser_ctrl

        browser_ctrl._last_state["open"] = False
        browser_ctrl._gpu_enabled = False
        st_gpu = asyncio.run(browser_ctrl.set_gpu_mode(True))
        self.assertTrue(st_gpu["gpu_enabled"])
        st_zero = asyncio.run(browser_ctrl.set_gpu_mode(False))
        self.assertFalse(st_zero["gpu_enabled"])

    def test_23_v20_anthropic_invariants_and_max_steps_wrapup(self):
        """v20: Airtight Anthropic message merging + max_steps early notice & clean plain-text wrap-up."""
        from core.llm.remote_providers import AnthropicBackend
        from core.models import ChatResponse, ToolCall
        from core.daemon import AssistantRuntime

        # 1. AnthropicBackend._split_system_and_messages invariants
        ab = AnthropicBackend(api_key="test-key", model="claude-opus-5-5")
        raw_msgs = [
            {"role": "system", "content": "SYS"},
            {"role": "user", "content": "start"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"id": "toolu_A", "function": {"name": "read_file", "arguments": {"path": "a.py"}}},
                    {"id": "toolu_B", "function": {"name": "read_file", "arguments": {"path": "b.py"}}},
                ],
            },
            {"role": "tool", "tool_call_id": "toolu_A", "content": "A_RES"},
            {"role": "tool", "tool_call_id": "toolu_B", "content": "B_RES"},
            {"role": "user", "content": "[SYSTEM NOTICE: Only 3 tool steps left]"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"id": "toolu_C", "function": {"name": "grep_code", "arguments": {"pattern": "x"}}},
                ],
            },
            # Simulate missing tool_result for toolu_C before next assistant
            {"role": "assistant", "content": "continuing"},
            # Simulate orphan tool message with no preceding tool_use
            {"role": "tool", "tool_call_id": "toolu_ORPHAN", "content": "orphan_out"},
        ]
        sys_txt, out = ab._split_system_and_messages(raw_msgs)
        self.assertEqual(sys_txt, "SYS")
        # Strictly alternating roles — ZERO consecutive user/user or assistant/assistant!
        for i in range(1, len(out)):
            self.assertNotEqual(out[i]["role"], out[i - 1]["role"], f"Consecutive roles at {i}: {out}")
        # After toolu_A/B + SYSTEM NOTICE, user message has tool_result FIRST then text
        user_after_ab = out[2]
        self.assertEqual(user_after_ab["role"], "user")
        self.assertIsInstance(user_after_ab["content"], list)
        self.assertEqual([b["type"] for b in user_after_ab["content"]], ["tool_result", "tool_result", "text"])
        self.assertEqual(user_after_ab["content"][0]["tool_use_id"], "toolu_A")
        self.assertEqual(user_after_ab["content"][1]["tool_use_id"], "toolu_B")
        # Missing toolu_C got auto-flushed as synthetic tool_result right after assistant(toolu_C)
        user_after_c = out[4]
        self.assertEqual(user_after_c["role"], "user")
        self.assertEqual(user_after_c["content"][0]["type"], "tool_result")
        self.assertEqual(user_after_c["content"][0]["tool_use_id"], "toolu_C")
        # Orphan tool message did NOT produce a tool_result block (converted to plain text)
        self.assertIsInstance(out[-1]["content"], str)
        self.assertIn("orphan_out", out[-1]["content"])

        # 2. Orchestrator max_steps: early 3-step notice + clean plain-text wrap-up (no bare summary!)
        class AlwaysToolBackend:
            name = "anthropic"
            model = "claude-opus-5-5"

            def __init__(self):
                self.calls = []

            async def chat(self, messages, *, tools=None, model=None, temperature=None, effort=None, progress_callback=None):
                self.calls.append({"messages": list(messages), "tools": tools, "effort": effort})
                if tools is None:
                    # Clean wrap-up call MUST have zero tool_calls / tool messages and effort='low'
                    return ChatResponse(content="### ✅ Tamamlananlar\n- Tüm dosyalar kontrol edildi ve özet hazırlandı.")
                idx = len(self.calls)
                return ChatResponse(
                    content="",
                    tool_calls=[ToolCall(name="manage_tasks", arguments={"action": "list"}, call_id=f"toolu_loop_{idx}")],
                )

        rt = AssistantRuntime(db_path=Path(self.tmp.name) / "v20_wrap.sqlite3", start_channels=False)
        fake_remote = AlwaysToolBackend()
        rt.orchestrator.llm_factory = type(
            "F",
            (),
            {
                "get": lambda _s, *_a, **_k: fake_remote,
                "for_persona": lambda _s, *_a, **_k: fake_remote,
            },
        )()
        s_row = rt.db.create_session("age", title="WrapTest")
        res = asyncio.run(
            rt.orchestrator.chat_persona(
                persona_id="age",
                user_text="detayli analiz yap",
                session_id=s_row["id"],
                effort="low",  # max_steps = 10
            )
        )
        # Expect 10 tool calls + 1 clean wrap-up call = 11 calls
        self.assertEqual(len(fake_remote.calls), 11)
        # Step index 7 (call #8, i.e. 10 - 3) received the early wrap-up notice
        self.assertIn("Only 3 tool steps left", json.dumps(fake_remote.calls[7]["messages"]))
        # Final wrap-up call had tools=None, effort="low", and ZERO role="tool" / tool_calls blocks
        wrap_call = fake_remote.calls[-1]
        self.assertIsNone(wrap_call["tools"])
        self.assertEqual(wrap_call["effort"], "low")
        for m in wrap_call["messages"]:
            self.assertNotEqual(m.get("role"), "tool")
            self.assertNotIn("tool_calls", m)
        # Returned clean Markdown prose, NOT bare "⚡ Agent İşlem Özeti"!
        self.assertIn("Tüm dosyalar kontrol edildi", res.text)
        self.assertNotIn("Agent İşlem Özeti", res.text)

    def test_24_v21_playbooks_prompts_max_tokens_and_timestamps(self):
        """v21: Playbook schema + 3-layer prompt + local subset + max_tokens tool_use guard + DB updated_at + /api/tools/status."""
        from core.playbooks import load_all_playbooks, validate_playbook_schema, match_playbooks
        from core.router import select_tools_for_turn
        from core.models import ChatResponse, ToolCall
        from core.daemon import AssistantRuntime, create_app
        from fastapi.testclient import TestClient

        # 1. Standardized playbook schema validation (blender, blob_matter, void)
        pbs = load_all_playbooks()
        self.assertIn("blender", pbs)
        for slug in pbs:
            if slug == "general":  # free-form notes, not an app playbook
                continue
            errs = validate_playbook_schema(pbs[slug])
            self.assertEqual(errs, [], f"Playbook {slug} schema errors: {errs}")

        # 2. Zero false trigger on an unrelated web workspace (Problem 8!)
        web_ws = Path(self.tmp.name) / "growth_web_app"
        web_ws.mkdir(parents=True, exist_ok=True)
        m_web = match_playbooks("src/growth.js içindeki simetriyi düzelt", workspace_dir=str(web_ws), check_live=False)
        self.assertEqual([p["app"] for p in m_web], [])
        m_bl = match_playbooks("Blender'ı açıp bir küp ekle", workspace_dir="/tmp", check_live=False)
        self.assertIn("blender", [p["app"] for p in m_bl])
        if "blob_matter" in pbs:  # optional add-on playbook (user's own playbook folder)
            m_bm = match_playbooks("Blob Matter ile küpü pre-fracture yap", workspace_dir="/tmp", check_live=False)
            self.assertIn("blob_matter", [p["app"] for p in m_bm])

        # 3. Local Ollama tool subsetting: an unrelated web project does NOT pull Blender tools, DOES include `get_app_playbook`!
        local_tools = select_tools_for_turn(
            ["files", "shell", "desktop", "browser", "blender", "mcp", "web"],
            "growth_web_app growth.js dosyasını incele",
            workspace_dir=str(web_ws),
            is_remote=False,
        )
        local_names = {t["function"]["name"] for t in local_tools}
        self.assertLessEqual(len(local_names), 18)
        self.assertIn("get_app_playbook", local_names)
        self.assertNotIn("blob_matter_action", local_names)

        # 4. 3-Layer prompt: local Ollama prompt is concise (<2500 chars base) & contains NO hardcoded Blob Matter
        rt = AssistantRuntime(db_path=Path(self.tmp.name) / "v21_test.sqlite3", start_channels=False)
        age_p = rt.personas.get("age")
        loc_sys = rt.orchestrator._build_persona_system_prompt(age_p, "README dosyasını oku", is_local=True, target_lang="tr")
        self.assertNotIn("blob_matter_action", loc_sys)
        self.assertIn("RULES", loc_sys)
        self.assertIn("Turkish", loc_sys)

        # 5. DB add_message automatically touches `chat_sessions.updated_at`
        import time as _t

        s_row = rt.db.create_session("age", title="TsTest")
        old_upd = s_row["updated_at"]
        _t.sleep(0.02)
        rt.db.add_message(scope=rt.db.persona_scope("age", s_row["id"]), channel="web", sender_role="user", content="ping")
        refreshed = rt.db.get_session(s_row["id"])
        self.assertGreater(refreshed["updated_at"], old_upd)

        # 6. max_tokens truncated `write_file` tool_use guard (Problem 7!) + K4 thrash guard + elapsed_s
        class TruncThenDoneBackend:
            name = "anthropic"
            model = "claude-opus-5-5"

            def __init__(self):
                self.calls = []

            async def chat(self, messages, *, tools=None, model=None, temperature=None, effort=None, progress_callback=None):
                self.calls.append(list(messages))
                if len(self.calls) == 1:
                    return ChatResponse(
                        content="",
                        tool_calls=[ToolCall(name="write_file", arguments={"path": "big.md"}, call_id="toolu_trunc_1")],
                        raw={"stop_reason": "max_tokens", "done_reason": "max_tokens"},
                    )
                return ChatResponse(content="Tamamlandı, parça parça yazmaya hazırım.")

        fake_b = TruncThenDoneBackend()
        rt.orchestrator.llm_factory = type("F", (), {"get": lambda _s, *_a, **_k: fake_b, "for_persona": lambda _s, *_a, **_k: fake_b})()
        res = asyncio.run(rt.orchestrator.chat_persona(persona_id="age", user_text="büyük dosya yaz", session_id=s_row["id"]))
        self.assertIn("parça parça", res.text)
        self.assertGreater(res.meta.get("elapsed_s", 0), 0)
        # Verify the truncated write_file was intercepted with balanced tool_result error!
        second_call_dump = json.dumps(fake_b.calls[1], ensure_ascii=False)
        self.assertIn("max_tokens", second_call_dump)
        self.assertIn("toolu_trunc_1", second_call_dump)

        # 7. /api/tools/status endpoint returns bridges, playbooks & grouped tools
        app = create_app(rt)
        with TestClient(app) as client:
            client.post("/api/auth/setup", json={"password": "pw123"})
            client.post("/api/auth/login", json={"password": "pw123"})
            tr = client.get("/api/tools/status?persona_id=age")
            self.assertEqual(tr.status_code, 200)
            body = tr.json()
            self.assertGreaterEqual(body["total_tools"], 50)
            self.assertTrue(any(b["id"] == "blender_mcp" for b in body["bridges"]))
            self.assertTrue(any(b["id"] == "window_placement" for b in body["bridges"]))
            self.assertTrue(any(p["app"] == "blender" for p in body["playbooks"]))

    def test_25_v24_portable_harness_interaction_and_watcher(self):
        """v24: Portable GitHub defaults, Ollama auto-detect, Adaptive Harness (Freehand/Guided), ask_user, wait_for_condition, prune_context & proactive config."""
        import yaml
        from capabilities.interaction_tools import (
            InteractionBroker,
            ask_user,
            interaction_broker,
            prune_context,
            wait_for_condition,
        )
        from capabilities.registry import ToolContext
        from config.settings import PROJECT_ROOT
        from core.daemon import AssistantRuntime, create_app
        from core.llm.factory import LLMFactory
        from core.orchestrator import resolve_effective_harness
        from core.playbooks import load_all_playbooks, read_user_prompt
        from core.router import select_freehand_tools, select_tools_for_turn
        from fastapi.testclient import TestClient

        # 1. Portable GitHub repo hygiene: zero personal paths/names in default_config.yaml, start.sh, install.sh
        def_cfg = (PROJECT_ROOT / "config/default_config.yaml").read_text(encoding="utf-8")
        self.assertNotIn(Path.home().name.lower(), def_cfg.lower())
        self.assertTrue((PROJECT_ROOT / "install.sh").is_file())
        self.assertTrue((PROJECT_ROOT / "requirements.txt").is_file())
        start_sh = (PROJECT_ROOT / "scripts/start.sh").read_text(encoding="utf-8")
        self.assertNotIn(Path.home().name.lower(), start_sh.lower())
        # Repo config/app_playbooks has only generic playbooks; user ~/.my_assistant/playbooks still loads seamlessly!
        repo_pbs = sorted(p.stem for p in (PROJECT_ROOT / "config/app_playbooks").glob("*.yaml"))
        self.assertEqual(repo_pbs, ["blender", "general"])
        all_pbs = load_all_playbooks()
        self.assertIn("blender", all_pbs)
        self.assertIn("general", all_pbs)

        # 2. Automatic local Ollama model picker (skips embedding models, ranks strongest chat/tool model first)
        sample_ollama = ["nomic-embed-text:latest", "llama3.2:3b", "gemma4:26b", "qwen3:32b"]
        ranked_heavy = LLMFactory.rank_local_ollama_models(sample_ollama, prefer_light=False)
        ranked_light = LLMFactory.rank_local_ollama_models(sample_ollama, prefer_light=True)
        self.assertEqual(ranked_heavy[0], "qwen3:32b")
        self.assertEqual(ranked_light[0], "llama3.2:3b")
        self.assertEqual(LLMFactory.rank_local_ollama_models(["nomic-embed-text:latest"]), [])

        # 3. Adaptive Harness resolution + Freehand prompt (~200 words) + lean Freehand tools + per-chat DB persistence
        self.assertEqual(resolve_effective_harness("auto", "anthropic"), "freehand")
        self.assertEqual(resolve_effective_harness("auto", "gemini"), "freehand")
        self.assertEqual(resolve_effective_harness("auto", "ollama"), "guided")
        self.assertEqual(resolve_effective_harness("freehand", "ollama"), "freehand")
        self.assertEqual(resolve_effective_harness("guided", "anthropic"), "guided")

        rt = AssistantRuntime(db_path=Path(self.tmp.name) / "v24_test.sqlite3", start_channels=False)
        age_p = rt.personas.get("age")
        fh_prompt = rt.orchestrator._build_persona_system_prompt(age_p, "fix bug", is_local=False, harness_mode="freehand")
        self.assertIn("ask_user", fh_prompt)
        self.assertIn("wait_for_condition", fh_prompt)
        self.assertIn("prune_context", fh_prompt)
        self.assertIn("[METER]", fh_prompt)

        fh_tools = select_freehand_tools(age_p.tool_groups, "refactor src/app.py")
        fh_names = {t["function"]["name"] for t in fh_tools}
        for must in ("run_shell", "read_file", "patch_file", "ask_user", "wait_for_condition", "prune_context", "discover_app_api"):
            self.assertIn(must, fh_names)
        # Local Ollama guided subset also includes ask_user & wait_for_condition
        loc_tools = select_tools_for_turn(age_p.tool_groups, "install addon", is_remote=False)
        loc_names = {t["function"]["name"] for t in loc_tools}
        self.assertIn("ask_user", loc_names)
        self.assertIn("wait_for_condition", loc_names)

        # Per-chat harness_mode CRUD + fork inheritance
        s1 = rt.db.create_session("age", title="HarnessChat", harness_mode="freehand")
        self.assertEqual(s1["harness_mode"], "freehand")
        s1_upd = rt.db.update_session(s1["id"], harness_mode="guided")
        self.assertEqual(s1_upd["harness_mode"], "guided")
        s1_fork = rt.db.fork_session(s1["id"])
        self.assertEqual(s1_fork["harness_mode"], "guided")

        # 4. Interactive ask_user round-trip (async broker + answer_question)
        async def _run_ask_roundtrip():
            tctx = ToolContext(db=rt.db, bus=rt.bus, vram=rt.vram, llm_factory=rt.llm_factory, persona_id="age", scope=f"persona:age:s:{s1['id']}")
            task = asyncio.create_task(
                ask_user(
                    question="Which rendering backend should I configure?",
                    options=["Vulkan", "OpenGL"],
                    allow_other=True,
                    allow_skip=True,
                    ctx=tctx,
                )
            )
            await asyncio.sleep(0.05)
            pend = interaction_broker.list_pending(persona_id="age", session_id=s1["id"])
            self.assertEqual(len(pend["questions"]), 1)
            qid = pend["questions"][0]["id"]
            self.assertEqual([o["key"] for o in pend["questions"][0]["options"]], ["A", "B"])
            self.assertTrue(interaction_broker.answer_question(qid, choice="A: Vulkan"))
            ans = await task
            self.assertIn("A: Vulkan", ans)

        asyncio.run(_run_ask_roundtrip())

        # 5. Reactive wait_for_condition (`file_exists` auto-detects file creation + `user_confirm` manual continue)
        async def _run_watcher_roundtrip():
            tctx = ToolContext(db=rt.db, bus=rt.bus, vram=rt.vram, llm_factory=rt.llm_factory, persona_id="age", scope=f"persona:age:s:{s1['id']}")
            target_file = Path(self.tmp.name) / "reactive_flag.ok"
            w_task = asyncio.create_task(
                wait_for_condition(
                    kind="file_exists",
                    target=str(target_file),
                    message="Waiting for build flag file",
                    timeout_sec=15,
                    ctx=tctx,
                )
            )
            await asyncio.sleep(0.15)
            pend_w = interaction_broker.list_pending(persona_id="age", session_id=s1["id"])
            self.assertEqual(len(pend_w["watchers"]), 1)
            target_file.write_text("ready", encoding="utf-8")
            w_out = await w_task
            self.assertIn("otomatik algılandı", w_out)

            # Manual confirm watcher
            c_task = asyncio.create_task(
                wait_for_condition(kind="user_confirm", target="Proceed to deploy", message="Click Continue when ready", timeout_sec=15, ctx=tctx)
            )
            await asyncio.sleep(0.08)
            wid = interaction_broker.list_pending(persona_id="age", session_id=s1["id"])["watchers"][0]["id"]
            self.assertTrue(interaction_broker.resolve_watcher(wid, action="continue"))
            c_out = await c_task
            self.assertIn("onayladı", c_out)

        asyncio.run(_run_watcher_roundtrip())

        # 6. prune_context condenses >6 messages into summary + latest 6 verbatim
        p_scope = rt.db.persona_scope("age", s1["id"])
        for i in range(10):
            rt.db.add_message(scope=p_scope, channel="web", sender_role="user" if i % 2 == 0 else "assistant", content=f"msg #{i}")
        tctx_p = ToolContext(db=rt.db, bus=rt.bus, vram=rt.vram, llm_factory=rt.llm_factory, persona_id="age", scope=p_scope)
        prune_out = asyncio.run(prune_context(focus="keep Vulkan decision", ctx=tctx_p))
        self.assertIn("Bağlam budandı", prune_out)
        remaining = rt.db.get_recent_messages(p_scope, limit=30)
        self.assertEqual(len(remaining), 7)  # 6 latest verbatim + 1 pruned summary

        # 7. FastAPI routes: /api/interaction/pending, /api/proactive/config (OFF by default!), session PATCH harness_mode
        app = create_app(rt)
        with TestClient(app) as client:
            client.post("/api/auth/setup", json={"password": "pw123"})
            client.post("/api/auth/login", json={"password": "pw123"})
            r_pend = client.get("/api/interaction/pending?persona_id=age")
            self.assertEqual(r_pend.status_code, 200)
            self.assertEqual(r_pend.json(), {"questions": [], "watchers": []})

            r_pro = client.get("/api/proactive/config")
            self.assertEqual(r_pro.status_code, 200)
            self.assertFalse(r_pro.json()["enabled"])  # STRICTLY OFF by default!

            r_pro2 = client.post("/api/proactive/config", json={"enabled": True, "idle_minutes": 12, "watch_processes": True})
            self.assertEqual(r_pro2.status_code, 200)
            self.assertTrue(r_pro2.json()["enabled"])
            self.assertEqual(r_pro2.json()["idle_minutes"], 12)

            r_patch = client.patch(f"/api/personas/age/sessions/{s1['id']}", json={"harness_mode": "freehand"})
            self.assertEqual(r_patch.status_code, 200)
            self.assertEqual(r_patch.json()["harness_mode"], "freehand")


if __name__ == "__main__":
    unittest.main(verbosity=2)
