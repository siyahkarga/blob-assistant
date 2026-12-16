"""
Blob Assistant — Tests for Official External CLI Harnesses, DeepSeek reasoning_content
round-trip, Contacts Wall isolation, and "Continue in Blob" for imported agent chats.

Run:  PYTHONPATH=. python tests/test_cli_harnesses.py
"""

from __future__ import annotations

import os as _os
import tempfile as _tempfile
from pathlib import Path as _Path

_TMP_ROOT = _os.environ.get("MY_ASSISTANT_TEST_TMP") or None
_ROOT = _tempfile.mkdtemp(prefix="ma_cli_test_", dir=_TMP_ROOT)
_os.environ["MY_ASSISTANT_DATA_DIR"] = str(_Path(_ROOT) / "data")
_os.environ["MY_ASSISTANT_USER_PERSONAS_DIR"] = str(_Path(_ROOT) / "personas")
_os.environ["CLAUDE_CONFIG_DIR"] = str(_Path(_ROOT) / "claude")

import asyncio  # noqa: E402
import atexit  # noqa: E402
import json  # noqa: E402
import shutil  # noqa: E402
import stat  # noqa: E402
import sys  # noqa: E402
import unittest  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest import mock  # noqa: E402

import yaml  # noqa: E402

import config.settings as _cs  # noqa: E402

_CFG = _Path(_ROOT) / "cfg"
_CFG.mkdir(parents=True, exist_ok=True)
_cs.LOCAL_CONFIG_PATH = _CFG / "local_config.yaml"
_cs.LEGACY_REPO_LOCAL_CONFIG_PATH = _CFG / "legacy_local_config.yaml"
_cs.LOCAL_CONFIG_PATH.write_text(
    yaml.safe_dump({"security": {"allowed_hosts": ["testserver"]}, "update": {"auto_check": False}}),
    encoding="utf-8",
)
_cs.settings.reload()
atexit.register(lambda: shutil.rmtree(_ROOT, ignore_errors=True))

from fastapi.testclient import TestClient  # noqa: E402

from capabilities import load_all_capabilities  # noqa: E402
from core import cli_harnesses as ch  # noqa: E402
from core.daemon import AssistantRuntime, create_app  # noqa: E402
from core.llm.openai_compat import OpenAICompatBackend  # noqa: E402

ORIGIN = {"Origin": "http://testserver"}
CLAUDE_SID = "11111111-2222-4333-8444-555555555555"


def _make_mock_cli(tmp_dir: Path, name: str, script_body: str) -> Path:
    """Create a cross-platform executable wrapper running a Python script."""
    py_script = tmp_dir / f"{name}.py"
    py_script.write_text(script_body, encoding="utf-8")
    if os.name == "nt":
        wrapper = tmp_dir / f"{name}.cmd"
        wrapper.write_text(f'@echo off\r\n"{sys.executable}" "{py_script}" %*\r\n', encoding="utf-8")
        return wrapper
    wrapper = tmp_dir / name
    wrapper.write_text(f'#!/usr/bin/env bash\nexec "{sys.executable}" "{py_script}" "$@"\n', encoding="utf-8")
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IEXEC)
    return wrapper


os = _os


class CliHarnessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        load_all_capabilities()
        cls.work = Path(_ROOT) / "workspace"
        cls.work.mkdir(parents=True, exist_ok=True)
        cls.rt = AssistantRuntime(db_path=Path(_ROOT) / "cli_test.sqlite3", start_channels=False)
        cls.app = create_app(cls.rt)
        cls.client_cm = TestClient(cls.app)
        cls.client = cls.client_cm.__enter__()
        if cls.client.get("/api/auth/status").json().get("needs_setup"):
            cls.client.post("/api/auth/setup", json={"password": "Correct-Horse-9"}, headers=ORIGIN)
        r = cls.client.post("/api/auth/login", json={"password": "Correct-Horse-9"}, headers=ORIGIN)
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client_cm.__exit__(None, None, None)

    def test_01_command_builders_for_all_five_clis(self):
        # Claude Code: fresh + resume + plan mode
        argv, stdin_txt = ch.build_cli_command(
            "claude_cli", "/usr/bin/claude", "hello world", model="sonnet", permission_mode="plan"
        )
        self.assertEqual(stdin_txt, "hello world")
        self.assertIn("--output-format", argv)
        self.assertIn("stream-json", argv)
        self.assertIn("--model", argv)
        self.assertIn("sonnet", argv)
        self.assertIn("--permission-mode", argv)
        self.assertIn("plan", argv)

        argv2, _ = ch.build_cli_command(
            "claude_cli", "/usr/bin/claude", "follow up", model="default", cli_session_id=CLAUDE_SID, permission_mode="auto"
        )
        self.assertNotIn("--model", argv2)
        self.assertIn("--resume", argv2)
        self.assertIn(CLAUDE_SID, argv2)
        self.assertIn("acceptEdits", argv2)

        # Gemini CLI
        g_argv, g_in = ch.build_cli_command(
            "gemini_cli", "/usr/bin/gemini", "explain", model="gemini-2.5-pro", cli_session_id="g-1", permission_mode="auto"
        )
        self.assertIsNone(g_in)
        self.assertIn("--output-format", g_argv)
        self.assertIn("stream-json", g_argv)
        self.assertIn("-m", g_argv)
        self.assertIn("gemini-2.5-pro", g_argv)
        self.assertIn("--resume", g_argv)
        self.assertIn("auto_edit", g_argv)

        # Codex CLI: fresh vs resume
        cx1, cx_in1 = ch.build_cli_command("codex_cli", "/usr/bin/codex", "fix bug", model="o3", permission_mode="plan")
        self.assertEqual(cx_in1, "fix bug")
        self.assertIn("exec", cx1)
        self.assertIn("--json", cx1)
        self.assertIn("read-only", cx1)
        self.assertIn("o3", cx1)

        cx2, _ = ch.build_cli_command("codex_cli", "/usr/bin/codex", "next", cli_session_id="thr_99")
        self.assertEqual(cx2[1:4], ["exec", "resume", "thr_99"])

        # OpenCode & DeepSeek Harness
        oc, _ = ch.build_cli_command("opencode_cli", "/usr/bin/opencode", "hi", cli_session_id="oc-1")
        self.assertIn("run", oc)
        self.assertIn("-s", oc)
        self.assertIn("oc-1", oc)

        ds, ds_in = ch.build_cli_command("deepseek_cli", "/usr/bin/dsh", "hi", model="deepseek-reasoner", cli_session_id="dsh-7")
        self.assertEqual(ds_in, "hi")
        self.assertIn("headless", ds)
        self.assertIn("--json", ds)
        self.assertIn("--session-id", ds)
        self.assertIn("dsh-7", ds)

    def test_02_stream_parsers_cover_all_clis(self):
        # Claude Code partial delta + thinking + tool + result
        e1 = ch.parse_cli_stream_line("claude_cli", json.dumps({"type": "system", "session_id": CLAUDE_SID}))
        self.assertTrue(any(e["type"] == "session" and e["session_id"] == CLAUDE_SID for e in e1))

        e2 = ch.parse_cli_stream_line(
            "claude_cli",
            json.dumps({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Mer"}}}),
        )
        self.assertEqual(e2, [{"type": "delta", "text": "Mer"}])

        e3 = ch.parse_cli_stream_line(
            "claude_cli",
            json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Read", "input": {"path": "a.py"}}]}}),
        )
        self.assertTrue(any(e["type"] == "tool_start" and e["tool"] == "Read" for e in e3))

        # Gemini CLI
        g1 = ch.parse_cli_stream_line("gemini_cli", json.dumps({"type": "init", "session_id": "gem-42"}))
        self.assertTrue(any(e["type"] == "session" and e["session_id"] == "gem-42" for e in g1))
        g2 = ch.parse_cli_stream_line("gemini_cli", json.dumps({"type": "message", "role": "assistant", "content": "Hi", "delta": True}))
        self.assertEqual(g2, [{"type": "delta", "text": "Hi"}])
        g3 = ch.parse_cli_stream_line("gemini_cli", json.dumps({"type": "tool_use", "tool_name": "read_file", "parameters": {"path": "x"}}))
        self.assertEqual(g3[0]["type"], "tool_start")

        # Codex CLI
        c1 = ch.parse_cli_stream_line("codex_cli", json.dumps({"type": "thread.started", "thread_id": "th-7"}))
        self.assertTrue(any(e["type"] == "session" and e["session_id"] == "th-7" for e in c1))
        c2 = ch.parse_cli_stream_line(
            "codex_cli",
            json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "Done!"}}),
        )
        self.assertEqual(c2, [{"type": "text", "text": "Done!"}])

        # Plain-text fallback
        raw = ch.parse_cli_stream_line("deepseek_cli", "plain output line")
        self.assertEqual(raw, [{"type": "raw", "text": "plain output line"}])

    def test_03_deepseek_reasoning_content_roundtrip(self):
        bk = OpenAICompatBackend(name="deepseek", base_url="https://api.deepseek.com/v1", model="deepseek-reasoner", api_key="sk-test")
        msgs = [
            {"role": "user", "content": "turn 1"},
            {
                "role": "assistant",
                "content": "",
                "_reasoning_content": "old turn thought",
                "tool_calls": [{"id": "c1", "function": {"name": "read_file", "arguments": {"path": "a"}}}],
            },
            {"role": "tool", "tool_call_id": "c1", "name": "read_file", "content": "ok"},
            {"role": "assistant", "content": "answer 1"},
            {"role": "user", "content": "turn 2"},
            {
                "role": "assistant",
                "content": "",
                "_reasoning_content": "current turn thought",
                "tool_calls": [{"id": "c2", "function": {"name": "grep_code", "arguments": {"q": "x"}}}],
            },
            {"role": "tool", "tool_call_id": "c2", "name": "grep_code", "content": "match"},
        ]
        norm = bk._normalize_messages(msgs, model="deepseek-reasoner")
        # Older turn assistant tool_call must NOT carry reasoning_content
        self.assertNotIn("reasoning_content", norm[1])
        # Current turn assistant tool_call MUST carry reasoning_content
        self.assertEqual(norm[5].get("reasoning_content"), "current turn thought")

        # 400 fallback strips reasoning_content cleanly
        payload = {"model": "deepseek-reasoner", "messages": norm}
        self.assertTrue(bk._adapt_on_400(payload, "Unknown field: reasoning_content"))
        self.assertNotIn("reasoning_content", payload["messages"][5])

        # Non-DeepSeek provider does not inject reasoning_content
        oai = OpenAICompatBackend(name="openai", base_url="https://api.openai.com/v1", model="gpt-4.1", api_key="sk-test")
        norm_oai = oai._normalize_messages(msgs, model="gpt-4.1")
        self.assertNotIn("reasoning_content", norm_oai[5])

    def test_04_live_mock_cli_execution_resume_and_orchestrator(self):
        mock_body = r'''
import json, sys
args = sys.argv[1:]
if "--version" in args:
    print("claude 2.0.0-mock")
    sys.exit(0)
prompt = sys.stdin.read().strip()
resumed = args[args.index("--resume") + 1] if "--resume" in args else ""
sid = resumed or "mock-cli-sid-777"
print(json.dumps({"type": "system", "session_id": sid}), flush=True)
print(json.dumps({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "Checking prompt..."}}}), flush=True)
print(json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Read", "input": {"path": "README.md"}}]}}), flush=True)
print(json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "name": "Read", "content": "ok"}]}}), flush=True)
reply = f"RESUMED({resumed}): {prompt}" if resumed else f"FRESH: {prompt}"
for part in (reply[:6], reply[6:]):
    print(json.dumps({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": part}}}), flush=True)
print(json.dumps({"type": "result", "session_id": sid, "result": reply, "usage": {"input_tokens": 12, "output_tokens": 8}}), flush=True)
'''
        bin_dir = Path(_ROOT) / "mock_bin"
        bin_dir.mkdir(exist_ok=True)
        mock_exe = _make_mock_cli(bin_dir, "mock_claude", mock_body)

        # Configure mock_exe through the real HTTP API
        r_cfg = self.client.post("/api/providers/claude_cli/cli-config", json={"exe": str(mock_exe)}, headers=ORIGIN)
        self.assertEqual(r_cfg.status_code, 200, r_cfg.text)
        body_cfg = r_cfg.json()
        self.assertTrue(body_cfg["ok"])
        self.assertTrue(body_cfg["provider"]["configured"])
        self.assertIn("2.0.0-mock", body_cfg["provider"]["version"])

        # Providers list exposes all 5 CLI harnesses with auth == "cli"
        provs = self.client.get("/api/providers").json()["providers"]
        cli_ids = {p["id"] for p in provs if p.get("auth") == "cli"}
        self.assertEqual(cli_ids, {"claude_cli", "gemini_cli", "codex_cli", "opencode_cli", "deepseek_cli"})

        # Create a Blob Agent session bound to claude_cli and run 2 turns through orchestrator
        sess = self.rt.db.create_session("age", title="CLI test", workspace_dir=str(self.work), backend="claude_cli", model="sonnet")
        streamed1: list[str] = []

        async def _cb1(chunk: str) -> None:
            streamed1.append(chunk)

        res1 = asyncio.run(
            self.rt.orchestrator.chat_persona(
                persona_id="age",
                user_text="Merhaba Claude",
                session_id=sess["id"],
                stream_callback=_cb1,
            )
        )
        self.assertEqual(res1.text, "FRESH: Merhaba Claude")
        self.assertEqual("".join(streamed1), "FRESH: Merhaba Claude")
        self.assertEqual(res1.meta.get("cli_session_id"), "mock-cli-sid-777")
        self.assertEqual(res1.meta.get("tool_count"), 1)
        self.assertIn("Checking prompt", res1.meta.get("thinking", ""))

        # Turn 2 must automatically pass `--resume mock-cli-sid-777`!
        res2 = asyncio.run(
            self.rt.orchestrator.chat_persona(
                persona_id="age",
                user_text="Devam et",
                session_id=sess["id"],
            )
        )
        self.assertEqual(res2.text, "RESUMED(mock-cli-sid-777): Devam et")

        # Refresh endpoint works for CLI harnesses too
        r_ref = self.client.post("/api/providers/claude_cli/refresh", headers=ORIGIN)
        self.assertEqual(r_ref.status_code, 200, r_ref.text)
        self.assertTrue(r_ref.json()["provider"]["configured"])

    def test_05_contacts_wall_blocks_cli_harness_for_assistant_persona(self):
        # Assistant persona has contact access — must stay local Ollama even if configured to claude_cli
        ass_persona = self.rt.personas.get("ass")
        orig_bk, orig_m = ass_persona.backend, ass_persona.model
        try:
            ass_persona.backend = "claude_cli"
            ass_persona.model = "sonnet"
            eff_bk, _ = self.rt.orchestrator._resolve_session_model(ass_persona, None)
            self.assertEqual(eff_bk, "ollama")
        finally:
            ass_persona.backend, ass_persona.model = orig_bk, orig_m

    def test_06_continue_imported_claude_chat_in_blob(self):
        # Create a mock Claude Code session file on disk and import it via /api/agent-chats/import
        proj_dir = Path(_os.environ["CLAUDE_CONFIG_DIR"]) / "projects" / "testproj"
        proj_dir.mkdir(parents=True, exist_ok=True)
        jsonl = proj_dir / f"{CLAUDE_SID}.jsonl"
        rows = [
            {"type": "user", "cwd": str(self.work), "timestamp": "2026-12-15T10:00:00Z", "message": {"role": "user", "content": "Build a CLI helper"}},
            {"type": "assistant", "cwd": str(self.work), "timestamp": "2026-12-15T10:00:05Z", "message": {"role": "assistant", "content": [{"type": "text", "text": "Sure, I built it."}]}},
        ]
        jsonl.write_text("\n".join(json.dumps(x, separators=(",", ":")) for x in rows) + "\n", encoding="utf-8")

        imp = self.client.post("/api/agent-chats/import", json={"agents": ["claude_code"]}, headers=ORIGIN)
        self.assertEqual(imp.status_code, 200, imp.text)
        self.assertEqual(imp.json()["imported"]["claude_code"], 1)

        # Transcript includes cli_id == "claude_cli"
        tr = self.client.get(f"/api/agent-chats/claude_code/{CLAUDE_SID}").json()
        self.assertEqual(tr["cli_id"], "claude_cli")

        # Continue in Blob creates a live claude_cli session linked to CLAUDE_SID and imports history
        cont1 = self.client.post(f"/api/agent-chats/claude_code/{CLAUDE_SID}/continue-in-blob", headers=ORIGIN)
        self.assertEqual(cont1.status_code, 200, cont1.text)
        d1 = cont1.json()
        self.assertTrue(d1["ok"])
        self.assertFalse(d1["reused"])
        sess = d1["session"]
        self.assertEqual(sess["backend"], "claude_cli")
        self.assertEqual(sess["model"], "default")
        self.assertEqual(self.rt.db.get_kv(ch.cli_session_kv_key(sess["id"], "claude_cli")), CLAUDE_SID)

        msgs = self.rt.db.get_recent_messages(self.rt.db.persona_scope("age", sess["id"]), limit=20)
        self.assertEqual(len(msgs), 2)
        self.assertIn("Build a CLI helper", msgs[0]["content"])

        # Second click reuses the exact same Blob session and updates model/effort if specified
        cont2 = self.client.post(
            f"/api/agent-chats/claude_code/{CLAUDE_SID}/continue-in-blob",
            json={"model": "opus", "effort": "high"},
            headers=ORIGIN,
        )
        self.assertEqual(cont2.status_code, 200, cont2.text)
        self.assertTrue(cont2.json()["reused"])
        self.assertEqual(cont2.json()["session"]["id"], sess["id"])
        self.assertEqual(cont2.json()["session"]["model"], "opus")
        self.assertEqual(cont2.json()["session"]["effort"], "high")

    def test_07_find_exe_discovers_desktop_bundled_clis_on_windows(self):
        from core import agent_chats as ag

        with _tempfile.TemporaryDirectory(dir=_TMP_ROOT) as td:
            fake_home = Path(td) / "home"
            fake_local = Path(td) / "localapp"
            fake_roaming = Path(td) / "roaming"
            codex_exe = fake_home / ".codex" / "plugins" / ".plugin-appserver" / "codex.exe"
            codex_exe.parent.mkdir(parents=True)
            codex_exe.write_bytes(b"")
            oc_v1_exe = fake_local / "opencode" / "opencode-cli.exe"
            oc_v1_exe.parent.mkdir(parents=True)
            oc_v1_exe.write_bytes(b"")
            with mock.patch("core.agent_chats.shutil.which", return_value=None), \
                 mock.patch("core.agent_chats.platform.system", return_value="Windows"), \
                 mock.patch("core.agent_chats.Path.home", return_value=fake_home), \
                 mock.patch.dict(os.environ, {"LOCALAPPDATA": str(fake_local), "APPDATA": str(fake_roaming)}, clear=False):
                self.assertEqual(ag.find_exe("codex"), str(codex_exe))
                self.assertEqual(ag.find_exe("opencode"), str(oc_v1_exe))

                # OpenCode Desktop v2 CLI under %APPDATA%\ai.opencode.desktop\cli\<ver>\opencode-cli.exe takes priority
                oc_v2_exe = fake_roaming / "ai.opencode.desktop" / "cli" / "2.5.1-x64" / "opencode-cli.exe"
                oc_v2_exe.parent.mkdir(parents=True)
                oc_v2_exe.write_bytes(b"")
                self.assertEqual(ag.find_exe("opencode"), str(oc_v2_exe))

    def test_08_live_model_parsers_and_per_model_effort_forwarding(self):
        # OpenCode v1 (`opencode models --verbose`): free tier, exact variants vs fixed
        sample_oc = "\n".join([
            "opencode/big-pickle",
            json.dumps({"id": "big-pickle", "providerID": "opencode", "name": "Big Pickle", "cost": {"input": 0, "output": 0}, "capabilities": {"reasoning": True}, "variants": {}}),
            "opencode/muse-ember-1.1-free",
            json.dumps({"id": "muse-ember-1.1-free", "providerID": "opencode", "name": "Muse Ember Free", "cost": {"input": 0, "output": 0}, "capabilities": {"reasoning": True}, "variants": {"none": {}, "low": {}, "medium": {}, "high": {}, "xhigh": {}}}),
            "ollama/gemma3:4b",
            json.dumps({"id": "gemma3:4b", "providerID": "ollama", "name": "Gemma 3 4B", "cost": {"input": 0, "output": 0}, "capabilities": {"reasoning": False}, "variants": {}}),
        ])
        oc_models = ch.parse_opencode_models_verbose(sample_oc)
        by_name = {m["name"]: m for m in oc_models}
        self.assertEqual(by_name["opencode/big-pickle"]["tier"], "Free")
        self.assertTrue(by_name["opencode/big-pickle"]["effort_fixed"])
        self.assertEqual(by_name["opencode/big-pickle"]["effort_levels"], [])
        self.assertFalse(by_name["opencode/muse-ember-1.1-free"]["effort_fixed"])
        self.assertEqual([e["id"] for e in by_name["opencode/muse-ember-1.1-free"]["effort_levels"]], ["none", "low", "medium", "high", "xhigh"])
        self.assertEqual(by_name["ollama/gemma3:4b"]["tier"], "Local")

        # OpenCode v2 (`opencode models` plain slugs + ~/.cache/opencode/models.json `reasoning_options`)
        sample_oc_v2 = "opencode/big-pickle\nopencode/muse-ember-1.1-free\nollama/gemma3:4b\n"
        cache_v2 = {
            "opencode/big-pickle": {"name": "Big Pickle", "cost": {"input": 0, "output": 0}, "reasoning": True},
            "opencode/muse-ember-1.1-free": {
                "name": "Muse Ember Free",
                "cost": {"input": 0, "output": 0},
                "reasoning": True,
                "reasoning_options": [
                    {"type": "toggle"},
                    {"type": "effort", "values": ["minimal", "low", "medium", "high", "xhigh", "max"]},
                ],
            },
            "ollama/gemma3:4b": {"name": "Gemma 3 4B", "cost": {"input": 0, "output": 0}, "reasoning": False},
        }
        oc_v2_models = ch.parse_opencode_models_verbose(sample_oc_v2, cache_map=cache_v2)
        by_v2 = {m["name"]: m for m in oc_v2_models}
        self.assertEqual(by_v2["opencode/big-pickle"]["tier"], "Free")
        self.assertTrue(by_v2["opencode/big-pickle"]["effort_fixed"])
        self.assertEqual(by_v2["opencode/muse-ember-1.1-free"]["tier"], "Free")
        self.assertEqual(
            [e["id"] for e in by_v2["opencode/muse-ember-1.1-free"]["effort_levels"]],
            ["none", "minimal", "low", "medium", "high", "xhigh", "max"],
        )
        self.assertEqual(by_v2["ollama/gemma3:4b"]["tier"], "Local")

        # Codex models_cache.json parser
        cx_cache = {
            "models": [
                {"slug": "gpt-6.3-astra", "display_name": "GPT-6.3-Astra", "visibility": "list", "default_reasoning_level": "medium",
                 "supported_reasoning_levels": [{"effort": "low", "description": "Fast"}, {"effort": "medium", "description": "Balanced"}, {"effort": "xhigh", "description": "Deep"}, {"effort": "ultra", "description": "Ultra"}]},
                {"slug": "hidden-model", "display_name": "Hidden", "visibility": "hide", "supported_reasoning_levels": []},
            ]
        }
        cx_models = ch.parse_codex_models_cache(cx_cache)
        self.assertEqual(len(cx_models), 1)
        self.assertEqual(cx_models[0]["name"], "gpt-6.3-astra")
        self.assertEqual([e["id"] for e in cx_models[0]["effort_levels"]], ["low", "medium", "xhigh", "ultra"])

        # Effort forwarding respects valid_efforts (OpenCode v1 & v2, Codex, Claude)
        oc_cmd_ok, _ = ch.build_cli_command("opencode_cli", "/bin/opencode", "hi", model="opencode/muse-ember-1.1-free", effort="xhigh", valid_efforts=["none", "low", "medium", "high", "xhigh"])
        self.assertIn("--variant", oc_cmd_ok)
        self.assertIn("xhigh", oc_cmd_ok)
        self.assertIn("--thinking", oc_cmd_ok)

        oc_cmd_fixed, _ = ch.build_cli_command("opencode_cli", "/bin/opencode", "hi", model="opencode/big-pickle", effort="high", valid_efforts=[])
        self.assertNotIn("--variant", oc_cmd_fixed)

        oc_v2_cmd, _ = ch.build_cli_command("opencode_cli", "/bin/opencode", "hi", model="opencode/muse-ember-1.1-free", effort="xhigh", valid_efforts=["none", "low", "medium", "high", "xhigh"], permission_mode="auto", opencode_v2=True)
        self.assertIn("opencode/muse-ember-1.1-free#xhigh", oc_v2_cmd)
        self.assertIn("--auto", oc_v2_cmd)
        self.assertNotIn("--variant", oc_v2_cmd)

        oc_v2_plan, _ = ch.build_cli_command("opencode_cli", "/bin/opencode", "hi", model="opencode/big-pickle", effort="high", valid_efforts=[], permission_mode="plan", opencode_v2=True)
        self.assertIn("opencode/big-pickle", oc_v2_plan)
        self.assertNotIn("opencode/big-pickle#high", oc_v2_plan)
        self.assertNotIn("--auto", oc_v2_plan)
        self.assertNotIn("--variant", oc_v2_plan)

        cx_cmd, _ = ch.build_cli_command("codex_cli", "/bin/codex", "hi", model="gpt-6.3-astra", effort="ultra", valid_efforts=["low", "medium", "high", "xhigh", "ultra"])
        self.assertIn("--skip-git-repo-check", cx_cmd)
        self.assertIn('model_reasoning_effort="ultra"', cx_cmd)

        cl_cmd, _ = ch.build_cli_command("claude_cli", "/bin/claude", "hi", model="opus", effort="max", valid_efforts=["low", "medium", "high", "max"])
        self.assertIn("--effort", cl_cmd)
        self.assertIn("max", cl_cmd)

        cl_haiku, _ = ch.build_cli_command("claude_cli", "/bin/claude", "hi", model="haiku", effort="high", valid_efforts=[])
        self.assertNotIn("--effort", cl_haiku)

    def test_09_opencode_v2_stream_events_bus_wiring_and_project_model_preserve(self):
        # 1. OpenCode v2 NDJSON events: step_start, reasoning, tool_use(completed+args), text, step_finish(tokens)
        e_start = ch.parse_cli_stream_line("opencode_cli", json.dumps({"type": "step_start", "sessionID": "ses_1", "part": {"type": "step-start"}}))
        self.assertTrue(any(e["type"] == "step_start" for e in e_start))
        self.assertTrue(any(e["type"] == "session" and e["session_id"] == "ses_1" for e in e_start))

        e_tool = ch.parse_cli_stream_line("opencode_cli", json.dumps({
            "type": "tool_use", "sessionID": "ses_1",
            "part": {"type": "tool", "tool": "shell", "state": {"status": "completed", "input": {"command": "npm install"}, "output": "added 42 packages"}},
        }))
        td = next(e for e in e_tool if e["type"] == "tool_done")
        self.assertEqual(td["tool"], "shell")
        self.assertEqual(td["args"], {"command": "npm install"})

        e_fin = ch.parse_cli_stream_line("opencode_cli", json.dumps({
            "type": "step_finish", "sessionID": "ses_1",
            "part": {"type": "step-finish", "reason": "stop", "tokens": {"input": 100, "output": 25, "reasoning": 40}},
        }))
        rf = next(e for e in e_fin if e["type"] == "result")
        self.assertEqual(rf["usage"].get("output"), 25)
        self.assertEqual(rf["usage"].get("reasoning"), 40)

        # 2. Live mock OpenCode CLI emits real `agent_progress` and `tool_activity` events on EventBus (not wrong names)
        mock_oc_body = r'''
import json, sys
args = sys.argv[1:]
if "--version" in args:
    print("opencode v2.5.1")
    sys.exit(0)
print(json.dumps({"type": "step_start", "sessionID": "ses_oc_9", "part": {"type": "step-start"}}), flush=True)
print(json.dumps({"type": "reasoning", "sessionID": "ses_oc_9", "part": {"type": "reasoning", "text": "Planning ocean shaders"}}), flush=True)
print(json.dumps({"type": "tool_use", "sessionID": "ses_oc_9", "part": {"type": "tool", "tool": "write", "state": {"status": "completed", "input": {"filePath": "index.html"}, "output": "ok"}}}), flush=True)
print(json.dumps({"type": "text", "sessionID": "ses_oc_9", "part": {"type": "text", "text": "Created index.html."}}), flush=True)
print(json.dumps({"type": "step_finish", "sessionID": "ses_oc_9", "part": {"type": "step-finish", "reason": "stop", "tokens": {"input": 200, "output": 30, "reasoning": 50}}}), flush=True)
'''
        bin_dir = Path(_ROOT) / "mock_bin"
        bin_dir.mkdir(exist_ok=True)
        mock_oc = _make_mock_cli(bin_dir, "mock_opencode", mock_oc_body)

        seen_events: list[tuple[str, dict]] = []

        class _CaptureBus:
            async def publish(self, etype: str, data: dict) -> None:
                seen_events.append((etype, data))

        streamed: list[str] = []

        async def _cb(chunk: str) -> None:
            streamed.append(chunk)

        res = asyncio.run(
            ch.run_cli_harness_turn(
                harness_id="opencode_cli",
                prompt="build ocean",
                workspace_dir=str(self.work),
                model="opencode/deepseek-v4.1-flash-free",
                effort="max",
                persona_id="age",
                blob_session_id="sess_live_oc",
                bus=_CaptureBus(),
                stream_callback=_cb,
                custom_exe=str(mock_oc),
            )
        )
        self.assertEqual(res.text, "Created index.html.")
        self.assertEqual("".join(streamed), "Created index.html.")
        ev_names = {t for t, _ in seen_events}
        self.assertIn("agent_progress", ev_names)
        self.assertIn("tool_activity", ev_names)
        self.assertNotIn("progress", ev_names)
        self.assertNotIn("tool_step", ev_names)
        self.assertTrue(any(t == "agent_progress" and "Planning ocean shaders" in str(d.get("thinking", "")) for t, d in seen_events))
        self.assertTrue(any(t == "tool_activity" and d.get("tool") == "write" and (d.get("args") or {}).get("filePath") == "index.html" for t, d in seen_events))

        # 3. Creating a project with model/effort preserves them on initial session; PATCH project_id preserves them too
        pdir1 = Path(_ROOT) / "proj_preserve_1"
        pdir1.mkdir(exist_ok=True)
        r_proj = self.client.post(
            "/api/projects",
            json={
                "name": "Ocean",
                "workspace_dir": str(pdir1),
                "create_initial_session": True,
                "backend": "opencode_cli",
                "model": "opencode/deepseek-v4.1-flash-free",
                "effort": "max",
                "permission_mode": "auto",
            },
            headers=ORIGIN,
        )
        self.assertEqual(r_proj.status_code, 200, r_proj.text)
        init_sess = r_proj.json()["session"]
        self.assertEqual(init_sess["backend"], "opencode_cli")
        self.assertEqual(init_sess["model"], "opencode/deepseek-v4.1-flash-free")
        self.assertEqual(init_sess["effort"], "max")

        # Standalone empty session configured with model/effort, then attached to project keeps model/effort AND gets project workspace_dir
        r_sa = self.client.post(
            "/api/personas/age/sessions",
            json={"title": "New Chat", "standalone": True, "backend": "opencode_cli", "model": "opencode/muse-ember-1.1-free", "effort": "xhigh"},
            headers=ORIGIN,
        )
        self.assertEqual(r_sa.status_code, 200, r_sa.text)
        sa_id = r_sa.json()["id"]
        r_att = self.client.patch(
            f"/api/personas/age/sessions/{sa_id}",
            json={"project_id": r_proj.json()["project"]["id"]},
            headers=ORIGIN,
        )
        self.assertEqual(r_att.status_code, 200, r_att.text)
        att_sess = r_att.json()
        self.assertEqual(att_sess["backend"], "opencode_cli")
        self.assertEqual(att_sess["model"], "opencode/muse-ember-1.1-free")
        self.assertEqual(att_sess["effort"], "xhigh")
        self.assertEqual(Path(att_sess["workspace_dir"]).resolve(), pdir1.resolve())


if __name__ == "__main__":
    unittest.main(verbosity=2)
