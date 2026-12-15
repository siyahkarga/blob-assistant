"""Contacts wall: online (remote) models never reach contacts — tools, models, files, sandbox, the app's own address."""

from __future__ import annotations

import os as _os
import tempfile as _tempfile
from pathlib import Path as _Path

_TMP_ROOT = _os.environ.get("MY_ASSISTANT_TEST_TMP") or None
_DATA = _tempfile.mkdtemp(prefix="ma_wall_data_", dir=_TMP_ROOT)
_os.environ["MY_ASSISTANT_DATA_DIR"] = _DATA  # never the real data folder
_os.environ.setdefault("MY_ASSISTANT_USER_PERSONAS_DIR", _tempfile.mkdtemp(prefix="ma_wall_personas_", dir=_TMP_ROOT))
_CFG = _tempfile.mkdtemp(prefix="ma_wall_cfg_", dir=_TMP_ROOT)


def _cleanup_tmp() -> None:
    import shutil as _sh

    for d in (_DATA, _CFG, _os.environ.get("MY_ASSISTANT_USER_PERSONAS_DIR", "")):
        if d and _os.path.basename(d).startswith("ma_wall_"):
            _sh.rmtree(d, ignore_errors=True)


import atexit as _atexit  # noqa: E402

_atexit.register(_cleanup_tmp)

import yaml  # noqa: E402

import config.settings as _cs  # noqa: E402

_cs.LOCAL_CONFIG_PATH = _Path(_CFG) / "local_config.yaml"
_cs.LEGACY_REPO_LOCAL_CONFIG_PATH = _Path(_CFG) / "legacy_local_config.yaml"
_cs.LOCAL_CONFIG_PATH.write_text(
    yaml.safe_dump({"security": {"allowed_hosts": ["testserver"]}, "update": {"auto_check": False},
                    "mcp_server": {"token_file": str(_Path(_CFG) / "mcp_token")}}),
    encoding="utf-8",
)
_cs.settings.reload()

import asyncio  # noqa: E402
import shutil  # noqa: E402
import socket  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
import unittest  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from config.settings import settings  # noqa: E402
from core import contact_wall as cw  # noqa: E402

ORIGIN = {"Origin": "http://testserver"}


class _DB:
    def __init__(self, contacts=()):
        self._c = list(contacts)

    def list_contacts(self):
        return self._c


def _ctx(backend="ollama", groups=("contacts", "memory"), ws="", contacts=True):
    return SimpleNamespace(active_backend=backend, allowed_groups=list(groups), workspace_dir=ws,
                           db=_DB([{"id": "c1"}] if contacts else []))


