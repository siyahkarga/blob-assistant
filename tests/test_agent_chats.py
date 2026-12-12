"""Other agents' chats (Claude Code for now): imported only when asked, in their own section, never touching Blob's
projects or the agent's files."""

from __future__ import annotations

import os as _os
import tempfile as _tempfile
from pathlib import Path as _Path

_TMP_ROOT = _os.environ.get("MY_ASSISTANT_TEST_TMP") or None
_ROOT = _tempfile.mkdtemp(prefix="ma_ag_", dir=_TMP_ROOT)
_os.environ["MY_ASSISTANT_DATA_DIR"] = str(_Path(_ROOT) / "data")  # never the real data folder
_os.environ.setdefault("MY_ASSISTANT_USER_PERSONAS_DIR", str(_Path(_ROOT) / "personas"))
_os.environ["CLAUDE_CONFIG_DIR"] = str(_Path(_ROOT) / "claude")  # never the real ~/.claude

import yaml  # noqa: E402

import config.settings as _cs  # noqa: E402

_CFG = _Path(_ROOT) / "cfg"
_CFG.mkdir(parents=True, exist_ok=True)
_cs.LOCAL_CONFIG_PATH = _CFG / "local_config.yaml"
_cs.LEGACY_REPO_LOCAL_CONFIG_PATH = _CFG / "legacy_local_config.yaml"
_cs.LOCAL_CONFIG_PATH.write_text(
    yaml.safe_dump({"security": {"allowed_hosts": ["testserver"]}, "update": {"auto_check": False},
                    "mcp_server": {"token_file": str(_CFG / "mcp_token")}}),
    encoding="utf-8",
)
_cs.settings.reload()

import atexit  # noqa: E402
import json  # noqa: E402
import shutil  # noqa: E402
import unittest  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest import mock  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from core import agent_chats as ag  # noqa: E402
from core import claude_code as cc  # noqa: E402

atexit.register(lambda: shutil.rmtree(_ROOT, ignore_errors=True))
ORIGIN = {"Origin": "http://testserver"}
SID_A = "11111111-1111-4111-8111-111111111111"
SID_B = "22222222-2222-4222-8222-222222222222"
SID_C = "33333333-3333-4333-8333-333333333333"
SID_D = "44444444-4444-4444-8444-444444444444"
SID_E = "55555555-5555-4555-8555-555555555555"
SID_F = "66666666-6666-4666-8666-666666666666"


def _write(folder: str, sid: str, lines: list[dict]) -> Path:
    d = Path(_os.environ["CLAUDE_CONFIG_DIR"]) / "projects" / folder
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{sid}.jsonl"
    f.write_text("".join(json.dumps(x, separators=(",", ":")) + "\n" for x in lines), encoding="utf-8")
    return f


class ClaudeCodeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.proj_a = Path(_ROOT) / "work" / "game"
        cls.proj_a.mkdir(parents=True)
        cls.worktree = cls.proj_a / ".claude" / "worktrees" / "fix-x"
        cls.worktree.mkdir(parents=True)
        a = str(cls.proj_a)
        cls.file_a = _write("-work-game", SID_A, [
            {"type": "user", "cwd": a, "timestamp": "2026-12-01T10:00:00Z", "sessionId": SID_A,
             "message": {"role": "user", "content": "<system-reminder>ignore me</system-reminder>Fix the car physics"}},
            {"type": "assistant", "cwd": a, "message": {"id": "m1", "content": [{"type": "text", "text": "Looking."}]}},
            {"type": "assistant", "cwd": a, "message": {"id": "m1", "content": [{"type": "tool_use", "name": "Read", "input": {}}]}},
            {"type": "user", "cwd": a, "message": {"content": [{"type": "tool_result", "tool_use_id": "t", "content": "x"}]}},
            {"type": "assistant", "cwd": a, "isSidechain": True, "message": {"id": "s1", "content": [{"type": "text", "text": "sub agent"}]}},
            {"type": "assistant", "cwd": a, "message": {"id": "m2", "content": [{"type": "text", "text": "Done: **fixed**."}]}},
            {"type": "ai-title", "aiTitle": "Car physics", "sessionId": SID_A},
            {"type": "custom-title", "customTitle": "Physics fix", "sessionId": SID_A},
        ])
        _write("-work-game--claude-worktrees-fix-x", SID_B, [
            {"type": "user", "cwd": str(cls.worktree), "message": {"content": "Second chat in a worktree"}},
            {"type": "ai-title", "aiTitle": "Worktree chat", "sessionId": SID_B},
        ])
        _write("-gone-folder", SID_C, [
            {"type": "user", "cwd": str(Path(_ROOT) / "deleted"), "message": {"content": "Old one"}},
        ])
        _write("-work-game", SID_D, [
            {"type": "user", "cwd": "/nowhere/old", "message": {"content": "Moved later"}},
            {"type": "relocated", "relocatedCwd": a, "sessionId": SID_D},
        ])
        (Path(_os.environ["CLAUDE_CONFIG_DIR"]) / "projects" / "-work-game" / "notes.jsonl").write_text("{}\n")

        from core.daemon import AssistantRuntime, create_app

        cls.rt = AssistantRuntime(db_path=Path(_ROOT) / "cc.sqlite3", start_channels=False)
        cls.client_cm = TestClient(create_app(cls.rt))
        cls.client = cls.client_cm.__enter__()
        c = cls.client
        if c.get("/api/auth/status").json().get("needs_setup"):
            c.post("/api/auth/setup", json={"password": "Correct-Horse-9"}, headers=ORIGIN)
        assert c.post("/api/auth/login", json={"password": "Correct-Horse-9"}, headers=ORIGIN).status_code == 200

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client_cm.__exit__(None, None, None)

    def test_titles_folders_and_order(self):
        items = {x["id"]: x for x in cc.list_sessions()}
        self.assertLessEqual({SID_A, SID_B, SID_C, SID_D}, set(items))
        self.assertNotIn("notes", set(items))  # notes.jsonl is not a chat
        self.assertEqual(items[SID_A]["title"], "Physics fix")  # the name you gave beats the automatic one
        self.assertEqual(items[SID_B]["title"], "Worktree chat")
        self.assertEqual(items[SID_C]["title"], "Old one")  # no title: the first thing you wrote
        self.assertEqual(items[SID_A]["first_prompt"], "Fix the car physics")  # reminders are not your words
        self.assertEqual(items[SID_D]["cwd"], str(self.proj_a))  # a moved chat counts where it is now

    def test_transcript_is_the_conversation_only(self):
        tr = cc.transcript(SID_A)
        self.assertEqual([m["role"] for m in tr["messages"]], ["user", "assistant", "assistant"])
        self.assertEqual(tr["messages"][1]["text"], "Looking.")
        self.assertEqual(tr["messages"][1]["tools"], ["Read"])  # one reply over two lines stays one message
        self.assertNotIn("sub agent", json.dumps(tr))
        self.assertIsNone(cc.transcript("../../etc/passwd"))

    def test_import_only_when_asked_in_its_own_section(self):
        before = self.file_a.read_bytes()
        projects_before = len(self.rt.db.list_projects())
        c = self.client
        data = c.get("/api/agent-chats").json()["agents"]
        cc_row = next(a for a in data if a["id"] == "claude_code")
        self.assertTrue(cc_row["available"])
        self.assertFalse(cc_row["imported"])  # nothing is shown until you import
        self.assertEqual(cc_row["items"], [])

        r = c.post("/api/agent-chats/import", headers=ORIGIN).json()  # one press: every agent found
        self.assertEqual(r["imported"], {"claude_code": 4})
        self.assertEqual(len(self.rt.db.list_projects()), projects_before)  # Blob's own projects are untouched
        self.assertFalse((self.proj_a / "PROJECT.md").exists())
        self.assertEqual(self.file_a.read_bytes(), before)  # Claude Code's file is unchanged
        items = {x["id"]: x for x in c.get("/api/agent-chats").json()["agents"][0]["items"]}
        self.assertEqual(items[SID_B]["base"], str(self.proj_a))  # a worktree chat belongs to its project folder
        self.assertEqual(items[SID_D]["base"], str(self.proj_a))
        self.assertFalse(items[SID_C]["folder_exists"])

        # a new chat appears only after importing again
        _write("-work-game", SID_E, [{"type": "user", "cwd": str(self.proj_a), "message": {"content": "Later chat"}}])
        self.assertNotIn(SID_E, {x["id"] for x in c.get("/api/agent-chats").json()["agents"][0]["items"]})
        c.post("/api/agent-chats/import", json={"agents": ["claude_code"]}, headers=ORIGIN)
        self.assertIn(SID_E, {x["id"] for x in c.get("/api/agent-chats").json()["agents"][0]["items"]})

        # close all: the list goes, nothing else
        self.assertTrue(c.delete("/api/agent-chats", headers=ORIGIN).json()["ok"])
        self.assertFalse(c.get("/api/agent-chats").json()["agents"][0]["imported"])
        self.assertEqual(self.file_a.read_bytes(), before)
        self.assertEqual(c.post("/api/agent-chats/import", json={"agents": ["nope"]}, headers=ORIGIN).status_code, 404)

    def test_read_and_continue_only_imported_chats(self):
        c = self.client
        c.delete("/api/agent-chats", headers=ORIGIN)
        self.assertEqual(c.get(f"/api/agent-chats/claude_code/{SID_A}").status_code, 404)  # not imported yet
        c.post("/api/agent-chats/import", headers=ORIGIN)
        tr = c.get(f"/api/agent-chats/claude_code/{SID_A}").json()
        self.assertEqual(tr["title"], "Physics fix")
        self.assertIn(f"claude --resume {SID_A}", tr["command"])
        self.assertEqual(c.get("/api/agent-chats/claude_code/../../etc").status_code, 404)
        with mock.patch.object(ag, "open_in_terminal", return_value="") as opened:
            r = c.post(f"/api/agent-chats/claude_code/{SID_A}/resume", headers=ORIGIN).json()
        self.assertTrue(r["ok"])
        self.assertEqual(opened.call_args[0][1]["id"], SID_A)
        c.delete("/api/agent-chats/claude_code", headers=ORIGIN)
        self.assertEqual(c.post(f"/api/agent-chats/claude_code/{SID_A}/resume", headers=ORIGIN).status_code, 404)

    def test_system_written_lines_are_not_your_messages(self):
        a = str(self.proj_a)
        _write("-work-game", SID_F, [
            {"type": "user", "cwd": a, "message": {"content": "Make the clouds softer"}},
            {"type": "assistant", "cwd": a, "message": {"id": "r1", "content": [{"type": "text", "text": "On it."}]}},
            {"type": "user", "cwd": a, "isCompactSummary": True, "isVisibleInTranscriptOnly": True,
             "message": {"content": "This session is being continued from a previous conversation. Summary: clouds."}},
            {"type": "user", "cwd": a, "message": {"content": "<task-notification><task-id>b1</task-id></task-notification>"}},
            {"type": "user", "cwd": a, "message": {"content": "<cross-session-message from=\"x\">hi</cross-session-message>"}},
            {"type": "user", "cwd": a, "message": {"content": "<side-sessions-event>done</side-sessions-event>"}},
            {"type": "user", "cwd": a, "message": {"content": "[Request interrupted by user]"}},
            {"type": "user", "cwd": a, "message": {"content": "<command-message>review</command-message>\n"
                                                               "<command-name>/review</command-name>\n<command-args>fast</command-args>"}},
            {"type": "user", "cwd": a, "message": {"content": "<bash-input>ls -la</bash-input>"}},
            {"type": "user", "cwd": a, "message": {"content": "<bash-stdout>file</bash-stdout><bash-stderr></bash-stderr>"}},
            {"type": "user", "cwd": a, "message": {"content": [{"type": "text", "text":
                "<artifact-view-context artifact=\"1\">seen</artifact-view-context><pasted_content id=\"7\">log line</pasted_content id=\"7\">\nlook at this"}]}},
        ])
        tr = cc.transcript(SID_F)
        self.assertEqual([(m["role"], m["text"]) for m in tr["messages"] if m["role"] != "assistant"], [
            ("user", "Make the clouds softer"),
            ("summary", "This session is being continued from a previous conversation. Summary: clouds."),
            ("user", "/review fast"),
            ("user", "! ls -la"),
            ("user", "log line\nlook at this"),
        ])
        self.assertEqual(next(x for x in cc.list_sessions() if x["id"] == SID_F)["first_prompt"], "Make the clouds softer")

    def test_terminal_command_on_linux(self):
        item = {"id": SID_A, "cwd": str(self.proj_a)}
        which = {"gnome-terminal": "/usr/bin/gnome-terminal"}
        self.assertIn("no longer exists", ag.open_in_terminal("claude_code", {"id": SID_C, "cwd": str(Path(_ROOT) / "gone")}))
        with mock.patch.object(ag, "find_exe", return_value="/opt/node/bin/claude"), \
                mock.patch("platform.system", return_value="Linux"), \
                mock.patch("shutil.which", side_effect=lambda n: which.get(n)), \
                mock.patch("subprocess.Popen") as popen:
            self.assertEqual(ag.open_in_terminal("claude_code", item), "")
        argv = popen.call_args[0][0]
        self.assertEqual(argv[:4], ["/usr/bin/gnome-terminal", "--working-directory", str(self.proj_a), "--"])
        self.assertEqual(argv[-3:], ["/opt/node/bin/claude", "--resume", SID_A])
        self.assertTrue(argv[5].startswith("PATH=/opt/node/bin"))  # node next to an npm-installed claude is found
        with mock.patch.object(ag, "find_exe", return_value=""):
            self.assertIn("not found", ag.open_in_terminal("claude_code", item))


if __name__ == "__main__":
    unittest.main()
