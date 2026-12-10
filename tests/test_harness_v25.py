"""
Blob Assistant — v25 harness tests: local-model context/sampling profiles, honest tool output budgets,
in-turn pruning, tolerant editing, argument normalization, streaming + retries + prompt caching +
reasoning round-trips for remote APIs, cross-turn transcripts, task-driven continuation,
repeated-error blocking, load_tools and partial-progress recovery.

Run:  PYTHONPATH=. python tests/test_harness_v25.py
"""

from __future__ import annotations

import os as _os
import tempfile as _tempfile

# Never read the real user's private personas in tests
_os.environ.setdefault("MY_ASSISTANT_USER_PERSONAS_DIR", _tempfile.mkdtemp(prefix="ma_test_personas_"))

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import httpx

from capabilities import load_all_capabilities
from config.settings import settings as _test_settings

# FastAPI's TestClient sends `Host: testserver`; allow it for tests only (see core/security.py)
_test_settings._data.setdefault("security", {})["allowed_hosts"] = ["testserver"]
from capabilities.registry import ToolContext, registry, tool
from core.models import ChatResponse, ToolCall, ToolResult

_TMP_ROOT = _os.environ.get("MY_ASSISTANT_TEST_TMP") or None


def _sse(events: list[dict]) -> bytes:
    return "".join(f"event: {e.get('type', 'x')}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


def _openai_sse(chunks: list[dict]) -> bytes:
    return ("".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n").encode()


_FAIL_COUNTER = {"n": 0}


@tool(
    name="_t_fail_tool",
    description="Test tool that always fails with the same error.",
    group="files",
    parameters={"code": {"type": "string", "description": "code", "required": True}},
)
def _t_fail_tool(code: str) -> ToolResult:
    _FAIL_COUNTER["n"] += 1
    return ToolResult.error("Traceback (most recent call last):\nAttributeError: 'Action' object has no attribute 'fcurves'")


class _ScriptedBackend:
    """Fake LLM backend that replays a scripted list of responses (or exceptions)."""

    def __init__(self, name: str, model: str, script: list) -> None:
        self.name = name
        self.model = model
        self.script = list(script)
        self.calls: list[dict] = []

    async def chat(self, messages, *, tools=None, model=None, temperature=None, effort=None, progress_callback=None):
        self.calls.append({"messages": json.loads(json.dumps(messages, default=str)), "tools": list(tools) if tools else tools})
        item = self.script.pop(0) if self.script else ChatResponse(content="(script finished)")
        if isinstance(item, Exception):
            raise item
        if callable(item):
            return item(messages, tools)
        return item

    async def chat_stream(self, messages, *, model=None, temperature=None, effort=None):
        yield "stream"

    async def embed(self, text, model=None):
        return None


class _Factory:
    def __init__(self, backend) -> None:
        self.backend = backend

    def get(self, backend_name="ollama", model=None):
        return self.backend

    async def close(self):
        return None


class HarnessV25Tests(unittest.TestCase):
    def setUp(self) -> None:
        load_all_capabilities()
        self.tmp = tempfile.TemporaryDirectory(dir=_TMP_ROOT)
        self._prev_log = os.environ.get("MY_ASSISTANT_LOG_DIR")
        os.environ["MY_ASSISTANT_LOG_DIR"] = str(Path(self.tmp.name) / "logs")
        self.ws = Path(self.tmp.name) / "ws"
        self.ws.mkdir()

    def tearDown(self) -> None:
        if self._prev_log is None:
            os.environ.pop("MY_ASSISTANT_LOG_DIR", None)
        else:
            os.environ["MY_ASSISTANT_LOG_DIR"] = self._prev_log
        self.tmp.cleanup()

    # ── helpers ──────────────────────────────────────────────────────────
    def _runtime(self, backend, *, session_backend: str = "", session_model: str = ""):
        from core.daemon import AssistantRuntime

        rt = AssistantRuntime(db_path=Path(self.tmp.name) / f"rt_{id(backend)}.sqlite3", start_channels=False)
        rt.orchestrator.llm_factory = _Factory(backend)
        rt.llm_factory = rt.orchestrator.llm_factory
        rt.orchestrator.tts = None
        sess = rt.db.create_session("age", title="T")
        upd: dict = {"workspace_dir": str(self.ws)}
        if session_model:
            upd.update({"backend": session_backend, "model": session_model})
        rt.db.update_session(sess["id"], **upd)
        return rt, sess["id"]

    # ── 1. profiles ──────────────────────────────────────────────────────
    def test_01_model_profiles_and_ollama_payload(self):
        from core.llm.model_profiles import context_window_for, local_profile, tool_output_budget_chars
        from core.llm.ollama import OllamaBackend

        self.assertEqual(local_profile("gemma4:26b")["num_ctx"], 65536)
        self.assertTrue(local_profile("gemma4:26b")["think"])
        self.assertEqual(context_window_for("anthropic", "claude-opus-5-5"), 200_000)
        self.assertEqual(context_window_for("gemini", "gemini-2.5-pro"), 1_000_000)
        self.assertEqual(tool_output_budget_chars("ollama", "gemma4:26b"), 16000)

        ob = OllamaBackend(model="gemma4:26b")
        p = ob._build_payload(
            [{"role": "user", "content": "hi", "_provider_state": {"x": 1}}], effort="medium", temperature=0.2
        )
        self.assertEqual(p["options"]["num_ctx"], 65536)
        self.assertNotIn("temperature", p["options"])  # model's own sampling (temp 1.0 / top_k 64) is kept
        self.assertTrue(p["think"])
        self.assertNotIn("_provider_state", p["messages"][0])

    def test_02_ollama_usage_from_stream(self):
        from core.llm.ollama import OllamaBackend

        def handler(request: httpx.Request) -> httpx.Response:
            lines = [
                {"message": {"role": "assistant", "content": "Hel"}, "done": False},
                {"message": {"role": "assistant", "content": "lo"}, "done": False},
                {"message": {"role": "assistant", "content": ""}, "done": True, "done_reason": "stop", "prompt_eval_count": 1234, "eval_count": 5},
            ]
            return httpx.Response(200, content="\n".join(json.dumps(x) for x in lines).encode())

        ob = OllamaBackend(model="gemma4:26b")
        ob._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        resp = asyncio.run(ob.chat([{"role": "user", "content": "hi"}]))
        self.assertEqual(resp.content, "Hello")
        self.assertEqual(resp.raw["usage"], {"input_tokens": 1234, "output_tokens": 5})

    # ── 2. tool arguments, budgets, editing ──────────────────────────────
    def test_03_argument_normalization(self):
        (self.ws / "a.py").write_text("x = 1\n", encoding="utf-8")
        ctx = ToolContext(db=None, bus=None, vram=None, llm_factory=None, workspace_dir=str(self.ws))
        r = asyncio.run(registry.execute("read_file", {"file_path": "a.py", "offset": "1", "limit": 1}, ctx))
        self.assertIn("lines 1-1 of 1", r.text)
        r = asyncio.run(registry.execute("write_file", {"path": "b.txt", "content": "z", "mode": "w"}, ctx))
        self.assertIn("Ignored unknown parameter(s) for `write_file`: mode", r.text)
        self.assertTrue((self.ws / "b.txt").exists())  # relative path anchored at the project folder
        r = asyncio.run(registry.execute("write_file", {"content": "z"}, ctx))
        self.assertEqual(r.kind, "error")
        self.assertIn("missing required parameter(s): path", r.text)
        r = asyncio.run(registry.execute("reed_file", {}, ctx))
        self.assertIn("Did you mean: read_file", r.text)

    def test_04_read_file_budget_and_fit_output(self):
        from core.orchestrator import _fit_tool_output

        big = self.ws / "big.py"
        big.write_text("\n".join(f"line_{i} = {'x' * 60}" for i in range(1, 801)), encoding="utf-8")
        ctx = ToolContext(db=None, bus=None, vram=None, llm_factory=None, workspace_dir=str(self.ws), output_budget_chars=4000)
        r = asyncio.run(registry.execute("read_file", {"path": "big.py"}, ctx))
        self.assertLessEqual(len(r.text), 4000)
        self.assertIn("output budget reached", r.text)
        self.assertRegex(r.text, r"lines 1-\d+ of 800")
        self.assertIn("start_line=", r.text)

        fitted = _fit_tool_output("A" * 5000 + "TAIL_ERROR", 1000)
        self.assertLessEqual(len(fitted), 1300)
        self.assertIn("OUTPUT TRIMMED", fitted)
        self.assertTrue(fitted.endswith("TAIL_ERROR"))

    def test_05_tolerant_patch_and_syntax_check(self):
        f = self.ws / "m.py"
        f.write_text("def f(x):\n    if x:\n        return 1\n    return 2\n", encoding="utf-8")
        ctx = ToolContext(db=None, bus=None, vram=None, llm_factory=None, workspace_dir=str(self.ws))
        # Copied read_file line-number prefixes are tolerated
        r = asyncio.run(
            registry.execute(
                "patch_file",
                {"path": "m.py", "old_string": "   2:     if x:\n   3:         return 1", "new_string": "   2:     if x > 0:\n   3:         return 10"},
                ctx,
            )
        )
        self.assertIn("line-number-prefix", r.text)
        self.assertIn("if x > 0:\n        return 10", f.read_text())
        # Wrong indentation is tolerated and re-indented
        r = asyncio.run(registry.execute("patch_file", {"path": "m.py", "target": "if x > 0:\nreturn 10", "replacement": "if x > 1:\n    return 11"}, ctx))
        self.assertIn("indentation", r.text)
        self.assertIn("    if x > 1:\n        return 11", f.read_text())
        # Broken edit is reported immediately
        r = asyncio.run(registry.execute("patch_file", {"path": "m.py", "target": "return 2", "replacement": "return (2"}, ctx))
        self.assertIn("Syntax check FAILED (python)", r.text)

    def test_06_inflight_pruning(self):
        from core.orchestrator import _PRUNED_MARK, _prune_inflight_messages

        msgs = [{"role": "system", "content": "SYS"}, {"role": "user", "content": "do it"}]
        for i in range(10):
            msgs.append({"role": "assistant", "content": "", "tool_calls": [{"id": f"c{i}", "function": {"name": "read_file", "arguments": {"path": f"f{i}"}}}]})
            msgs.append({"role": "tool", "tool_call_id": f"c{i}", "name": "read_file", "content": f"R{i} " + "y" * 8000})
        n = _prune_inflight_messages(msgs, budget_tokens=12000, keep_recent_tool_results=3)
        self.assertGreater(n, 0)
        tool_msgs = [m for m in msgs if m["role"] == "tool"]
        self.assertTrue(tool_msgs[0]["content"].startswith(_PRUNED_MARK))
        self.assertFalse(tool_msgs[-1]["content"].startswith(_PRUNED_MARK))
        self.assertEqual(msgs[1]["content"], "do it")

    # ── 3. Anthropic: streaming, caching, thinking, retries ──────────────
    def test_07_anthropic_stream_cache_thinking_and_retry(self):
        from core.llm.remote_providers import AnthropicBackend

        seen_payloads: list[dict] = []
        state = {"n": 0}
        events = [
            {"type": "message_start", "message": {"usage": {"input_tokens": 10, "cache_read_input_tokens": 900}}},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "plan it"}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "SIG123"}},
            {"type": "content_block_stop", "index": 0},
            {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "toolu_X", "name": "read_file", "input": {}}},
            {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": '{"path": "a'}},
            {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": '.py"}'}},
            {"type": "content_block_stop", "index": 1},
            {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 42}},
            {"type": "message_stop"},
        ]

        def handler(request: httpx.Request) -> httpx.Response:
            state["n"] += 1
            seen_payloads.append(json.loads(request.content))
            if state["n"] == 1:
                return httpx.Response(529, json={"type": "error", "error": {"type": "overloaded_error"}})
            return httpx.Response(200, content=_sse(events), headers={"content-type": "text/event-stream"})

        ab = AnthropicBackend(api_key="k", model="claude-sonnet-4-5")
        ab._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        tools = [{"type": "function", "function": {"name": "read_file", "description": "d", "parameters": {"type": "object", "properties": {}}}}]
        with mock.patch("core.llm.http_retry.backoff_delay", return_value=0.0):
            resp = asyncio.run(ab.chat([{"role": "system", "content": "SYS"}, {"role": "user", "content": "read a.py"}], tools=tools, effort="medium"))
        self.assertEqual(state["n"], 2)  # 529 overloaded → retried
        self.assertEqual(resp.tool_calls[0].arguments, {"path": "a.py"})
        self.assertEqual(resp.raw["_provider_state"]["anthropic_thinking"][0]["signature"], "SIG123")
        p = seen_payloads[-1]
        self.assertTrue(p["stream"])
        self.assertEqual(p["system"][0]["cache_control"], {"type": "ephemeral"})
        self.assertIn("cache_control", p["tools"][-1])
        self.assertIn("cache_control", p["messages"][-1]["content"][-1])

        # Thinking blocks go back unchanged in front of the tool_use they produced
        _, norm = ab._split_system_and_messages(
            [
                {"role": "user", "content": "go"},
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{"id": "toolu_X", "function": {"name": "read_file", "arguments": {"path": "a.py"}}}],
                    "_provider_state": resp.raw["_provider_state"],
                },
                {"role": "tool", "tool_call_id": "toolu_X", "content": "ok"},
            ]
        )
        self.assertEqual([b["type"] for b in norm[1]["content"]], ["thinking", "tool_use"])

        # Tool-free requests flatten tool blocks (the API rejects tool_use without `tools`)
        payload = ab._build_payload(
            [
                {"role": "user", "content": "go"},
                {"role": "assistant", "content": "", "tool_calls": [{"id": "t1", "function": {"name": "x", "arguments": {}}}]},
                {"role": "tool", "tool_call_id": "t1", "content": "res"},
            ],
            tools=None,
            model="claude-sonnet-4-5",
            temperature=None,
            effort="low",
        )
        dump = json.dumps(payload["messages"])
        self.assertNotIn('"tool_use"', dump)
        self.assertIn("[tool result]: res", dump)

    def test_08_anthropic_max_tokens_400_adapts(self):
        from core.llm.remote_providers import AnthropicBackend

        payload = {"model": "claude-opus-4-20250514", "max_tokens": 64000, "thinking": {"type": "enabled", "budget_tokens": 48000}}
        changed = AnthropicBackend._adapt_payload_on_400(
            payload, "max_tokens: 64000 > 32000, which is the maximum allowed number of output tokens", "max"
        )
        self.assertTrue(changed)
        self.assertEqual(payload["max_tokens"], 32000)
        self.assertLess(payload["thinking"]["budget_tokens"], 32000)

    def test_08b_anthropic_thinking_bound_to_another_prefix(self):
        """Claude 5.x rejects a thinking block whose prefix changed (e.g. load_tools added tools mid-turn)."""
        from core.llm.remote_providers import THINKING_BINDING_BETA, AnthropicBackend

        seen: list[tuple[dict, str]] = []
        replies = iter(
            [
                httpx.Response(400, json={"type": "error", "error": {"type": "invalid_request_error", "message": (
                    "messages.3.content.0: Invalid `signature` in `thinking` block. The block is bound to a different "
                    "conversation. Remove the block, or set `thinking.block_binding.prefix_mismatch_behavior` to \"drop_block\"."
                )}}),
                httpx.Response(200, content=_sse([
                    {"type": "message_start", "message": {"usage": {"input_tokens": 5}}},
                    {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                    {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "done"}},
                    {"type": "content_block_stop", "index": 0},
                    {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 3}},
                    {"type": "message_stop"},
                ]), headers={"content-type": "text/event-stream"}),
            ]
        )

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append((json.loads(request.content), request.headers.get("anthropic-beta", "")))
            return next(replies)

        ab = AnthropicBackend(api_key="k", model="claude-opus-5-5")
        ab._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        tools = [{"type": "function", "function": {"name": "read_file", "description": "d", "parameters": {"type": "object", "properties": {}}}}]
        history = [
            {"role": "user", "content": "go"},
            {
                "role": "assistant", "content": "",
                "tool_calls": [{"id": "toolu_A", "function": {"name": "read_file", "arguments": {"path": "a"}}}],
                "_provider_state": {"anthropic_thinking": [{"type": "thinking", "thinking": "t", "signature": "OLD"}]},
            },
            {"role": "tool", "tool_call_id": "toolu_A", "content": "ok"},
        ]
        resp = asyncio.run(ab.chat(history, tools=tools, effort="medium"))
        self.assertEqual(resp.content, "done")
        first, beta = seen[0]
        self.assertEqual(first["thinking"]["block_binding"], {"prefix_mismatch_behavior": "drop_block"})
        self.assertIn(THINKING_BINDING_BETA, beta)
        self.assertFalse(any(k.startswith("_") for k in first))
        retry, _ = seen[1]
        self.assertNotIn('"thinking", "thinking"', json.dumps(retry["messages"]))
        self.assertFalse(any(b.get("type") == "thinking" for m in retry["messages"] if isinstance(m["content"], list) for b in m["content"]))

        # An API without the binding controls: drop `block_binding` and the beta header, keep thinking
        payload = {"thinking": {"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "drop_block"}}, "_betas": [THINKING_BINDING_BETA]}
        self.assertTrue(AnthropicBackend._adapt_payload_on_400(payload, "thinking.adaptive.block_binding: Extra inputs are not permitted", "medium"))
        self.assertEqual(payload["thinking"], {"type": "adaptive"})
        self.assertNotIn("_betas", payload)

    # ── 4. OpenAI-compatible: streaming tool calls, Gemini signatures, Responses API ──
    def test_09_openai_compat_stream_and_gemini_signature(self):
        from core.llm.openai_compat import OpenAICompatBackend

        chunks = [
            {"choices": [{"index": 0, "delta": {"role": "assistant", "tool_calls": [{"index": 0, "id": "call_1", "type": "function", "function": {"name": "read_file", "arguments": ""}, "extra_content": {"google": {"thought_signature": "TS1"}}}]}}]},
            {"choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "function": {"arguments": '{"path": '}}]}}]},
            {"choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "function": {"arguments": '"a.py"}'}}]}, "finish_reason": "tool_calls"}]},
        ]

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=_openai_sse(chunks), headers={"content-type": "text/event-stream"})

        be = OpenAICompatBackend(name="gemini", base_url="https://x.test/v1", model="gemini-3-pro", api_key="k")
        be._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        resp = asyncio.run(be.chat([{"role": "user", "content": "go"}], tools=[{"type": "function", "function": {"name": "read_file", "parameters": {}}}]))
        self.assertEqual(resp.tool_calls[0].arguments, {"path": "a.py"})
        self.assertEqual(resp.tool_calls[0].extra["extra_content"]["google"]["thought_signature"], "TS1")
        norm = be._normalize_messages(
            [{"role": "assistant", "content": "", "tool_calls": [{"id": "call_1", "function": {"name": "read_file", "arguments": {"path": "a.py"}}, "extra_content": {"google": {"thought_signature": "TS1"}}}]}]
        )
        self.assertEqual(norm[0]["tool_calls"][0]["extra_content"]["google"]["thought_signature"], "TS1")

    def test_10_openai_responses_api_reasoning_roundtrip(self):
        from core.llm.openai_compat import OpenAICompatBackend

        seen: list[dict] = []
        final = {
            "status": "completed",
            "output": [
                {"type": "reasoning", "id": "rs_1", "encrypted_content": "ENC", "summary": [{"type": "summary_text", "text": "think"}]},
                {"type": "function_call", "call_id": "call_9", "name": "grep_code", "arguments": '{"pattern": "x"}'},
            ],
            "usage": {"input_tokens": 50, "output_tokens": 7},
        }

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append({"url": str(request.url), "body": json.loads(request.content)})
            body = _sse([{"type": "response.created"}, {"type": "response.completed", "response": final}])
            return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

        be = OpenAICompatBackend(name="openai", base_url="https://api.test/v1", model="gpt-5", api_key="k")
        be._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        resp = asyncio.run(
            be.chat(
                [{"role": "system", "content": "SYS"}, {"role": "user", "content": "find x"}],
                tools=[{"type": "function", "function": {"name": "grep_code", "parameters": {"type": "object"}}}],
                effort="high",
            )
        )
        self.assertTrue(seen[0]["url"].endswith("/responses"))
        self.assertEqual(seen[0]["body"]["instructions"], "SYS")
        self.assertEqual(seen[0]["body"]["include"], ["reasoning.encrypted_content"])
        self.assertEqual(resp.tool_calls[0].call_id, "call_9")
        state = resp.raw["_provider_state"]
        # Next request carries the encrypted reasoning item before the function call + its output
        _, items = be._responses_input(
            [
                {"role": "user", "content": "find x"},
                {"role": "assistant", "content": "", "tool_calls": [{"id": "call_9", "function": {"name": "grep_code", "arguments": {"pattern": "x"}}}], "_provider_state": state},
                {"role": "tool", "tool_call_id": "call_9", "content": "found"},
            ]
        )
        self.assertEqual([i.get("type", i.get("role")) for i in items], ["user", "reasoning", "function_call", "function_call_output"])
        self.assertEqual(items[1]["encrypted_content"], "ENC")

    # ── 5. orchestrator loop behaviour ───────────────────────────────────
    def test_11_task_driven_continuation_for_local_models(self):
        script = [
            ChatResponse(tool_calls=[ToolCall(name="manage_tasks", arguments={"action": "set", "tasks": [
                {"id": "1", "title": "Step A", "status": "in_progress"}, {"id": "2", "title": "Step B", "status": "pending"}]}, call_id="c1")]),
            ChatResponse(content="Step A is finished. Next comes step B."),
            ChatResponse(tool_calls=[
                ToolCall(name="manage_tasks", arguments={"action": "update", "task_id": "1", "status": "done"}, call_id="c2"),
                ToolCall(name="manage_tasks", arguments={"action": "update", "task_id": "2", "status": "done"}, call_id="c3"),
            ]),
            ChatResponse(content="Both steps are done."),
        ]
        be = _ScriptedBackend("ollama", "gemma4:26b", script)
        rt, sid = self._runtime(be)
        res = asyncio.run(rt.orchestrator.chat_persona(persona_id="age", user_text="iki adimli isi yap", session_id=sid))
        self.assertEqual(len(be.calls), 4)
        self.assertIn("Your task list still has open items", json.dumps(be.calls[2]["messages"]))
        self.assertEqual(res.text, "Both steps are done.")

    def test_12_repeated_error_is_blocked_until_lookup(self):
        _FAIL_COUNTER["n"] = 0
        code = "import bpy\nact = bpy.data.actions[0]\nfor fc in act.fcurves:\n    fc.update()\n"
        script = [
            ChatResponse(tool_calls=[ToolCall(name="_t_fail_tool", arguments={"code": code}, call_id="f1")]),
            ChatResponse(tool_calls=[ToolCall(name="_t_fail_tool", arguments={"code": code}, call_id="f2")]),
            ChatResponse(tool_calls=[ToolCall(name="_t_fail_tool", arguments={"code": code + "# retry\n"}, call_id="f3")]),
            # A genuinely different approach is allowed to run
            ChatResponse(tool_calls=[ToolCall(name="_t_fail_tool", arguments={"code": "print('totally different approach using layers')"}, call_id="f4")]),
            ChatResponse(content="I could not fix it."),
        ]
        be = _ScriptedBackend("anthropic", "claude-opus-5-5", script)
        rt, sid = self._runtime(be, session_backend="anthropic", session_model="claude-opus-5-5")
        asyncio.run(rt.orchestrator.chat_persona(persona_id="age", user_text="blender animasyonu duzelt", session_id=sid))
        self.assertEqual(_FAIL_COUNTER["n"], 3)  # the near-identical 3rd call was NOT executed, the different one was
        dump = json.dumps(be.calls[3]["messages"])
        self.assertIn("BLOCKED", dump)
        self.assertIn("SAME ERROR TWICE", dump)

    def test_13_load_tools_enables_tools_mid_turn(self):
        script = [
            ChatResponse(tool_calls=[ToolCall(name="load_tools", arguments={"names": ["clipboard_read_write"]}, call_id="l1")]),
            ChatResponse(content="ok"),
        ]
        be = _ScriptedBackend("ollama", "gemma4:26b", script)
        rt, sid = self._runtime(be)
        asyncio.run(rt.orchestrator.chat_persona(persona_id="age", user_text="dosyalari listele", session_id=sid))
        first = {t["function"]["name"] for t in be.calls[0]["tools"]}
        second = {t["function"]["name"] for t in be.calls[1]["tools"]}
        self.assertNotIn("clipboard_read_write", first)
        self.assertIn("clipboard_read_write", second)
        self.assertIn("load_tools", first)

    def test_14_transcript_replayed_next_turn_and_partial_failure(self):
        (self.ws / "notes.txt").write_text("SECRET_FACT_42\n", encoding="utf-8")
        script = [
            ChatResponse(tool_calls=[ToolCall(name="read_file", arguments={"path": "notes.txt"}, call_id="toolu_R1")]),
            ChatResponse(content="Read it."),
            # turn 2
            ChatResponse(content="It said SECRET_FACT_42."),
            # turn 3: one tool step, then the model call fails
            ChatResponse(tool_calls=[ToolCall(name="list_dir", arguments={"path": "."}, call_id="toolu_L1")]),
            RuntimeError("Anthropic API network error after 4 retries: ReadTimeout"),
        ]
        be = _ScriptedBackend("anthropic", "claude-opus-5-5", script)
        rt, sid = self._runtime(be, session_backend="anthropic", session_model="claude-opus-5-5")
        asyncio.run(rt.orchestrator.chat_persona(persona_id="age", user_text="notes.txt oku", session_id=sid))
        asyncio.run(rt.orchestrator.chat_persona(persona_id="age", user_text="ne yaziyordu", session_id=sid))
        turn2 = be.calls[2]["messages"]
        replayed = [m for m in turn2 if m.get("role") == "tool"]
        self.assertTrue(replayed, "previous turn's real tool results must be replayed")
        self.assertIn("SECRET_FACT_42", replayed[0]["content"])
        self.assertTrue(any(m.get("role") == "assistant" and m.get("tool_calls") for m in turn2))

        res3 = asyncio.run(rt.orchestrator.chat_persona(persona_id="age", user_text="klasoru listele", session_id=sid))
        self.assertIn("model call failed", res3.text)
        self.assertTrue(res3.meta.get("error"))
        scope = rt.db.persona_scope("age", sid)
        last = rt.db.get_recent_messages(scope, limit=1)[0]
        self.assertIn("list_dir", last["meta"].get("tool_digest", ""))

    def test_15_compact_keeps_tail(self):
        be = _ScriptedBackend("anthropic", "claude-opus-5-5", [ChatResponse(content="**Goals & Requirements**: test")])
        rt, sid = self._runtime(be, session_backend="anthropic", session_model="claude-opus-5-5")
        scope = rt.db.persona_scope("age", sid)
        for i in range(8):
            rt.db.add_message(scope=scope, channel="web", sender_role="user" if i % 2 == 0 else "assistant", content=f"msg {i}")
        info = asyncio.run(rt.orchestrator.compact_session(persona_id="age", session_id=sid, keep_tail=3))
        self.assertTrue(info["compacted"])
        msgs = rt.db.get_recent_messages(scope, limit=20)
        self.assertEqual(len(msgs), 4)
        self.assertTrue(msgs[0]["meta"].get("compacted"))
        self.assertEqual([m["content"] for m in msgs[1:]], ["msg 5", "msg 6", "msg 7"])

    def test_17_read_only_turn_can_read_but_not_write(self):
        (self.ws / "settings.yaml").write_text("database:\n  port: 5433\n", encoding="utf-8")
        script = [
            ChatResponse(tool_calls=[ToolCall(name="read_file", arguments={"path": "settings.yaml"}, call_id="r1")]),
            ChatResponse(tool_calls=[ToolCall(name="write_file", arguments={"path": "hacked.txt", "content": "x"}, call_id="w1")]),
            ChatResponse(content="Veritabanı 5433 portunu kullanıyor."),
        ]
        be = _ScriptedBackend("ollama", "gemma4:26b", script)
        rt, sid = self._runtime(be)
        res = asyncio.run(
            rt.orchestrator.chat_persona(
                persona_id="age",
                user_text="Bu projede veritabanı hangi portu kullanıyor? Sadece cevap ver, hiçbir dosyayı değiştirme.",
                session_id=sid,
            )
        )
        names = {t["function"]["name"] for t in be.calls[0]["tools"]}
        self.assertIn("read_file", names)
        self.assertNotIn("write_file", names)
        self.assertIn("READ-ONLY TURN", json.dumps(be.calls[0]["messages"]))
        self.assertIn("5433", json.dumps(be.calls[1]["messages"]))  # the real file content reached the model
        self.assertFalse((self.ws / "hacked.txt").exists())  # a changing tool is blocked even if the model calls it
        self.assertIn("5433", res.text)

    def test_18_lifecycle_tracks_and_closes_only_own_processes(self):
        import subprocess
        import time as _t

        from core import lifecycle

        with mock.patch.object(lifecycle, "run_dir", return_value=Path(self.tmp.name)):
            own = subprocess.Popen(["sleep", "60"], start_new_session=True)
            other = subprocess.Popen(["sleep", "60"], start_new_session=True)
            lifecycle.track(own.pid, kind="app", label="FakeBlender")
            # A stale entry whose PID now belongs to a different process must never be killed
            stale = {"pid": other.pid, "pgid": other.pid, "start": 1, "kind": "app", "label": "recycled", "cmd": "", "ts": 0}
            lifecycle._save(lifecycle._load() + [stale])
            alive = lifecycle.list_alive({"app"})
            self.assertEqual([e["label"] for e in alive], ["FakeBlender"])
            closed = lifecycle.terminate_tracked({"app"}, timeout=3)
            self.assertEqual(len(closed), 1)
            _t.sleep(0.2)
            self.assertIsNotNone(own.poll())
            self.assertIsNone(other.poll())
            other.kill()
            other.wait()

            # Daemon files belong to the process that wrote them
            tok = lifecycle.write_daemon_files(8099)
            self.assertEqual(lifecycle.read_control_token(), tok)
            self.assertEqual(oct((Path(self.tmp.name) / "control.token").stat().st_mode & 0o777), "0o600")
            lifecycle.remove_daemon_files()
            self.assertEqual(lifecycle.read_control_token(), "")

    def test_19_browser_idle_close_and_shutdown_preview(self):
        import time as _t

        from capabilities.browser_controller import BrowserController
        from config.settings import settings as _st

        bc = BrowserController()
        closed = {"n": 0}

        async def _fake_close():
            closed["n"] += 1
            bc._browser = None
            return {}

        bc.close = _fake_close  # type: ignore[assignment]
        bc._browser = object()
        bc._last_activity = _t.monotonic() - 11 * 60
        self.assertTrue(asyncio.run(bc.close_if_idle()))
        self.assertEqual(closed["n"], 1)
        bc._browser = object()
        bc.touch()
        self.assertFalse(asyncio.run(bc.close_if_idle()))  # recently used → stays open
        prev = _st.get("capabilities.browser_idle_minutes", 10)
        _st._data.setdefault("capabilities", {})["browser_idle_minutes"] = 0
        try:
            bc._last_activity = _t.monotonic() - 99 * 60
            self.assertFalse(asyncio.run(bc.close_if_idle()))  # 0 = never auto-close
        finally:
            _st._data["capabilities"]["browser_idle_minutes"] = prev

        # Shutdown preview is reachable with the launcher's control token (and not without auth)
        from fastapi.testclient import TestClient

        from core.daemon import AssistantRuntime, create_app

        rt = AssistantRuntime(db_path=Path(self.tmp.name) / "sd.sqlite3", start_channels=False)
        rt.control_token = "secret-token"
        app = create_app(rt)
        with TestClient(app) as client:
            self.assertEqual(client.get("/api/system/shutdown/preview").status_code, 401)
            r = client.get("/api/system/shutdown/preview", headers={"X-Control-Token": "secret-token"})
            self.assertEqual(r.status_code, 200)
            for key in ("running_tasks", "browser_open", "background_processes", "apps", "loaded_models"):
                self.assertIn(key, r.json())
            self.assertEqual(client.get("/api/system/shutdown/preview", headers={"X-Control-Token": "wrong"}).status_code, 401)
        # The full cleanup itself (without stopping the test process)
        with mock.patch.object(rt.vram, "evict_all_vram", return_value={"unloaded_ollama": []}):
            summary = asyncio.run(rt.shutdown_everything(close_apps=False))
        self.assertFalse(summary["close_apps"])
        self.assertIn("closed_programs", summary)

    def test_16_blender_api_docs_tool(self):
        from capabilities.docs_tools import _docs_dir

        if not _docs_dir():
            self.skipTest("Blender API docs not installed on this machine")
        ctx = ToolContext(db=None, bus=None, vram=None, llm_factory=None, output_budget_chars=6000)
        r = asyncio.run(registry.execute("blender_api_docs", {"query": "Action fcurves channelbag"}, ctx))
        self.assertIn("ActionChannelbag", r.text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