class ToolRuleTests(unittest.TestCase):
    def test_contact_tools_only_for_local_models_with_access(self):
        for name in ("list_contacts", "send_message_to_contact", "get_contact_profile", "set_contact_reply_mode"):
            self.assertEqual(cw.check_tool_call(name, "contacts", {}, _ctx("ollama")), "")
            for remote in ("anthropic", "openai", "gemini", "claude_cli", "mcp", ""):
                self.assertIn("computer", cw.check_tool_call(name, "contacts", {}, _ctx(remote)), remote)
            self.assertIn("no access", cw.check_tool_call(name, "contacts", {}, _ctx("ollama", groups=("files",))))
        self.assertTrue(cw.check_tool_call("search_memory", "memory", {"contact_name": "Kaya"}, _ctx("openai")))
        self.assertEqual(cw.check_tool_call("search_memory", "memory", {"query": "x"}, _ctx("openai")), "")

    def test_contact_turns_hand_nothing_to_other_models(self):
        for name in ("ask_advisor", "spawn_subagent", "spawn_subagents_parallel", "send_agent_message"):
            self.assertTrue(cw.check_tool_call(name, "files", {}, _ctx("ollama")))
            self.assertEqual(cw.check_tool_call(name, "files", {}, _ctx("anthropic", groups=("files",))), "")

    def test_screen_tools_need_the_owners_ok_for_online_models(self):
        for name, group in (("take_screenshot", "desktop"), ("gui_computer_use", "gui_vision"),
                            ("launch_local_app", "mcp"), ("blender_exec_python", "blender")):
            self.assertIn("Safety", cw.check_tool_call(name, group, {}, _ctx("anthropic", groups=(group,))))
            self.assertEqual(cw.check_tool_call(name, group, {}, _ctx("ollama", groups=(group,))), "")
            self.assertEqual(cw.check_tool_call(name, group, {}, _ctx("anthropic", groups=(group,), contacts=False)), "")
        settings.set_local("security.remote_screen_with_contacts", True)
        try:
            self.assertEqual(cw.check_tool_call("take_screenshot", "desktop", {}, _ctx("anthropic", groups=("desktop",))), "")
        finally:
            settings.set_local("security.remote_screen_with_contacts", False)

    def test_private_files_and_program_files(self):
        db_file = settings.data_path("db", "memory.sqlite3")
        db_file.parent.mkdir(parents=True, exist_ok=True)
        db_file.write_text("x")
        sig = Path.home() / ".local" / "share" / "signal-cli" / "data" / "accounts.json"
        for name, args in (("read_file", {"path": str(db_file)}), ("read_file", {"path": str(cw.ENV_FILE)}),
                           ("list_dir", {"path": str(sig.parent)}), ("grep_code", {"pattern": "x", "root": "~/.my_assistant"}),
                           ("read_file", {"path": str(settings.data_path("contact_media", "c1", "a.png"))})):
            self.assertTrue(cw.check_tool_call(name, "files", args, _ctx("ollama", groups=("files",))), args)
        code = Path(cw.app_code_dir()) / "core" / "contact_wall.py"
        self.assertEqual(cw.check_tool_call("read_file", "files", {"path": str(code)}, _ctx("anthropic", groups=("files",))), "")
        self.assertIn("program files", cw.check_tool_call("write_file", "files", {"path": str(code), "content": ""},
                                                         _ctx("anthropic", groups=("files",))))
        with tempfile.TemporaryDirectory(dir=_TMP_ROOT) as ws:
            (Path(ws) / "ok.txt").write_text("hi")
            c = _ctx("anthropic", groups=("files",), ws=ws)
            self.assertEqual(cw.check_tool_call("read_file", "files", {"path": "ok.txt"}, c), "")
            self.assertTrue(cw.check_tool_call("run_shell", "shell", {"command": "ls", "cwd": str(db_file.parent)}, c))
            if _os.name == "nt":
                # Windows paths are case-insensitive: uppercase/lowercase variants must stay blocked
                self.assertTrue(cw.check_tool_call("read_file", "files", {"path": str(db_file).upper()}, c))
                self.assertTrue(cw.check_tool_call("read_file", "files", {"path": str(db_file).lower()}, c))
            os_link = Path(ws) / "sneaky"
            try:
                os_link.symlink_to(db_file.parent, target_is_directory=True)
            except OSError:
                if _os.name != "nt":
                    raise
            else:
                self.assertTrue(cw.check_tool_call("read_file", "files", {"path": "sneaky/memory.sqlite3"}, c))

    def test_urls(self):
        port = int(settings.get("app.port", 8090))
        for u in (f"http://127.0.0.1:{port}/api/contacts", f"localhost:{port}", "http://[::1]:7583/", f"http://0.0.0.0:{port}"):
            self.assertTrue(cw.url_reason(u), u)
            self.assertTrue(cw.check_tool_call("fetch_url", "web", {"url": u}, _ctx("ollama", groups=("web",))), u)
        for u in ("https://example.com/", "http://127.0.0.1:3000/", "http://localhost:5173/app"):
            self.assertEqual(cw.url_reason(u), "", u)

    def test_online_commands_stay_in_the_sandbox(self):
        c = _ctx("anthropic", groups=("shell",))
        self.assertIn("sandbox", cw.check_tool_call("run_shell", "shell", {"command": "ls", "sandbox": False}, c))
        self.assertEqual(cw.check_tool_call("run_shell", "shell", {"command": "ls", "sandbox": False}, _ctx("ollama", groups=("shell",))), "")

    def test_clean_env(self):
        env = {"PATH": "/bin", "MY_ASSISTANT_MEMORY_KEY": "k", "MY_ASSISTANT_SESSION_SECRET": "s", "ANTHROPIC_API_KEY": "a",
               "GITHUB_TOKEN": "g", "DISPLAY": ":0", "DBUS_SESSION_BUS_ADDRESS": "unix:x", "HOME": "/h"}
        self.assertEqual(cw.clean_env(env), {"PATH": "/bin", "DISPLAY": ":0", "DBUS_SESSION_BUS_ADDRESS": "unix:x", "HOME": "/h"})
        self.assertEqual(cw.clean_env(env, remote=True), {"PATH": "/bin", "HOME": "/h"})

    def test_registry_refuses_before_running(self):
        from capabilities import contact_tools  # noqa: F401  (registers the tools)
        from capabilities.registry import registry

        res = asyncio.run(registry.execute("list_contacts", {}, SimpleNamespace(
            active_backend="anthropic", allowed_groups=["contacts"], workspace_dir="", db=_DB(), scope="x", persona_id="ass")))
        self.assertEqual(res.kind, "error")
        self.assertIn("Contacts wall", res.text)


