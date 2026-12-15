"""
Blob Assistant — OpenAI-Compatible Backend.
Works with local llama-server (llama.cpp), vLLM, LM Studio, AND OpenAI / Gemini / OpenRouter / DeepSeek /
xAI / Groq / Mistral cloud APIs.

  - Streams every request (no total-time read timeout on long generations) with retries on 429/5xx.
  - Gemini: echoes the `extra_content` (thought signature) of each tool call back, as Gemini 3 requires.
  - OpenAI reasoning models (gpt-5*, o-series, codex): uses the Responses API so the encrypted reasoning
    items are carried across tool calls (like Codex does); falls back to Chat Completions if unavailable.
"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any, AsyncIterator

import httpx

from config.settings import settings
from core.llm.base import LLMBackend
from core.llm.http_retry import (
    RETRYABLE_EXC,
    RETRYABLE_STATUS,
    RetryableStreamError,
    max_retries,
    sleep_before_retry,
    stream_timeout,
)
from core.models import ChatResponse, ToolCall

log = logging.getLogger("my_assistant.llm.openai_compat")

_RESPONSES_MODEL_RE = re.compile(r"^(?:openai/)?(?:gpt-5|o\d|codex)", re.I)
_USAGE_STREAM_PROVIDERS = {"openai", "openrouter", "deepseek", "xai", "groq"}


class OpenAICompatBackend(LLMBackend):
    def __init__(
        self,
        *,
        name: str = "openai_compat",
        base_url: str,
        model: str,
        api_key: str = "",
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        from core.version import __version__

        headers = {"Content-Type": "application/json", "User-Agent": f"BlobAssistant/{__version__} (+https://blobidea.com)"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        if extra_headers:
            headers.update(extra_headers)
        self._client = httpx.AsyncClient(headers=headers, timeout=stream_timeout())
        self._responses_disabled: set[str] = set()
        self._no_stream_usage = False

    async def close(self) -> None:
        await self._client.aclose()

    # ── Message conversion ────────────────────────────────────────────────

    def _normalize_messages(self, messages: list[dict[str, Any]], *, model: str = "") -> list[dict[str, Any]]:
        """Translate Ollama-style `images`, `tool_calls`, and `tool` messages into strict OpenAI/Gemini format."""
        out: list[dict[str, Any]] = []
        pending_ids: list[str] = []
        seq = 0
        # DeepSeek thinking mode requires echoing `reasoning_content` on assistant tool_calls within
        # the current user turn (after the last user message), while omitting it on older completed turns.
        m_low = (model or self.model or "").lower()
        echo_reasoning = self.name == "deepseek" or ("deepseek" in m_low and ("reasoner" in m_low or "r1" in m_low or "v3" in m_low))
        last_user_idx = -1
        if echo_reasoning:
            for idx, msg in enumerate(messages):
                if msg.get("role") == "user":
                    last_user_idx = idx
        for idx, m in enumerate(messages):
            role = m.get("role", "user")
            if role == "assistant" and m.get("tool_calls"):
                norm_tcs: list[dict[str, Any]] = []
                pending_ids = []
                for tc in m.get("tool_calls") or []:
                    fn = tc.get("function", {}) if isinstance(tc, dict) else {}
                    cid = tc.get("id") or f"call_{seq}"
                    seq += 1
                    args = fn.get("arguments", {})
                    args_str = args if isinstance(args, str) else json.dumps(args or {}, ensure_ascii=False)
                    pending_ids.append(cid)
                    entry = {
                        "id": cid,
                        "type": "function",
                        "function": {"name": fn.get("name", ""), "arguments": args_str},
                    }
                    if isinstance(tc, dict) and tc.get("extra_content"):
                        entry["extra_content"] = tc["extra_content"]
                    norm_tcs.append(entry)
                asst_out: dict[str, Any] = {"role": "assistant", "content": m.get("content") or None, "tool_calls": norm_tcs}
                if echo_reasoning and idx > last_user_idx:
                    rc = m.get("_reasoning_content") or m.get("reasoning_content") or ""
                    if isinstance(rc, str) and rc:
                        asst_out["reasoning_content"] = rc
                out.append(asst_out)
            elif role == "tool":
                cid = m.get("tool_call_id") or (pending_ids.pop(0) if pending_ids else f"call_{seq}")
                out.append(
                    {
                        "role": "tool",
                        "tool_call_id": cid,
                        "name": m.get("name", "tool"),
                        "content": str(m.get("content") or ""),
                    }
                )
            elif m.get("images"):
                from core.llm.remote_providers import detect_image_media_type

                parts: list[dict[str, Any]] = [{"type": "text", "text": m.get("content", "")}]
                for img_b64 in m["images"]:
                    mime = detect_image_media_type(img_b64)
                    parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{img_b64}"}})
                out.append({"role": role, "content": parts})
            else:
                out.append({"role": role, "content": m.get("content", "")})
        return out

    def _uses_responses_api(self, model: str) -> bool:
        return self.name == "openai" and bool(_RESPONSES_MODEL_RE.match(model or "")) and model not in self._responses_disabled

    # ── Chat Completions (streamed) ───────────────────────────────────────

    def _completions_payload(
        self, messages: list[dict[str, Any]], *, tools, model: str, temperature: float | None, effort: str | None
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"model": model, "messages": self._normalize_messages(messages, model=model), "stream": True}
        if self.name in _USAGE_STREAM_PROVIDERS and not self._no_stream_usage:
            payload["stream_options"] = {"include_usage": True}
        if temperature is not None:
            payload["temperature"] = float(temperature)
        eff = (effort or "").strip().lower()
        tlow = model.lower()
        supports_reasoning_effort = self.name in ("openai", "gemini", "xai") and any(
            k in tlow for k in ("o1", "o3", "o4", "gpt-5", "gemini-2.5", "gemini-3", "grok-3-mini")
        )
        if supports_reasoning_effort and eff in ("low", "medium", "high", "extra", "max"):
            payload["reasoning_effort"] = "high" if eff in ("extra", "max") else eff
            if tlow.startswith(("o1", "o3", "o4", "gpt-5")):
                payload.pop("temperature", None)
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        return payload

    def _adapt_on_400(self, payload: dict[str, Any], err_text: str) -> bool:
        err_low = err_text.lower()
        changed = False
        for key in ("reasoning_effort", "temperature", "stream_options", "tool_choice"):
            if key in err_low and key in payload:
                payload.pop(key, None)
                if key == "stream_options":
                    self._no_stream_usage = True
                changed = True
        if "reasoning_content" in err_low and isinstance(payload.get("messages"), list):
            for msg in payload["messages"]:
                if isinstance(msg, dict) and "reasoning_content" in msg:
                    msg.pop("reasoning_content", None)
                    changed = True
        return changed

    async def _stream_completions_once(self, payload: dict[str, Any], progress_callback=None):
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        tool_acc: dict[int, dict[str, Any]] = {}
        finish_reason = ""
        usage: dict[str, Any] = {}
        t0 = time.monotonic()
        last_emit = 0.0
        n_chunks = 0
        async with self._client.stream("POST", f"{self.base_url}/chat/completions", json=payload) as resp:
            if resp.status_code != 200:
                body = (await resp.aread()).decode("utf-8", errors="replace")
                return resp.status_code, {}, body, {k.lower(): v for k, v in resp.headers.items()}
            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                raw = line[5:].strip()
                if raw == "[DONE]":
                    break
                try:
                    chunk = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if isinstance(chunk.get("error"), dict):
                    err = chunk["error"]
                    msg = str(err.get("message") or err)
                    if any(k in msg.lower() for k in ("overload", "rate limit", "unavailable", "timeout", "internal")):
                        raise RetryableStreamError(msg)
                    return 500, {}, msg, {}
                if chunk.get("usage"):
                    usage = chunk["usage"]
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    if delta.get("content"):
                        content_parts.append(delta["content"])
                    rc = delta.get("reasoning_content") or delta.get("reasoning")
                    if isinstance(rc, str) and rc:
                        reasoning_parts.append(rc)
                    for tc in delta.get("tool_calls") or []:
                        idx = int(tc.get("index", len(tool_acc)))
                        acc = tool_acc.setdefault(idx, {"id": "", "name": "", "arguments": "", "extra_content": None})
                        if tc.get("id"):
                            acc["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            acc["name"] += fn["name"] if not acc["name"].endswith(fn["name"]) else ""
                        if fn.get("arguments"):
                            acc["arguments"] += fn["arguments"]
                        if tc.get("extra_content"):
                            acc["extra_content"] = tc["extra_content"]
                    if choice.get("finish_reason"):
                        finish_reason = choice["finish_reason"]
                n_chunks += 1
                now = time.monotonic()
                if progress_callback and now - last_emit >= 0.35:
                    last_emit = now
                    try:
                        await progress_callback(
                            {
                                "phase": "tool_call" if tool_acc else ("thinking" if reasoning_parts and not content_parts else "generating"),
                                "tokens": n_chunks,
                                "elapsed_s": round(now - t0, 1),
                                "thinking": "".join(reasoning_parts)[-900:],
                                "content_preview": "".join(content_parts)[-400:],
                                "tool_names": [a["name"] for a in tool_acc.values()],
                            }
                        )
                    except Exception:
                        pass
        data = {
            "content": "".join(content_parts),
            "reasoning": "".join(reasoning_parts),
            "tool_calls": [tool_acc[i] for i in sorted(tool_acc)],
            "finish_reason": finish_reason,
            "usage": usage,
        }
        return 200, data, "", {}

    async def _chat_completions(self, messages, *, tools, model, temperature, effort, progress_callback) -> ChatResponse:
        payload = self._completions_payload(messages, tools=tools, model=model, temperature=temperature, effort=effort)
        retries = max_retries()
        attempt = 0
        adapt_rounds = 0
        while True:
            try:
                status, data, err_text, headers = await self._stream_completions_once(payload, progress_callback)
            except (*RETRYABLE_EXC, RetryableStreamError) as exc:
                if attempt < retries:
                    attempt += 1
                    await sleep_before_retry(f"{self.name} {model}", attempt, f"{type(exc).__name__}: {exc}")
                    continue
                raise RuntimeError(f"{self.name} API failed after {attempt} retries: {type(exc).__name__}: {exc}") from exc
            if status == 200:
                break
            if status == 400 and adapt_rounds < 3 and self._adapt_on_400(payload, err_text):
                adapt_rounds += 1
                continue
            if status in RETRYABLE_STATUS and attempt < retries:
                attempt += 1
                await sleep_before_retry(f"{self.name} {model}", attempt, f"HTTP {status}: {err_text[:160]}", headers.get("retry-after"))
                continue
            raise RuntimeError(f"{self.name} API {status}: {err_text[:400]}")

        tcs: list[ToolCall] = []
        for idx, acc in enumerate(data.get("tool_calls") or []):
            args_raw = acc.get("arguments") or ""
            try:
                args = json.loads(args_raw) if args_raw.strip() else {}
            except json.JSONDecodeError:
                args = {}
            extra = {"extra_content": acc["extra_content"]} if acc.get("extra_content") else {}
            tcs.append(
                ToolCall(
                    name=acc.get("name", ""),
                    arguments=args if isinstance(args, dict) else {},
                    call_id=acc.get("id") or f"call_{idx}",
                    extra=extra,
                )
            )
        raw: dict[str, Any] = {"usage": data.get("usage") or {}, "finish_reason": data.get("finish_reason")}
        if data.get("finish_reason") == "length":
            raw["done_reason"] = "length"
        if data.get("reasoning"):
            raw["message"] = {"thinking": data["reasoning"]}
        return ChatResponse(content=data.get("content") or "", tool_calls=tcs, model=model, raw=raw)

    # ── Responses API (OpenAI reasoning models) ───────────────────────────

    @staticmethod
    def _responses_input(messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
        from core.llm.remote_providers import detect_image_media_type

        instructions: list[str] = []
        items: list[dict[str, Any]] = []
        seen_first_non_system = False
        for m in messages:
            role = m.get("role", "user")
            content = m.get("content")
            if role == "system":
                if not seen_first_non_system:
                    instructions.append(str(content or ""))
                else:
                    items.append({"role": "developer", "content": str(content or "")})
                continue
            seen_first_non_system = True
            if role == "assistant" and m.get("tool_calls"):
                state = m.get("_provider_state") if isinstance(m.get("_provider_state"), dict) else {}
                for r_item in state.get("openai_reasoning") or []:
                    items.append(r_item)
                if content:
                    items.append({"role": "assistant", "content": str(content)})
                for tc in m.get("tool_calls") or []:
                    fn = tc.get("function", {}) if isinstance(tc, dict) else {}
                    args = fn.get("arguments", {})
                    items.append(
                        {
                            "type": "function_call",
                            "call_id": tc.get("id") or f"call_{len(items)}",
                            "name": fn.get("name", ""),
                            "arguments": args if isinstance(args, str) else json.dumps(args or {}, ensure_ascii=False),
                        }
                    )
            elif role == "tool":
                items.append(
                    {"type": "function_call_output", "call_id": m.get("tool_call_id") or "", "output": str(content or "")}
                )
            elif m.get("images") and role == "user":
                parts: list[dict[str, Any]] = [{"type": "input_text", "text": str(content or "")}]
                for img in m["images"]:
                    parts.append({"type": "input_image", "image_url": f"data:{detect_image_media_type(img)};base64,{img}"})
                items.append({"role": "user", "content": parts})
            else:
                items.append({"role": "assistant" if role == "assistant" else "user", "content": str(content or "")})
        return "\n\n".join(i for i in instructions if i), items

    async def _responses_once(self, payload: dict[str, Any], progress_callback=None):
        final: dict[str, Any] | None = None
        t0 = time.monotonic()
        last_emit = 0.0
        text_preview: list[str] = []
        think_preview: list[str] = []
        n_chunks = 0
        async with self._client.stream("POST", f"{self.base_url}/responses", json=payload) as resp:
            if resp.status_code != 200:
                body = (await resp.aread()).decode("utf-8", errors="replace")
                return resp.status_code, {}, body, {k.lower(): v for k, v in resp.headers.items()}
            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                try:
                    ev = json.loads(line[5:].strip())
                except Exception:
                    continue
                et = str(ev.get("type") or "")
                n_chunks += 1
                if et == "response.output_text.delta":
                    text_preview.append(ev.get("delta") or "")
                elif et in ("response.reasoning_summary_text.delta", "response.reasoning_text.delta"):
                    think_preview.append(ev.get("delta") or "")
                elif et in ("response.completed", "response.incomplete"):
                    final = ev.get("response") or {}
                elif et == "response.failed":
                    err = ((ev.get("response") or {}).get("error")) or {}
                    msg = str(err.get("message") or err or "response.failed")
                    if isinstance(err, dict) and err.get("code") and str(err["code"]) not in msg:
                        msg = f"{err['code']}: {msg}"
                    if any(k in msg.lower() for k in ("overload", "rate", "server", "timeout")):
                        raise RetryableStreamError(msg)
                    return 500, {}, msg, {}
                elif et == "error":
                    msg = str(ev.get("message") or ev.get("error") or "stream error")
                    if ev.get("code") and str(ev["code"]) not in msg:
                        msg = f"{ev['code']}: {msg}"
                    if any(k in msg.lower() for k in ("overload", "rate", "server", "timeout")):
                        raise RetryableStreamError(msg)
                    return 500, {}, msg, {}
                now = time.monotonic()
                if progress_callback and now - last_emit >= 0.35:
                    last_emit = now
                    try:
                        await progress_callback(
                            {
                                "phase": "generating" if text_preview else "thinking",
                                "tokens": n_chunks,
                                "elapsed_s": round(now - t0, 1),
                                "thinking": "".join(think_preview)[-900:],
                                "content_preview": "".join(text_preview)[-400:],
                                "tool_names": [],
                            }
                        )
                    except Exception:
                        pass
        if final is None:
            raise RetryableStreamError("Responses stream ended without a final response")
        return 200, final, "", {}

    def _responses_payload(self, messages, *, tools, model, effort) -> dict[str, Any]:
        instructions, items = self._responses_input(messages)
        eff = (effort or "medium").strip().lower()
        payload: dict[str, Any] = {
            "model": model,
            "input": items,
            "stream": True,
            "store": False,
            "include": ["reasoning.encrypted_content"],
            "reasoning": {"effort": "high" if eff in ("extra", "max") else (eff if eff in ("low", "medium", "high") else "medium"), "summary": "auto"},
        }
        if instructions:
            payload["instructions"] = instructions
        if tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "name": (t.get("function") or {}).get("name"),
                    "description": (t.get("function") or {}).get("description", ""),
                    "parameters": (t.get("function") or {}).get("parameters") or {"type": "object", "properties": {}},
                }
                for t in tools
                if isinstance(t, dict) and (t.get("function") or {}).get("name")
            ]
        return payload

    def _adapt_responses_400(self, payload: dict[str, Any], err_text: str) -> bool:
        """Drop a request field the server refused; True when the request should be sent again."""
        low = err_text.lower()
        changed = False
        if "summary" in low and "summary" in payload.get("reasoning", {}):
            payload["reasoning"].pop("summary", None)
            changed = True
        if "include" in low and "include" in payload:
            payload.pop("include", None)
            changed = True
        return changed

    def _responses_fatal(self, status: int, err_text: str) -> Exception | None:
        """An error that must not be retried (subclasses: quota/plan errors). None = normal handling."""
        return None

    async def _chat_responses(self, messages, *, tools, model, effort, progress_callback) -> ChatResponse:
        payload = self._responses_payload(messages, tools=tools, model=model, effort=effort)
        retries = max_retries()
        attempt = 0
        adapt_rounds = 0
        while True:
            try:
                status, resp_obj, err_text, headers = await self._responses_once(payload, progress_callback)
            except (*RETRYABLE_EXC, RetryableStreamError) as exc:
                fatal = self._responses_fatal(0, str(exc))
                if fatal is not None:
                    raise fatal from exc
                if attempt < retries:
                    attempt += 1
                    await sleep_before_retry(f"{self.name}-responses {model}", attempt, f"{type(exc).__name__}: {exc}")
                    continue
                raise RuntimeError(f"{self.name} Responses API failed after {attempt} retries: {type(exc).__name__}: {exc}") from exc
            if status == 200:
                break
            if status == 400 and adapt_rounds < 3 and self._adapt_responses_400(payload, err_text):
                adapt_rounds += 1
                continue
            fatal = self._responses_fatal(status, err_text)
            if fatal is not None:
                raise fatal
            if status in RETRYABLE_STATUS and attempt < retries:
                attempt += 1
                await sleep_before_retry(f"{self.name}-responses {model}", attempt, f"HTTP {status}: {err_text[:160]}", headers.get("retry-after"))
                continue
            raise _ResponsesUnavailable(status, err_text)

        text_parts: list[str] = []
        reasoning_items: list[dict[str, Any]] = []
        summaries: list[str] = []
        tcs: list[ToolCall] = []
        for item in resp_obj.get("output") or []:
            itype = item.get("type")
            if itype == "reasoning":
                reasoning_items.append(item)
                for s in item.get("summary") or []:
                    if isinstance(s, dict) and s.get("text"):
                        summaries.append(s["text"])
            elif itype == "message":
                for c in item.get("content") or []:
                    if isinstance(c, dict) and c.get("type") in ("output_text", "text"):
                        text_parts.append(c.get("text") or "")
            elif itype == "function_call":
                try:
                    args = json.loads(item.get("arguments") or "{}")
                except json.JSONDecodeError:
                    args = {}
                tcs.append(
                    ToolCall(
                        name=item.get("name", ""),
                        arguments=args if isinstance(args, dict) else {},
                        call_id=item.get("call_id") or item.get("id") or f"call_{len(tcs)}",
                    )
                )
        usage_in = resp_obj.get("usage") or {}
        raw: dict[str, Any] = {
            "usage": {"input_tokens": usage_in.get("input_tokens", 0), "output_tokens": usage_in.get("output_tokens", 0)},
        }
        if resp_obj.get("status") == "incomplete":
            raw["done_reason"] = "length"
        if summaries:
            raw["message"] = {"thinking": "\n".join(summaries)}
        if reasoning_items and tcs:
            raw["_provider_state"] = {"openai_reasoning": reasoning_items}
        return ChatResponse(content="".join(text_parts).strip(), tool_calls=tcs, model=model, raw=raw)

    # ── Public API ────────────────────────────────────────────────────────

    async def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
        temperature: float | None = None,
        effort: str | None = None,
        progress_callback: Any = None,
    ) -> ChatResponse:
        target = model or self.model
        if self._uses_responses_api(target):
            try:
                return await self._chat_responses(
                    messages, tools=tools, model=target, effort=effort, progress_callback=progress_callback
                )
            except _ResponsesUnavailable as exc:
                if exc.status in (400, 404) and ("responses" in exc.body.lower() or exc.status == 404 or "not supported" in exc.body.lower()):
                    log.warning("Responses API unavailable for %s (%s); using Chat Completions", target, exc.body[:160])
                    self._responses_disabled.add(target)
                else:
                    raise RuntimeError(f"OpenAI Responses API {exc.status}: {exc.body[:400]}") from exc
        return await self._chat_completions(
            messages, tools=tools, model=target, temperature=temperature, effort=effort, progress_callback=progress_callback
        )

    async def chat_stream(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None = None,
        temperature: float | None = None,
    ) -> AsyncIterator[str]:
        target = model or self.model
        payload: dict[str, Any] = {
            "model": target,
            "messages": self._normalize_messages(messages),
            "stream": True,
        }
        if temperature is not None:
            payload["temperature"] = float(temperature)
        retries = max_retries()
        attempt = 0
        adapt_rounds = 0
        while True:
            emitted = False
            try:
                async with self._client.stream("POST", f"{self.base_url}/chat/completions", json=payload) as resp:
                    if resp.status_code != 200:
                        body = (await resp.aread()).decode("utf-8", errors="replace")
                        if resp.status_code == 400 and adapt_rounds < 3 and self._adapt_on_400(payload, body):
                            adapt_rounds += 1
                            continue
                        if resp.status_code in RETRYABLE_STATUS and attempt < retries:
                            attempt += 1
                            await sleep_before_retry(f"{self.name} {target}", attempt, f"HTTP {resp.status_code}", resp.headers.get("retry-after"))
                            continue
                        raise RuntimeError(f"{self.name} API {resp.status_code}: {body[:400]}")
                    async for line in resp.aiter_lines():
                        if not line or not line.startswith("data:"):
                            continue
                        raw = line[5:].strip()
                        if raw == "[DONE]":
                            break
                        try:
                            chunk = json.loads(raw)
                        except json.JSONDecodeError:
                            continue
                        delta = ((chunk.get("choices") or [{}])[0].get("delta") or {}).get("content")
                        if delta:
                            emitted = True
                            yield delta
                    return
            except RETRYABLE_EXC as exc:
                if not emitted and attempt < retries:
                    attempt += 1
                    await sleep_before_retry(f"{self.name} {target}", attempt, f"{type(exc).__name__}: {exc}")
                    continue
                raise

    async def list_models(self) -> list[dict[str, Any]]:
        try:
            r = await self._client.get(f"{self.base_url}/models", timeout=8.0)
            if r.status_code == 200:
                out: list[dict[str, Any]] = []
                for m in r.json().get("data", []):
                    mid = str(m.get("id", "")).strip()
                    if not mid:
                        continue
                    if mid.startswith("models/"):
                        mid = mid[7:]
                    # Filter obvious embedding/tts/whisper non-chat models when listing huge catalogs
                    low = mid.lower()
                    if any(skip in low for skip in ("embedding", "whisper", "tts-", "dall-e", "moderation", "imagen", "veo", "aqa")):
                        continue
                    out.append({"name": mid, "meta": m.get("owned_by") or self.name})
                return out
        except Exception:
            pass
        return []


class _ResponsesUnavailable(RuntimeError):
    def __init__(self, status: int, body: str) -> None:
        super().__init__(f"Responses API {status}: {body[:200]}")
        self.status = status
        self.body = body or ""
