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
_os.environ["CODEX_HOME"] = str(_Path(_ROOT) / "codex")  # never the real ~/.codex
_os.environ["XDG_DATA_HOME"] = str(_Path(_ROOT) / "xdg")  # OpenCode's database lives under it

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

import sqlite3  # noqa: E402

from core import agent_chats as ag  # noqa: E402
from core import agent_readers as rd  # noqa: E402
from core import claude_code as cc  # noqa: E402

atexit.register(lambda: shutil.rmtree(_ROOT, ignore_errors=True))
ORIGIN = {"Origin": "http://testserver"}
SID_A = "11111111-1111-4111-8111-111111111111"
SID_B = "22222222-2222-4222-8222-222222222222"
SID_C = "33333333-3333-4333-8333-333333333333"
SID_D = "44444444-4444-4444-8444-444444444444"
SID_E = "55555555-5555-4555-8555-555555555555"
SID_F = "66666666-6666-4666-8666-666666666666"
SID_G = "77777777-7777-4777-8777-777777777777"
SID_H = "88888888-8888-4888-8888-888888888888"
SID_I = "99999999-9999-4999-8999-999999999999"
U1 = "aaaaaaaa-0000-4000-8000-000000000001"
U2 = "aaaaaaaa-0000-4000-8000-000000000002"
# the smallest PNG there is (1×1), as Claude Code stores a pasted picture
PNG_B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="


def _write(folder: str, sid: str, lines: list[dict]) -> Path:
    d = Path(_os.environ["CLAUDE_CONFIG_DIR"]) / "projects" / folder
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{sid}.jsonl"
    f.write_text("".join(json.dumps(x, separators=(",", ":")) + "\n" for x in lines), encoding="utf-8")
    return f