class ModelRuleTests(unittest.TestCase):
    def test_contact_persona_always_local(self):
        from core.orchestrator import Orchestrator

        local = SimpleNamespace(id="age", backend="ollama", model="gemma4:26b", tool_groups=["files"], can_access_contacts=False)
        ass = SimpleNamespace(id="ass", backend="anthropic", model="claude-x", tool_groups=["contacts"], can_access_contacts=True)
        sessions = {"s1": {"model": "gpt-x", "backend": "openai"}}
        fake = SimpleNamespace(db=SimpleNamespace(get_session=lambda sid: sessions.get(sid)),
                               personas=SimpleNamespace(list_personas=lambda: [local, ass]))
        fake._resolve_session_model_raw = lambda p, s: Orchestrator._resolve_session_model_raw(fake, p, s)
        self.assertEqual(Orchestrator._resolve_session_model(fake, ass, None)[0], "ollama")
        self.assertEqual(Orchestrator._resolve_session_model(fake, ass, "s1")[0], "ollama")
        self.assertTrue(Orchestrator._resolve_session_model(fake, ass, "s1")[1])
        agent = SimpleNamespace(id="age", backend="anthropic", model="claude-x", tool_groups=["files"], can_access_contacts=False)
        self.assertEqual(Orchestrator._resolve_session_model(fake, agent, None), ("anthropic", "claude-x"))


