"""
Blob Assistant — Tests for the 1.0 release features: version/About + updater, side chat,
agent-to-agent messaging, cross-platform process lifecycle.

Run:  PYTHONPATH=. python tests/test_release_features.py
"""

from __future__ import annotations

import os as _os
import tempfile as _tempfile

_os.environ.setdefault("MY_ASSISTANT_USER_PERSONAS_DIR", _tempfile.mkdtemp(prefix="ma_test_personas_"))

import asyncio
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from capabilities import load_all_capabilities
from config.settings import settings as _test_settings

_test_settings._data.setdefault("security", {})["allowed_hosts"] = ["testserver"]
_test_settings._data.setdefault("update", {})["auto_check"] = False

from capabilities import agent_messaging  # noqa: E402
from capabilities.registry import ToolContext  # noqa: E402
from core import lifecycle, updater  # noqa: E402
from core.daemon import AssistantRuntime, create_app  # noqa: E402
from core.version import DEVELOPER, __version__  # noqa: E402

_TMP_ROOT = _os.environ.get("MY_ASSISTANT_TEST_TMP") or None
ORIGIN = {"Origin": "http://testserver"}


class ReleaseFeatureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        load_all_capabilities()
        cls.tmp = tempfile.TemporaryDirectory(dir=_TMP_ROOT)
        os.environ["MY_ASSISTANT_LOG_DIR"] = str(Path(cls.tmp.name) / "logs")
        cls.rt = AssistantRuntime(db_path=Path(cls.tmp.name) / "rel.sqlite3", start_channels=False)
        cls.app = create_app(cls.rt)
        cls.client_cm = TestClient(cls.app)
        cls.client = cls.client_cm.__enter__()
        c = cls.client
        if c.get("/api/auth/status").json().get("needs_setup"):
            c.post("/api/auth/setup", json={"password": "Correct-Horse-9"}, headers=ORIGIN)
        r = c.post("/api/auth/login", json={"password": "Correct-Horse-9"}, headers=ORIGIN)
        assert r.status_code == 200, r.text
        db = cls.rt.db
        ws = Path(cls.tmp.name) / "proj_a"
        ws2 = Path(cls.tmp.name) / "proj_b"
        cls.proj_a = db.create_project("Proj A", workspace_dir=str(ws))
        cls.proj_b = db.create_project("Proj B", workspace_dir=str(ws2))
        cls.sa = db.create_session("age", title="Backend agent", project_id=cls.proj_a["id"])
        cls.sb = db.create_session("age", title="Frontend agent", project_id=cls.proj_a["id"])
        cls.sc = db.create_session("age", title="Other project", project_id=cls.proj_b["id"])

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client_cm.__exit__(None, None, None)
        cls.tmp.cleanup()

    # ── version / About / updater ───────────────────────────────────────
    def test_01_version_endpoint(self):
        r = self.client.get("/api/system/version")
        self.assertEqual(r.status_code, 200, r.text)
        v = r.json()
        self.assertEqual(v["version"], __version__)
        self.assertEqual(v["product"], "Blob Assistant")
        self.assertEqual(v["developer"], DEVELOPER)
        self.assertIn(v["install_kind"], ("git", "archive", "dev"))

    def test_02_version_needs_auth(self):
        anon = TestClient(self.app)  # no `with`: must not run the app's startup/shutdown a second time
        self.assertIn(anon.get("/api/system/version").status_code, (401, 403))
        self.assertIn(anon.post("/api/system/update/apply", headers=ORIGIN).status_code, (401, 403))

    def test_03_parse_version_and_install_kind(self):
        pv = updater.parse_version
        self.assertGreater(pv("1.0.1"), pv("1.0.0"))
        self.assertGreater(pv("v1.10.0"), pv("1.9.9"))
        self.assertEqual(pv("1.2"), (1, 2, 0))
        self.assertEqual(pv("2.0.0-beta.1"), (2, 0, 0))
        with tempfile.TemporaryDirectory(dir=_TMP_ROOT) as td:
            root = Path(td)
            self.assertEqual(updater.install_kind(root), "dev")
            (root / ".blob_install").touch()
            self.assertEqual(updater.install_kind(root), "archive")

    def test_04_update_never_overwrites_dev_copy(self):
        async def _fake_check(force=False):
            return {"install_kind": "dev", "update_available": True, "latest": "9.9.9"}

        with patch.object(updater, "check", _fake_check):
            res = asyncio.run(updater.apply())
        self.assertFalse(res["ok"])
        self.assertIn("development copy", res["error"])

    # ── side chat ───────────────────────────────────────────────────────
    def test_10_side_session_is_hidden_and_reused(self):
        db = self.rt.db
        side = db.get_or_create_side_session(self.sa["id"])
        self.assertEqual(side["kind"], "side")
        self.assertEqual(side["parent_session_id"], self.sa["id"])
        self.assertEqual(db.get_or_create_side_session(self.sa["id"])["id"], side["id"])
        self.assertIsNone(db.get_or_create_side_session(side["id"]))
        ids = {s["id"] for s in db.list_sessions("age", limit=200)}
        self.assertNotIn(side["id"], ids)
        self.assertIn(self.sa["id"], ids)

    def test_11_side_chat_api_and_context(self):
        db = self.rt.db
        scope = db.persona_scope("age", self.sb["id"])
        db.add_message(scope=scope, channel="web", sender_role="user", sender_name="User", content="Build the login page")
        db.add_message(scope=scope, channel="web", sender_role="assistant", sender_name="Agent", content="Done: login.html written")
        r = self.client.post(f"/api/personas/age/sessions/{self.sb['id']}/side", headers=ORIGIN)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["session"]["kind"], "side")
        ctx = self.rt.orchestrator._side_chat_context(self.rt.personas.get("age"), self.sb["id"], False)
        self.assertIn("Build the login page", ctx)
        self.assertIn("login.html written", ctx)
        self.assertIn("read-only", ctx)
        r2 = self.client.post(f"/api/personas/age/sessions/{body['session']['id']}/side", headers=ORIGIN)
        self.assertEqual(r2.status_code, 400)

    def test_12_deleting_main_chat_deletes_its_side_chat(self):
        db = self.rt.db
        tmp_sess = db.create_session("age", title="Temp", project_id=self.proj_a["id"])
        side = db.get_or_create_side_session(tmp_sess["id"])
        self.assertTrue(db.delete_session(tmp_sess["id"]))
        self.assertIsNone(db.get_session(side["id"]))

    # ── agent-to-agent messaging ────────────────────────────────────────
    def test_20_list_project_agents_same_project_only(self):
        agents = self.rt.list_project_agents(self.sa["id"])
        ids = {a["id"] for a in agents}
        self.assertIn(self.sb["id"], ids)
        self.assertNotIn(self.sc["id"], ids)
        self.assertNotIn(self.sa["id"], ids)
        side = self.rt.db.get_or_create_side_session(self.sb["id"])
        self.assertNotIn(side["id"], {a["id"] for a in self.rt.list_project_agents(self.sa["id"])})

    def test_21_deliver_starts_queues_and_respects_projects(self):
        rt = self.rt
        started: list[dict] = []

        async def _fake_start(**kw):
            started.append(kw)
            return "req_fake"

        with patch.object(rt, "start_chat_run", _fake_start):
            res = asyncio.run(rt.deliver_agent_message(from_sid=self.sa["id"], to_sid=self.sc["id"], text="hi", chain_id="c1", hop=1))
            self.assertFalse(res["ok"])
            self.assertIn("another project", res["error"])

            res = asyncio.run(rt.deliver_agent_message(from_sid=self.sa["id"], to_sid=self.sb["id"], text="API is ready", chain_id="c1", hop=1))
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["status"], "started")
            self.assertEqual(started[-1]["session_id"], self.sb["id"])
            am = started[-1]["user_meta"]["agent_message"]
            self.assertEqual(am["from_session"], self.sa["id"])
            self.assertEqual(am["hop"], 1)
            self.assertIn("Backend agent", started[-1]["sender_name"])

            # Target busy → queued, delivered after its turn
            rt._live_runs["busy1"] = {"req_id": "busy1", "persona_id": "age", "session_id": self.sb["id"]}
            res = asyncio.run(rt.deliver_agent_message(from_sid=self.sa["id"], to_sid=self.sb["id"], text="2nd", chain_id="c1", hop=2))
            self.assertEqual(res["status"], "queued")
            n_before = len(started)
            rt._live_runs.pop("busy1")
            asyncio.run(rt._deliver_queued_agent_message(self.sb["id"]))
            self.assertEqual(len(started), n_before + 1)
            self.assertEqual(started[-1]["text"], "2nd")
            self.assertFalse(rt._agent_inbox.get(self.sb["id"]))

    def test_22_tool_guards_and_hop_limit(self):
        rt = self.rt
        agent_messaging.set_runtime(rt)

        def _ctx(sid, chain=None):
            return ToolContext(
                db=rt.db, bus=rt.bus, vram=None, llm_factory=None, persona_id="age",
                scope=rt.db.persona_scope("age", sid), session_id=sid, agent_chain=chain or {},
            )

        r = asyncio.run(agent_messaging.send_agent_message(self.sb["id"], "hello", ctx=_ctx(self.sb["id"])))
        self.assertEqual(r.kind, "error")
        self.assertIn("itself", r.text)
        limit = agent_messaging.max_hops()
        r = asyncio.run(
            agent_messaging.send_agent_message(self.sb["id"], "again", ctx=_ctx(self.sa["id"], {"chain_id": "c9", "hop": limit}))
        )
        self.assertEqual(r.kind, "error")
        self.assertIn("limit", r.text)
        no_sess = ToolContext(db=rt.db, bus=rt.bus, vram=None, llm_factory=None, persona_id="age")
        self.assertEqual(asyncio.run(agent_messaging.list_project_agents(ctx=no_sess)).kind, "error")
        listing = asyncio.run(agent_messaging.list_project_agents(ctx=_ctx(self.sa["id"])))
        self.assertIn(self.sb["id"], listing.text)

        sent: list[dict] = []

        async def _fake_start(**kw):
            sent.append(kw)
            return "req_fake2"

        with patch.object(rt, "start_chat_run", _fake_start):
            r = asyncio.run(
                agent_messaging.send_agent_message(self.sb["id"], "reply", ctx=_ctx(self.sa["id"], {"chain_id": "c7", "hop": 2}))
            )
        self.assertNotEqual(r.kind, "error", r.text)
        am = sent[-1]["user_meta"]["agent_message"]
        self.assertEqual((am["chain_id"], am["hop"]), ("c7", 3))

    def test_23_agent_tools_are_routed_for_local_models(self):
        from core.router import select_tools_for_turn

        names = lambda tools: {t["function"]["name"] for t in tools}  # noqa: E731
        plain = select_tools_for_turn(["files", "shell", "web"], "fix the css bug", max_tools=18)
        self.assertNotIn("send_agent_message", names(plain))
        asked = select_tools_for_turn(["files", "shell", "web"], "diğer ajana sor API hazır mı", max_tools=18)
        self.assertIn("send_agent_message", names(asked))
        reply = select_tools_for_turn(["files", "shell", "web"], "is the API ready?", recent_text="send_agent_message", max_tools=18)
        self.assertIn("send_agent_message", names(reply))

    def test_24_agent_message_end_to_end(self):
        """A asks B through the tool; B's turn starts by itself, sees the framed message, and its prompt says how to reply."""
        from core.models import ChatResponse, ToolCall

        seen: dict[str, list] = {"b_prompts": []}

        class _Backend:
            name, model = "ollama", "fake"

            async def chat(self, messages, *, tools=None, **kw):
                last_user = next((m for m in reversed(messages) if m.get("role") == "user"), {})
                text = str(last_user.get("content") or "")
                if "[MESSAGE FROM ANOTHER AGENT" in text:
                    seen["b_prompts"].append(text)
                    return ChatResponse(content="B: noted, switching the client to /v2.")
                if any(m.get("role") == "tool" for m in messages):
                    return ChatResponse(content="A: told B.")
                return ChatResponse(
                    tool_calls=[ToolCall(name="send_agent_message", arguments={"to_session": sb_id, "message": "API moved to /v2"}, call_id="m1")]
                )

            async def chat_stream(self, messages, **kw):
                yield ""

            async def embed(self, text, model=None):
                return None

        class _F:
            def get(self, backend_name="ollama", model=None):
                return _Backend()

            async def close(self):
                return None

        rt = AssistantRuntime(db_path=Path(self.tmp.name) / "e2e.sqlite3", start_channels=False)
        rt.orchestrator.llm_factory = _F()
        rt.llm_factory = rt.orchestrator.llm_factory
        rt.orchestrator.tts = None
        rt.ai_powered_on = True
        agent_messaging.set_runtime(rt)
        proj = rt.db.create_project("E2E", workspace_dir=str(Path(self.tmp.name) / "e2e_ws"))
        sa_id = rt.db.create_session("age", title="Server", project_id=proj["id"], backend="ollama", model="fake")["id"]
        sb_id = rt.db.create_session("age", title="Client", project_id=proj["id"], backend="ollama", model="fake")["id"]

        async def _go():
            await rt.start_chat_run(persona=rt.personas.get("age"), text="Tell the client agent that the API moved to /v2", session_id=sa_id)
            for _ in range(200):
                await asyncio.sleep(0.05)
                b_msgs = rt.db.get_recent_messages(rt.db.persona_scope("age", sb_id), limit=10)
                if not rt._live_runs and any(m["sender_role"] == "assistant" for m in b_msgs):
                    break

        try:
            asyncio.run(_go())
        finally:
            agent_messaging.set_runtime(self.rt)
        b_msgs = rt.db.get_recent_messages(rt.db.persona_scope("age", sb_id), limit=10)
        incoming = [m for m in b_msgs if m["sender_role"] == "user"]
        self.assertEqual(len(incoming), 1, b_msgs)
        self.assertEqual(incoming[0]["content"], "API moved to /v2")
        self.assertEqual(incoming[0]["meta"]["agent_message"]["from_session"], sa_id)
        self.assertIn("Server", incoming[0]["sender_name"])
        self.assertTrue(any("switching the client" in m["content"] for m in b_msgs if m["sender_role"] == "assistant"))
        self.assertTrue(seen["b_prompts"])
        self.assertIn(f'to_session="{sa_id}"', seen["b_prompts"][0])
        a_msgs = rt.db.get_recent_messages(rt.db.persona_scope("age", sa_id), limit=10)
        self.assertTrue(any("told B" in m["content"] for m in a_msgs if m["sender_role"] == "assistant"))

    # ── local models, add-ons, text tool calls ──────────────────────────
    def test_40_local_model_ranking_and_recommendations(self):
        from core import local_models as lm

        models = [
            {"name": "gemma3:27b", "size_gb": 17.4, "tools": False, "fits": True, "parameter_size": "27B"},
            {"name": "gemma4:26b", "size_gb": 18.7, "tools": True, "fits": True, "parameter_size": "25.2B"},
            {"name": "qwen3:4b", "size_gb": 2.5, "tools": True, "fits": True, "parameter_size": "4B"},
            {"name": "llama3.1:70b", "size_gb": 42.0, "tools": True, "fits": False, "parameter_size": "70B"},
        ]
        self.assertEqual([m["name"] for m in lm.rank(models)][:3], ["gemma4:26b", "qwen3:4b", "gemma3:27b"])
        self.assertTrue(lm.fits(18.7, 24.0))
        self.assertFalse(lm.fits(18.7, 12.0))
        self.assertTrue(lm.fits(4.6, None))
        self.assertFalse(lm.fits(9.3, None))
        recs = lm.recommendations(8.0, {"qwen3:8b"})
        self.assertTrue(recs and all(r["fits"] for r in recs))
        self.assertNotIn("qwen3:8b", [r["name"] for r in recs])
        self.assertFalse(lm.is_chat_model("nomic-embed-text:latest"))
        self.assertEqual(lm.params_b("gemma4:e4b"), 4.0)

    def test_41_auto_model_binding(self):
        from core import local_models as lm

        fake = [
            {"name": "gemma3:4b", "size_gb": 3.3, "tools": False, "fits": True, "parameter_size": "4.3B"},
            {"name": "qwen3:8b", "size_gb": 5.2, "tools": True, "fits": True, "parameter_size": "8B"},
        ]

        async def _installed(vram=None, max_age=20.0):
            return list(fake)

        age = self.rt.personas.get("age")
        prev = (age.backend, age.model)
        try:
            age.backend, age.model = "ollama", "auto"
            with patch.object(lm, "installed", _installed):
                self.rt.orchestrator._auto_model_checked = 0.0
                asyncio.run(self.rt.orchestrator.ensure_auto_model(age))
            self.assertEqual(age.model, "qwen3:8b")
        finally:
            age.backend, age.model = prev

    def test_42_text_tool_calls_are_recovered(self):
        from core.llm.ollama import parse_leaked_tool_calls

        allowed = {"list_dir", "read_file", "blender_open", "load_tools"}
        raw = 'Let me look.\n```tool_call>{"name": "list_dir", "arguments": {"path": "C:\\\\Users"}}</tool_call>'
        tcs, rest = parse_leaked_tool_calls(raw, allowed)
        self.assertEqual([(t.name, t.arguments) for t in tcs], [("list_dir", {"path": "C:\\Users"})])
        self.assertEqual(rest, "Let me look.")
        tcs, _ = parse_leaked_tool_calls('```json\n{"name": "read_file", "arguments": {"path": "a"}}\n```', allowed)
        self.assertEqual(tcs[0].name, "read_file")
        # Zero-argument tool call without "arguments" key (as emitted by gemma3:4b)
        tcs, rest = parse_leaked_tool_calls('```tool_call\n{"name": "blender_open"}\n```', allowed)
        self.assertEqual([(t.name, t.arguments) for t in tcs], [("blender_open", {})])
        self.assertEqual(rest, "")
        # Flattened arguments (top-level args without nested "arguments" dict)
        tcs, rest = parse_leaked_tool_calls('```tool_call\n{"name": "load_tools", "groups": ["blender"]}\n```', allowed)
        self.assertEqual([(t.name, t.arguments) for t in tcs], [("load_tools", {"groups": ["blender"]})])
        # Zero-arg Python call inside tool_code fence
        tcs, rest = parse_leaked_tool_calls("```tool_code\nblender_open()\n```", allowed)
        self.assertEqual([(t.name, t.arguments) for t in tcs], [("blender_open", {})])
        # Unknown names must NEVER be treated as tool calls
        tcs, rest = parse_leaked_tool_calls('{"name": "Bob", "arguments": {}}', allowed)
        self.assertEqual(tcs, [])
        tcs, rest = parse_leaked_tool_calls('{"name": "Earth", "radius": 6371}', allowed)
        self.assertEqual(tcs, [])

    def test_43_addons_api_and_hidden_browser_tools(self):
        from core import components, local_models as lm
        from core.router import select_tools_for_turn

        async def _status():
            return {"running": True, "version": "0.0-test"}

        async def _installed(vram=None, max_age=20.0):
            return [{"name": "qwen3:8b", "size_gb": 5.2, "tools": True, "vision": False, "fits": True, "parameter_size": "8B"}]

        with patch.object(lm, "ollama_status", _status), patch.object(lm, "installed", _installed):
            r = self.client.get("/api/addons")
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json()
        self.assertEqual({c["id"] for c in d["components"]}, {"browser", "voice_out", "voice_in"})
        self.assertEqual(d["best_model"], "qwen3:8b")
        self.assertEqual(self.client.post("/api/addons/components/evil/install", headers=ORIGIN).status_code, 404)
        self.assertEqual(asyncio.run(components.install("nope"))["ok"], False)

        names = lambda tools: {t["function"]["name"] for t in tools}  # noqa: E731
        with patch.object(components, "available", lambda cid, max_age=30.0: False):
            no_browser = select_tools_for_turn(["files", "browser"], "open the website", is_remote=True)
        self.assertFalse(any(n.startswith("browser_") for n in names(no_browser)))
        with patch.object(components, "available", lambda cid, max_age=30.0: True):
            with_browser = select_tools_for_turn(["files", "browser"], "open the website", is_remote=True)
        self.assertTrue(any(n.startswith("browser_") for n in names(with_browser)))

    # ── files a turn produced → reply outputs / Media panel ───────────────
    def test_50_turn_outputs_collect(self):
        from core.turn_outputs import collect

        with tempfile.TemporaryDirectory(dir=_TMP_ROOT) as td:
            ws = Path(td) / "ws"
            (ws / "renders").mkdir(parents=True)
            (ws / "node_modules" / "x").mkdir(parents=True)
            old = ws / "old.png"
            old.write_bytes(b"x" * 10)
            os.utime(old, (time.time() - 3600, time.time() - 3600))
            since = time.time()
            (ws / "renders" / "frame_001.png").write_bytes(b"png" * 10)
            (ws / "anim.mp4").write_bytes(b"mp4" * 10)
            (ws / "node_modules" / "x" / "icon.png").write_bytes(b"png" * 10)
            (ws / "notes.py").write_text("print(1)")
            outside = Path(td) / "elsewhere" / "shot.webp"
            outside.parent.mkdir()
            outside.write_bytes(b"webp" * 10)
            outs = collect(str(ws), since, [f"Saved the screenshot to {outside} and renders/frame_001.png"])
            names = {o["name"] for o in outs}
            self.assertEqual(names, {"frame_001.png", "anim.mp4", "shot.webp"})
            kinds = {o["name"]: o["kind"] for o in outs}
            self.assertEqual(kinds["anim.mp4"], "video")
            self.assertEqual(kinds["frame_001.png"], "image")

    def test_51_reply_carries_outputs(self):
        from core.models import ChatResponse, ToolCall

        rt = AssistantRuntime(db_path=Path(self.tmp.name) / "outs.sqlite3", start_channels=False)
        ws = Path(self.tmp.name) / "outs_ws"
        ws.mkdir()
        svg = '<svg xmlns="http://www.w3.org/2000/svg" width="4" height="4"/>'
        script = [
            ChatResponse(tool_calls=[ToolCall(name="write_file", arguments={"path": "chart.svg", "content": svg}, call_id="w1")]),
            ChatResponse(content="I drew `chart.svg`."),
        ]

        class _B:
            name, model = "ollama", "fake"

            async def chat(self, messages, *, tools=None, **kw):
                return script.pop(0) if script else ChatResponse(content="done")

            async def chat_stream(self, m, **kw):
                yield ""

            async def embed(self, t, model=None):
                return None

        class _F:
            def get(self, b="ollama", model=None):
                return _B()

            async def close(self):
                return None

        rt.orchestrator.llm_factory = _F()
        rt.llm_factory = rt.orchestrator.llm_factory
        rt.orchestrator.tts = None
        sid = rt.db.create_session("age", title="Draw", workspace_dir=str(ws), backend="ollama", model="fake")["id"]
        res = asyncio.run(rt.orchestrator.chat_persona(persona_id="age", user_text="draw a chart", session_id=sid))
        outs = (res.meta or {}).get("outputs") or []
        self.assertEqual([o["name"] for o in outs], ["chart.svg"])
        last = rt.db.get_recent_messages(rt.db.persona_scope("age", sid), limit=1)[0]
        self.assertEqual(last["meta"]["outputs"][0]["kind"], "image")

    # ── built-in browser ─────────────────────────────────────────────────
    def test_60_browser_defaults(self):
        from capabilities import browser_controller as bc

        ctrl = bc.BrowserController()
        self.assertTrue(ctrl._gpu_enabled)  # hardware rendering unless turned off
        self.assertTrue(ctrl.get_cached_state()["gpu_enabled"])  # the UI toggle shows the real mode
        args = bc._gpu_launch_args()
        self.assertIn("--use-gl=angle", args)
        self.assertNotIn("--disable-gpu", args)
        ua = bc._desktop_user_agent("143.0.7499.40")
        self.assertIn("Chrome/143.0.0.0", ua)
        self.assertNotIn("Headless", ua)
        with patch.object(bc.settings, "get", side_effect=lambda k, d=None: False if k == "capabilities.browser_gpu" else d):
            self.assertFalse(bc.BrowserController()._gpu_enabled)

    # ── cross-platform lifecycle (own registry folder — never the real one) ──
    def setUp(self):
        run_tmp = Path(self.tmp.name) / "run"
        run_tmp.mkdir(exist_ok=True)
        self._run_patch = patch.object(lifecycle, "run_dir", lambda: run_tmp)
        self._run_patch.start()

    def tearDown(self):
        self._run_patch.stop()

    def test_30_lifecycle_track_and_terminate(self):
        self.assertTrue(str(lifecycle._registry_path()).startswith(self.tmp.name))
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            lifecycle.track(proc.pid, kind="process", label="test-sleeper")
            alive = [e for e in lifecycle.list_alive({"process"}) if e["pid"] == proc.pid]
            self.assertEqual(len(alive), 1)
            closed = lifecycle.terminate_tracked({"process"}, timeout=5)
            self.assertTrue(any("test-sleeper" in c for c in closed))
            proc.wait(timeout=5)
            self.assertFalse([e for e in lifecycle.list_alive({"process"}) if e["pid"] == proc.pid])
        finally:
            if proc.poll() is None:
                proc.kill()

    def test_31_recycled_pid_is_not_killed(self):
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            time.sleep(0.2)
            self.assertFalse(lifecycle.terminate_tree(proc.pid, start_ticks=12345.0, timeout=1))
            self.assertIsNone(proc.poll())
        finally:
            proc.kill()
            proc.wait(timeout=5)

    def test_45_interactive_pty_terminal_ws(self):
        if os.name == "nt":
            self.skipTest("POSIX PTY test")
        sub = Path(self.tmp.name) / "pty_sub"
        sub.mkdir(exist_ok=True)
        with self.client.websocket_connect(
            f"/ws/terminal?cwd={self.tmp.name}&cols=100&rows=24",
            headers={"Origin": "http://testserver"},
        ) as ws:
            ready = ws.receive_json()
            self.assertEqual(ready.get("type"), "ready")
            self.assertTrue(ready.get("pty"))
            # Wait for initial prompt
            seen_prompt = False
            for _ in range(30):
                ev = ws.receive_json()
                if ev.get("type") == "prompt":
                    seen_prompt = True
                    break
            self.assertTrue(seen_prompt)

            # Run a real command + cd inside persistent PTY and verify live output & CWD update
            ws.send_json({"type": "input", "data": f"cd {sub} && echo PTY_LIVE_OK\n"})
            out_buf = ""
            new_cwd = ""
            for _ in range(40):
                ev = ws.receive_json()
                if ev.get("type") == "data":
                    out_buf += ev.get("text", "")
                elif ev.get("type") == "cwd":
                    new_cwd = ev.get("cwd", "")
                elif ev.get("type") == "prompt":
                    break
            self.assertIn("PTY_LIVE_OK", out_buf)
            self.assertEqual(Path(new_cwd).resolve(), sub.resolve())

            # Secret password detection (`read -s` disables PTY ECHO while ICANON stays enabled)
            ws.send_json({"type": "input", "data": 'read -s -p "Secret:" pw; echo "GOT:$pw"\n'})
            saw_secret_on = False
            for _ in range(30):
                ev = ws.receive_json()
                if ev.get("type") == "secret" and ev.get("enabled"):
                    saw_secret_on = True
                    break
            self.assertTrue(saw_secret_on)
            ws.send_json({"type": "input", "data": "hunter2\n"})
            out2 = ""
            for _ in range(40):
                ev = ws.receive_json()
                if ev.get("type") == "data":
                    out2 += ev.get("text", "")
                elif ev.get("type") == "prompt":
                    break
            self.assertIn("GOT:hunter2", out2)

    def test_qwen4_multilevel_think_and_hysteresis_pruning_and_wayland_gpu(self):
        """v1.3.23: qwen4 think levels, KV-cache hysteresis pruning, and Wayland+NVIDIA auto software GPU."""
        from unittest import mock
        from core.llm.ollama import OllamaBackend, estimate_messages_tokens
        from core.orchestrator import _prune_inflight_messages
        import scripts.my_assistant_ctl as ctl

        ob = OllamaBackend(model="qwen4:latest")
        msg = [{"role": "user", "content": "hi"}]
        self.assertIs(ob._build_payload(msg, effort="low")["think"], False)
        self.assertEqual(ob._build_payload(msg, effort="medium")["think"], "low")
        self.assertEqual(ob._build_payload(msg, effort="high")["think"], "high")
        self.assertEqual(ob._build_payload(msg, effort="extra")["think"], "xhigh")
        # Gemma4 still uses boolean True/False
        ob_g = OllamaBackend(model="gemma4:26b")
        self.assertIs(ob_g._build_payload(msg, effort="low")["think"], False)
        self.assertIs(ob_g._build_payload(msg, effort="medium")["think"], True)
        self.assertIs(ob_g._build_payload(msg, effort="high")["think"], True)

        # Hysteresis pruning: once triggered, leaves enough headroom that the next step does NOT prune immediately
        msgs = [{"role": "system", "content": "SYS"}, {"role": "user", "content": "do it"}]
        for i in range(12):
            msgs.append({"role": "assistant", "content": "", "tool_calls": [{"id": f"c{i}", "function": {"name": "read_file", "arguments": {"path": f"f{i}"}}}]})
            msgs.append({"role": "tool", "tool_call_id": f"c{i}", "name": "read_file", "content": f"R{i} " + "x" * 6000})
        n1 = _prune_inflight_messages(msgs, budget_tokens=16000, keep_recent_tool_results=3)
        self.assertGreaterEqual(n1, 2)
        after_tok = estimate_messages_tokens(msgs)
        self.assertLessEqual(after_tok, int(16000 * 0.78))
        # Adding one small follow-up tool result must NOT trigger another prune immediately
        msgs.append({"role": "assistant", "content": "", "tool_calls": [{"id": "c_next", "function": {"name": "read_file", "arguments": {"path": "next"}}}]})
        msgs.append({"role": "tool", "tool_call_id": "c_next", "name": "read_file", "content": "ok " + "z" * 1200})
        n2 = _prune_inflight_messages(msgs, budget_tokens=16000, keep_recent_tool_results=3)
        self.assertEqual(n2, 0)

        # Auto software GPU detection on Linux Wayland + NVIDIA
        with mock.patch.object(ctl.settings, "get", return_value="auto"), \
             mock.patch.object(ctl.sys, "platform", "linux"), \
             mock.patch.dict(os.environ, {"XDG_SESSION_TYPE": "wayland"}, clear=False), \
             mock.patch.object(ctl.Path, "exists", return_value=True):
            self.assertTrue(ctl._should_use_software_gpu())
        with mock.patch.object(ctl.settings, "get", return_value=False):
            self.assertFalse(ctl._should_use_software_gpu())
        with mock.patch.object(ctl.settings, "get", return_value=True):
            self.assertTrue(ctl._should_use_software_gpu())

    def test_windows_launcher_browser_shortcuts_and_graceful_shutdown(self):
        """Windows launcher: Brave/default browser priority, Start Menu cleanup, launcher logging, graceful server exit."""
        from types import SimpleNamespace
        from unittest import mock
        import scripts.my_assistant_ctl as ctl

        # 1. Default browser family = brave puts brave.exe ahead of chrome.exe and msedge.exe
        with mock.patch.object(ctl, "_windows_default_browser_family", return_value="brave"):
            cands = ctl._windows_browser_candidates("")
        brave_idx = next(i for i, p in enumerate(cands) if p.lower().endswith("brave.exe"))
        edge_idx = next(i for i, p in enumerate(cands) if p.lower().endswith("msedge.exe"))
        self.assertLess(brave_idx, edge_idx)

        # 2. Explicit preferred short name ("chrome") beats default ("brave")
        with mock.patch.object(ctl, "_windows_default_browser_family", return_value="brave"):
            cands_ch = ctl._windows_browser_candidates("chrome")
        chrome_idx = next(i for i, p in enumerate(cands_ch) if p.lower().endswith("chrome.exe"))
        brave_idx2 = next(i for i, p in enumerate(cands_ch) if p.lower().endswith("brave.exe"))
        self.assertLess(chrome_idx, brave_idx2)

        # 3. _app_window_cmd picks the first existing Windows candidate
        with tempfile.TemporaryDirectory(dir=_TMP_ROOT) as td:
            fake_brave = Path(td) / "brave.exe"
            fake_brave.write_bytes(b"")
            with mock.patch.object(ctl, "IS_WINDOWS", True), \
                 mock.patch.object(ctl.sys, "platform", "win32"), \
                 mock.patch.object(ctl.settings, "get", return_value=""), \
                 mock.patch.object(ctl, "_windows_browser_candidates", return_value=[str(fake_brave)]):
                cmd = ctl._app_window_cmd()
            self.assertEqual(cmd, [str(fake_brave), f"--app={ctl.URL}"])

        # 4. Legacy Start Menu shutdown shortcut cleanup removes only the shutdown shortcut
        with tempfile.TemporaryDirectory(dir=_TMP_ROOT) as td:
            sm = Path(td) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / ctl.PRODUCT_NAME
            sm.mkdir(parents=True)
            keep_lnk = sm / f"{ctl.PRODUCT_NAME}.lnk"
            drop_lnk = sm / f"{ctl.PRODUCT_NAME} - Shut down everything.lnk"
            keep_lnk.write_bytes(b"open")
            drop_lnk.write_bytes(b"stop")
            with mock.patch.object(ctl, "IS_WINDOWS", True), \
                 mock.patch.dict(os.environ, {"APPDATA": td}, clear=False):
                ctl._cleanup_legacy_windows_shortcuts()
            self.assertTrue(keep_lnk.exists())
            self.assertFalse(drop_lnk.exists())

        # 5. install.ps1 does not create the conflicting Start Menu shutdown shortcut and cleans legacy copies
        ps1 = (Path(__file__).resolve().parent.parent / "install.ps1").read_text(encoding="utf-8")
        self.assertNotIn('New-Shortcut (Join-Path $StartMenu "Blob Assistant - Shut down everything.lnk")', ps1)
        self.assertIn("LegacyStopShortcut", ps1)

        # 6. Urgent _notify writes to launcher.log without blocking when stdout is attached
        with tempfile.TemporaryDirectory(dir=_TMP_ROOT) as td:
            log_file = Path(td) / "launcher.log"
            with mock.patch.object(ctl, "_launcher_log_path", return_value=log_file), \
                 mock.patch.object(ctl, "_is_windowless_windows", return_value=False):
                ctl._notify("Port 8090 busy test", urgent=True)
            self.assertTrue(log_file.exists())
            self.assertIn("Port 8090 busy test", log_file.read_text(encoding="utf-8"))

        # 7. /api/system/shutdown uses uvicorn_server.should_exit = True instead of hard-killing on Windows
        fake_srv = SimpleNamespace(should_exit=False)
        self.app.state.uvicorn_server = fake_srv
        self.rt._full_cleanup = None
        try:
            with mock.patch.object(self.rt.vram, "evict_all_vram", return_value={"unloaded_ollama": []}), \
                 mock.patch("core.daemon.threading.Timer") as mock_timer:
                r = self.client.post("/api/system/shutdown", json={"close_apps": False}, headers=ORIGIN)
            self.assertEqual(r.status_code, 200, r.text)
            mock_timer.assert_called_once()
            deadline = time.monotonic() + 3.0
            while not fake_srv.should_exit and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(fake_srv.should_exit)
        finally:
            self.app.state.uvicorn_server = None
            self.rt._full_cleanup = None
            self.rt._shutdown_watchdog = None


if __name__ == "__main__":
    unittest.main(verbosity=2)