def _db(path: Path, script: str, rows: dict[str, list[tuple]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.executescript(script)
    for table, items in rows.items():
        for r in items:
            con.execute(f"INSERT INTO {table} VALUES ({','.join('?' * len(r))})", r)
    con.commit()
    con.close()


def _make_other_agents(work: Path, addon: Path) -> None:
    j = json.dumps
    # Codex: thread list + message items
    codex = Path(_os.environ["CODEX_HOME"])
    _db(codex / "state_5.sqlite",
        "CREATE TABLE threads (id TEXT, rollout_path TEXT, source TEXT, cwd TEXT, title TEXT, name TEXT, "
        "archived INTEGER, updated_at INTEGER, updated_at_ms INTEGER, first_user_message TEXT);",
        {"threads": [
            ("cx-1", "", "vscode", str(work), "fix the jump please", "Fix the jump", 0, 1800000000, 1800000000000, ""),
            ("cx-2", "", '{"subagent":{"other":"guardian"}}', str(work), "Guardian review", None, 0, 1800000001, 0, ""),
            ("cx-3", "", "cli", str(work), "old", None, 1, 1700000000, 0, ""),
        ]})
    _db(codex / "thread_history_1.sqlite",
        "CREATE TABLE thread_items (thread_id TEXT, turn_id TEXT, item_id TEXT, rollout_ordinal INTEGER, "
        "created_at_ms INTEGER, item_json TEXT, item_type TEXT);",
        {"thread_items": [
            ("cx-1", "t1", "a", 1, 1, j({"type": "userMessage", "content": [{"type": "text", "text":
                "# Files mentioned by the user:\n\n## shot.png: /tmp/shot.png\n\n## My request for Codex:\nFix the jump"}]}), "userMessage"),
            ("cx-1", "t1", "b", 2, 2, j({"type": "reasoning"}), "reasoning"),
            ("cx-1", "t1", "c", 3, 3, j({"type": "commandExecution", "command": "ls"}), "commandExecution"),
            ("cx-1", "t1", "d", 4, 4, j({"type": "agentMessage", "text": "Fixed."}), "agentMessage"),
        ]})
    # OpenCode: a newer chat (replies in session_part), an older one, a sub-chat and an empty one
    oc = Path(_os.environ["XDG_DATA_HOME"]) / "opencode" / "opencode.db"
    _db(oc,
        "CREATE TABLE session_v2 (id TEXT, parent_id TEXT, directory TEXT, title TEXT, time_updated INTEGER, time_archived INTEGER);"
        "CREATE TABLE session_message (id TEXT, session_id TEXT, type TEXT, seq INTEGER, data TEXT);"
        "CREATE TABLE session_part (message_id TEXT, session_id TEXT, ordinal INTEGER, type TEXT, data TEXT);"
        "CREATE TABLE session (id TEXT, parent_id TEXT, directory TEXT, title TEXT, time_updated INTEGER, time_archived INTEGER);"
        "CREATE TABLE message (id TEXT, session_id TEXT, time_created INTEGER, data TEXT);"
        "CREATE TABLE part (id TEXT, message_id TEXT, session_id TEXT, data TEXT);",
        {"session_v2": [("oc-new", None, str(work), None, 1800000005000, None),
                        ("oc-child", "oc-new", str(work), "sub", 1800000006000, None),
                        ("oc-empty", None, str(work), None, 1800000007000, None)],
         "session_message": [("m1", "oc-new", "user", 1, j({"text": "find my project"})),
                             ("m2", "oc-new", "assistant", 2, j({"content": []}))],
         "session_part": [("m2", "oc-new", 0, "text", j({"type": "text", "text": "Searching."})),
                          ("m2", "oc-new", 1, "tool", j({"type": "tool", "name": "shell"}))],
         "session": [("oc-old", None, str(addon), "New session - 2026-01-01", 1790000000000, None)],
         "message": [("u1", "oc-old", 1, j({"role": "user"})), ("a1", "oc-old", 2, j({"role": "assistant"}))],
         "part": [("p1", "u1", "oc-old", j({"type": "text", "text": "sort words"})),
                  ("p2", "u1", "oc-old", j({"type": "text", "text": "injected", "synthetic": True})),
                  ("p3", "a1", "oc-old", j({"type": "tool", "tool": "write"})),
                  ("p4", "a1", "oc-old", j({"type": "text", "text": "Done."}))]})
    # Antigravity: summaries + the search index that holds the text (byte offsets per step)
    user_body, agent_body = "kırılsıntamam", "Building it.Done ✓"
    uri = "file://" + str(addon).replace(" ", "%20")
    _db(Path(_ROOT) / "gemini" / "antigravity" / "conversation_summaries.db",
        "CREATE TABLE conversation_summaries (conversation_id TEXT, title TEXT, preview TEXT, last_modified_time TEXT, "
        "workspace_uris TEXT, parent_conversation_id TEXT);"
        "CREATE TABLE conversations_fts (conversation_id TEXT, chunk_index TEXT, user_step_byte_offsets TEXT, "
        "agent_step_byte_offsets TEXT, user_body TEXT, agent_body TEXT);",
        {"conversation_summaries": [
            ("ag-1", "", "Fracture addon", "2027-01-15 10:00:00.123456789+00:00", j([uri]), ""),
            ("ag-sub", "", "research", "2027-01-15 10:00:00+00:00", j([uri]), "ag-1")],
         "conversations_fts": [
            ("ag-1", "-1", "", "", "", ""),
            ("ag-1", "0", j([[0, 0], [5, len("kırılsın".encode())]]), j([[2, 0], [7, len("Building it.".encode())]]),
             user_body, agent_body)]})


class ClaudeCodeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.addon = Path(_ROOT) / "work" / "blender addon"
        cls.addon.mkdir(parents=True)
        cls.gemini = mock.patch.object(rd, "gemini_dir", return_value=Path(_ROOT) / "gemini")
        cls.gemini.start()
        cls.proj_a = Path(_ROOT) / "work" / "game"
        cls.proj_a.mkdir(parents=True)
        cls.worktree = cls.proj_a / ".claude" / "worktrees" / "fix-x"
        cls.worktree.mkdir(parents=True)
        a = str(cls.proj_a)
        cls.file_a = _write("-work-game", SID_A, [
            {"type": "user", "cwd": a, "timestamp": "2026-12-01T10:00:00Z", "sessionId": SID_A,
             "message": {"role": "user", "content": "<system-reminder>ignore me</system-reminder>Fix the car physics"}},
            {"type": "assistant", "cwd": a, "message": {"id": "m1", "content": [{"type": "text", "text": "Looking."}]}},
            {"type": "assistant", "cwd": a, "message": {"id": "m1", "content": [
                {"type": "tool_use", "id": "t", "name": "Read", "input": {"file_path": "/work/game/car.py"}}]}},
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
        _make_other_agents(cls.proj_a, cls.addon)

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
        cls.gemini.stop()

    def test_codex_opencode_antigravity(self):
        cx = {x["id"]: x for x in ag.list_chats("codex")}
        self.assertEqual(set(cx), {"cx-1"})  # helper reviews and archived chats are left out
        self.assertEqual(cx["cx-1"]["title"], "Fix the jump")
        tr = ag.transcript("codex", "cx-1")
        self.assertEqual([(m["role"], m["text"]) for m in tr["messages"]],
                         [("user", "📎 shot.png\n\nFix the jump"), ("assistant", "Fixed.")])
        self.assertEqual([(t["name"], t["kind"], t["detail"]) for t in tr["messages"][1]["tools"]], [("Bash", "command", "ls")])

        oc = {x["id"]: x for x in ag.list_chats("opencode")}
        self.assertEqual(set(oc), {"oc-new", "oc-old"})  # sub-chats and empty chats are left out
        self.assertEqual(oc["oc-new"]["title"], "find my project")  # untitled: the first thing you wrote
        self.assertEqual(oc["oc-old"]["title"], "sort words")
        new = ag.transcript("opencode", "oc-new")["messages"]
        self.assertEqual([(m["role"], m["text"], [t["name"] for t in m.get("tools", [])]) for m in new],
                         [("user", "find my project", []), ("assistant", "Searching.", ["shell"])])
        old = ag.transcript("opencode", "oc-old")["messages"]
        self.assertEqual([(m["role"], m["text"]) for m in old], [("user", "sort words"), ("assistant", "Done.")])

        agv = ag.list_chats("antigravity")
        self.assertEqual([(x["id"], x["title"], x["cwd"]) for x in agv], [("ag-1", "Fracture addon", str(self.addon))])
        msgs = ag.transcript("antigravity", "ag-1")["messages"]
        self.assertEqual([(m["role"], m["text"]) for m in msgs],
                         [("user", "kırılsın"), ("assistant", "Building it."), ("user", "tamam"), ("assistant", "Done ✓")])

        self.assertEqual(ag.resume_args("codex", "cx-1"), ["resume", "cx-1"])
        self.assertEqual(ag.resume_args("antigravity", "ag-1"), ["--conversation", "ag-1"])
        self.assertEqual(ag.resume_args("opencode", "oc-new"), ["-s", "oc-new"])
        self.assertTrue(all(ag.available(a) for a in ag.AGENTS))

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
        # one reply over two lines stays one message; its step says what it read and what came back
        self.assertEqual(tr["messages"][1]["tools"], [{"name": "Read", "kind": "read", "detail": "/work/game/car.py", "result": "x"}])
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
        self.assertEqual(r["imported"], {"claude_code": 4, "codex": 1, "antigravity": 1, "opencode": 2})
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

        # close one agent, then all: the lists go, nothing else
        self.assertTrue(c.delete("/api/agent-chats/codex", headers=ORIGIN).json()["ok"])
        state = {a["id"]: a["imported"] for a in c.get("/api/agent-chats").json()["agents"]}
        self.assertEqual(state, {"claude_code": True, "codex": False, "antigravity": True, "opencode": True})
        self.assertTrue(c.delete("/api/agent-chats", headers=ORIGIN).json()["ok"])
        self.assertFalse(any(a["imported"] for a in c.get("/api/agent-chats").json()["agents"]))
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

    def test_steps_pictures_and_times(self):
        import base64

        a = str(self.proj_a)
        png = base64.b64decode(PNG_B64)
        pic = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": PNG_B64}}
        _write("-work-game", SID_G, [
            {"type": "user", "cwd": a, "uuid": U1, "timestamp": "2026-12-02T09:00:00Z", "message": {"content": [
                {"type": "text", "text": "[Image: source: /tmp/x/images/1.png]\n\nLook at this"}, pic]}},
            {"type": "assistant", "cwd": a, "timestamp": "2026-12-02T09:00:05Z", "message": {"id": "g1", "content": [
                {"type": "tool_use", "id": "b1", "name": "Bash", "input": {"command": "ls -la", "description": "list"}},
                {"type": "tool_use", "id": "s1", "name": "mcp__Claude_Browser__computer", "input": {"action": "screenshot"}}]}},
            {"type": "user", "cwd": a, "uuid": U2, "message": {"content": [
                {"type": "tool_result", "tool_use_id": "b1", "content": "file.txt"},
                {"type": "tool_result", "tool_use_id": "s1", "is_error": True, "content": [{"type": "text", "text": "shot"}, pic]}]}},
            {"type": "assistant", "cwd": a, "message": {"id": "g2", "content": [{"type": "text", "text": "Done."}]}},
        ])
        msgs = cc.transcript(SID_G)["messages"]
        self.assertEqual([m["role"] for m in msgs], ["user", "assistant", "assistant"])
        # the picture you pasted is shown, not the "[Image: source: …]" note Claude Code wrote next to it
        self.assertEqual((msgs[0]["text"], msgs[0]["images"], msgs[0]["ts"]), ("Look at this", [{"u": U1, "n": 0}], "2026-12-02T09:00:00Z"))
        self.assertEqual(msgs[1]["tools"], [
            {"name": "Bash", "kind": "command", "detail": "ls -la", "result": "file.txt"},
            {"name": "Claude_Browser · computer", "kind": "browser", "detail": "screenshot", "result": "shot", "error": True,
             "images": [{"u": U2, "n": 0}]},
        ])
        self.assertEqual(cc.image(SID_G, U1, 0), (png, "image/png"))
        self.assertEqual(cc.image(SID_G, U2, 0), (png, "image/png"))
        self.assertIsNone(cc.image(SID_G, U2, 1))
        self.assertIsNone(cc.image(SID_G, "../../etc/passwd", 0))
        c = self.client
        c.post("/api/agent-chats/import", headers=ORIGIN)
        r = c.get(f"/api/agent-chats/claude_code/{SID_G}/image", params={"u": U1, "n": 0})
        self.assertEqual((r.status_code, r.headers["content-type"], r.content), (200, "image/png", png))
        self.assertEqual(c.get(f"/api/agent-chats/claude_code/{SID_G}/image", params={"u": U1, "n": 5}).status_code, 404)
        c.delete("/api/agent-chats/claude_code", headers=ORIGIN)  # closed: its pictures are not served any more
        self.assertEqual(c.get(f"/api/agent-chats/claude_code/{SID_G}/image", params={"u": U1, "n": 0}).status_code, 404)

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

    def test_large_first_message_and_real_activity_order(self):
        a = str(self.proj_a)
        # First user line > 512 KiB (e.g. a pasted screenshot): must keep cwd, title and still be listed
        big_img = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "A" * 700_000}}
        f_old_touched = _write("-work-game", SID_H, [
            {"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-08-01T10:00:00Z"},
            {"type": "user", "cwd": a, "timestamp": "2026-08-01T10:00:01Z",
             "message": {"role": "user", "content": [{"type": "text", "text": "Fix the huge screenshot chat"}, big_img]}},
            {"type": "assistant", "cwd": a, "timestamp": "2026-08-01T10:00:05Z",
             "message": {"id": "h1", "content": [{"type": "text", "text": "Sure."}]}},
            # Background metadata appended months later bumps the file's mtime without any real conversation
            {"type": "cost-state", "sessionId": SID_H},
        ])
        f_recent = _write("-work-game", SID_I, [
            {"type": "user", "cwd": a, "timestamp": "2026-12-12T15:00:00Z",
             "message": {"role": "user", "content": "Brand new chat"}},
            {"type": "assistant", "cwd": a, "timestamp": "2026-12-12T15:05:00Z",
             "message": {"id": "i1", "content": [{"type": "text", "text": "Working on it."}]}},
        ])
        # Make the older chat have a newer filesystem mtime than the genuinely newer chat
        _os.utime(f_recent, (1797080000, 1797080000))
        _os.utime(f_old_touched, (1797100000, 1797100000))
        try:
            listed = cc.list_sessions()
            by_id = {x["id"]: x for x in listed}
            self.assertIn(SID_H, by_id)
            self.assertEqual(by_id[SID_H]["cwd"], a)
            self.assertEqual(by_id[SID_H]["title"], "Fix the huge screenshot chat")
            self.assertIn(SID_I, by_id)
            # Newer real conversation sorts ahead of old chat whose mtime was bumped by background metadata
            order = [x["id"] for x in listed]
            self.assertLess(order.index(SID_I), order.index(SID_H))
            self.assertGreater(by_id[SID_I]["mtime"], by_id[SID_H]["mtime"])
        finally:
            f_old_touched.unlink(missing_ok=True)
            f_recent.unlink(missing_ok=True)

    def test_claude_desktop_pinned_sessions(self):
        desk = Path(_ROOT) / "claude-desktop"
        sdir = desk / "claude-code-sessions" / "org1" / "user1"
        sdir.mkdir(parents=True, exist_ok=True)
        (sdir / "local_starred.json").write_text(
            json.dumps({"cliSessionId": SID_A, "title": "Starred title", "isStarred": True, "isArchived": False})
        )
        (sdir / "local_archived.json").write_text(
            json.dumps({"cliSessionId": SID_B, "title": "Archived", "isStarred": True, "isArchived": True})
        )
        old = _os.environ.get("CLAUDE_DESKTOP_DIR")
        _os.environ["CLAUDE_DESKTOP_DIR"] = str(desk)
        try:
            by_id = {x["id"]: x for x in cc.list_sessions()}
            self.assertTrue(by_id[SID_A].get("pinned"))
            self.assertFalse(by_id[SID_B].get("pinned"))
            self.assertFalse(by_id[SID_C].get("pinned"))
            c = self.client
            c.post("/api/agent-chats/import", json={"agents": ["claude_code"]}, headers=ORIGIN)
            cc_agent = next(a for a in c.get("/api/agent-chats").json()["agents"] if a["id"] == "claude_code")
            imp = {x["id"]: x for x in cc_agent["items"]}
            self.assertTrue(imp[SID_A].get("pinned"))
            self.assertFalse(imp[SID_B].get("pinned"))
        finally:
            self.client.delete("/api/agent-chats", headers=ORIGIN)
            if old is None:
                _os.environ.pop("CLAUDE_DESKTOP_DIR", None)
            else:
                _os.environ["CLAUDE_DESKTOP_DIR"] = old
            shutil.rmtree(desk, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