@unittest.skipUnless(shutil.which("bwrap"), "needs bubblewrap")
class SandboxTests(unittest.TestCase):
    def setUp(self):
        from capabilities import sandbox as sbx

        sbx.reset_probe()
        if not sbx.status_cached()[0]:
            self.skipTest("sandbox unavailable here")
        self.sbx = sbx
        self.ws = tempfile.mkdtemp(dir=_TMP_ROOT)
        db = settings.data_path("db", "memory.sqlite3")
        db.parent.mkdir(parents=True, exist_ok=True)
        db.write_text("SECRET-ROWS")

    def _run(self, cmd, remote=True, env=None):
        argv = self.sbx.build_argv(cmd, workspace_dir=self.ws, work_dir=self.ws, remote=remote)
        return subprocess.run(argv, capture_output=True, text=True, timeout=30, env=env or cw.clean_env(dict(_os.environ), remote=remote))

    def test_private_data_hidden_and_no_secrets(self):
        db_dir = str(settings.data_path("db"))
        r = self._run(f'ls -A "{db_dir}" | wc -l; cat "{db_dir}/memory.sqlite3" 2>&1 | head -c 40; echo; '
                      f'cat "{cw.ENV_FILE}" | wc -c; env | grep -c MEMORY_KEY; ls /proc | grep -cE "^[0-9]+$"',
                      env={**cw.clean_env(dict(_os.environ)), "PATH": _os.environ.get("PATH", "/usr/bin:/bin")})
        lines = r.stdout.split("\n")
        self.assertEqual(lines[0].strip(), "0", r.stdout + r.stderr)
        self.assertNotIn("SECRET-ROWS", r.stdout)
        self.assertEqual(lines[2].strip(), "0")
        self.assertEqual(lines[3].strip(), "0")
        self.assertLess(int(lines[4].strip()), 10)  # its own process namespace: Blob Assistant's process is not visible

    def test_online_model_commands_lose_the_desktop_session(self):
        run_user = f"/run/user/{_os.getuid()}"
        if not _os.path.isdir(run_user) or not _os.listdir(run_user):
            self.skipTest("no desktop session folder here")
        self.assertEqual(self._run(f'ls -A "{run_user}" | wc -l').stdout.strip(), "0")
        self.assertNotEqual(self._run(f'ls -A "{run_user}" | wc -l', remote=False).stdout.strip(), "0")

    def test_server_knows_agent_callers(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(4)
        port = srv.getsockname()[1]
        try:
            argv = self.sbx.build_argv(f"exec 3<>/dev/tcp/127.0.0.1/{port}; sleep 3", workspace_dir=self.ws, work_dir=self.ws)
            proc = subprocess.Popen(argv)
            self.sbx.track(proc.pid)
            srv.settimeout(10)
            conn, addr = srv.accept()
            self.assertEqual(self.sbx.agent_peer(addr[1], port), "a command run by an agent")
            plain = subprocess.Popen(["bash", "-c", f"exec 3<>/dev/tcp/127.0.0.1/{port}; sleep 3"])
            conn2, addr2 = srv.accept()
            self.assertEqual(self.sbx.agent_peer(addr2[1], port), "")
            me = socket.create_connection(("127.0.0.1", port))
            conn3, addr3 = srv.accept()
            self.assertEqual(self.sbx.agent_peer(addr3[1], port), "Blob Assistant's own tools")
            for x in (conn, conn2, conn3, me):
                x.close()
            proc.kill()
            plain.kill()
        finally:
            srv.close()


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from core.daemon import AssistantRuntime, create_app

        cls.tmp = tempfile.TemporaryDirectory(dir=_TMP_ROOT)
        cls.rt = AssistantRuntime(db_path=Path(cls.tmp.name) / "wall.sqlite3", start_channels=False)
        cls.client_cm = TestClient(create_app(cls.rt))
        cls.client = cls.client_cm.__enter__()
        c = cls.client
        if c.get("/api/auth/status").json().get("needs_setup"):
            c.post("/api/auth/setup", json={"password": "Correct-Horse-9"}, headers=ORIGIN)
        assert c.post("/api/auth/login", json={"password": "Correct-Horse-9"}, headers=ORIGIN).status_code == 200

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client_cm.__exit__(None, None, None)
        cls.tmp.cleanup()

    def test_contact_persona_cannot_be_set_online(self):
        c = self.client
        r = c.put("/api/personas/ass", json={"backend": "anthropic", "model": "claude-x"}, headers=ORIGIN)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertIn("contacts", r.json()["detail"])
        self.assertTrue(cw.is_local_backend(self.rt.personas.get("ass").backend))
        s = c.post("/api/personas/ass/sessions", json={"backend": "openai", "model": "gpt-x"}, headers=ORIGIN)
        self.assertEqual(s.status_code, 400)
        s = c.post("/api/personas/ass/sessions", json={}, headers=ORIGIN).json()
        self.assertEqual(c.patch(f"/api/personas/ass/sessions/{s['id']}", json={"backend": "gemini", "model": "g"}, headers=ORIGIN).status_code, 400)
        # giving the (online-capable) Agent the contacts group while it is online is refused too
        self.rt.personas.update("age", {"backend": "anthropic", "model": "claude-x"})
        groups = list(self.rt.personas.get("age").tool_groups or []) + ["contacts"]
        self.assertEqual(c.put("/api/personas/age", json={"tool_groups": groups}, headers=ORIGIN).status_code, 400)
        self.assertNotIn("contacts", self.rt.personas.get("age").tool_groups or [])
        # the contacts switch itself cannot be flipped through the API at all
        c.put("/api/personas/age", json={"can_access_contacts": True}, headers=ORIGIN)
        self.assertFalse(self.rt.personas.get("age").can_access_contacts)

    def test_saves_do_not_wait_for_the_disk(self):
        # WAL + synchronous=NORMAL: a commit does not fsync, so a busy disk cannot freeze the app
        self.assertEqual(self.rt.db._conn.execute("PRAGMA synchronous").fetchone()[0], 1)

    def test_a_slow_profile_photo_never_holds_the_page(self):
        contact = self.rt.db.upsert_contact(channel="signal", external_id="+10000000001", name="Slow Photo")

        class SlowSignal:
            calls = 0

            def status(self):
                return {"connected": True}

            async def avatar(self, _ext):
                SlowSignal.calls += 1
                await asyncio.sleep(8)
                return b""

        fake = SlowSignal()
        orig = self.rt.channels.get_adapter
        self.rt.channels.get_adapter = lambda name: fake if name == "signal" else orig(name)
        try:
            t0 = time.monotonic()
            r = self.client.get(f"/api/contacts/{contact['id']}/avatar")
            self.assertEqual(r.status_code, 404)
            self.assertLess(time.monotonic() - t0, 5)
            self.assertEqual(r.headers.get("cache-control"), "no-store")
            # asking again while the first look-up runs does not start a second one
            self.client.get(f"/api/contacts/{contact['id']}/avatar")
            self.assertEqual(SlowSignal.calls, 1)
        finally:
            self.rt.channels.get_adapter = orig

    def test_safety_shows_the_wall(self):
        st = self.client.get("/api/safety").json()
        self.assertFalse(st["contacts_wall"]["remote_screen"])

    @unittest.skipUnless(_os.name == "posix", "Unix domain sockets are POSIX-only (Windows uses TCP)")
    def test_signal_uses_a_private_socket(self):
        ad = self.rt.channels.get_adapter("signal")
        self.assertTrue(ad.socket_path.endswith("signal.sock"))
        self.assertTrue(cw.private_reason(ad.socket_path))


if __name__ == "__main__":
    unittest.main()
