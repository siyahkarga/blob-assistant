"""
Blob Assistant — Ollama LLM Backend.
Supports context control, native tool calling, raw Gemma4 text tool-call recovery,
VRAM-safe image resizing + automatic VLM (`qwen3-vl:8b`) vision fallback, streaming, and embeddings.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import re
from pathlib import Path
from typing import Any, AsyncIterator

import httpx

from config.settings import settings
from core.llm.base import LLMBackend
from core.llm.model_profiles import local_num_predict, local_profile, local_sampling_options
from core.models import ChatResponse, ToolCall

log = logging.getLogger("my_assistant.llm.ollama")


def estimate_text_tokens(text: str) -> int:
    """Rough token estimate (~3.2 chars/token: Turkish + code tokenize worse than English prose)."""
    if not text:
        return 0
    return max(1, int(len(text) / 3.2))


def estimate_messages_tokens(messages: list[dict[str, Any]]) -> int:
    """Estimate prompt tokens of a chat message list, including tool-call arguments and images."""
    total = 0
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        content = m.get("content")
        if isinstance(content, str):
            total += estimate_text_tokens(content)
        elif isinstance(content, list):
            total += estimate_text_tokens(json.dumps(content, ensure_ascii=False))
        for tc in m.get("tool_calls") or []:
            try:
                total += estimate_text_tokens(json.dumps(tc, ensure_ascii=False))
            except Exception:
                total += 50
        total += 800 * len(m.get("images") or [])
        total += 6
    return total


def _strip_private_keys(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop harness-internal keys (prefixed with `_`) before sending messages to Ollama."""
    out: list[dict[str, Any]] = []
    for m in messages or []:
        if isinstance(m, dict) and any(str(k).startswith("_") for k in m):
            out.append({k: v for k, v in m.items() if not str(k).startswith("_")})
        else:
            out.append(m)
    return out


def encode_image_for_ollama(image_path: Path, max_side: int = 1280, quality: int = 85) -> str:
    """
    Convert any image (e.g. 1920x1080 RGBA PNG) to a compact RGB JPEG base64 string so
    Ollama's `clip_encode` NEVER hits CUDA OOM alongside `gemma4:26b`.
    """
    raw_bytes = image_path.read_bytes()
    try:
        from PIL import Image

        with Image.open(io.BytesIO(raw_bytes)) as im:
            rgb = im.convert("RGB")
            rgb.thumbnail((max_side, max_side))
            buf = io.BytesIO()
            rgb.save(buf, format="JPEG", quality=quality, optimize=True)
            return base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        return base64.b64encode(raw_bytes).decode("ascii")


def _parse_gemma_value(raw: str) -> Any:
    s = raw.strip()
    if s.startswith('<|"|>') and s.endswith('<|"|>'):
        return s[5:-5]
    if (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
        try:
            return json.loads(s)
        except Exception:
            return s[1:-1]
    low = s.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if low in ("null", "none"):
        return None
    try:
        return int(s) if "." not in s else float(s)
    except ValueError:
        return s


def _parse_gemma_args(body: str) -> dict[str, Any]:
    """Parse Gemma4 raw argument syntax: `app:<|"|>blender<|"|>, port:9876` or standard JSON."""
    text = body.strip()
    if not text:
        return {}
    # Replace Gemma4 custom string delimiters with JSON strings and try json.loads first
    if text.startswith("{") and text.endswith("}"):
        try:
            obj = json.loads(text)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    inner = text[1:-1].strip() if text.startswith("{") and text.endswith("}") else text
    if not inner:
        return {}

    args: dict[str, Any] = {}
    # Match `key:<|"|>...<|"|>` or `key:"..."` or `key:123`
    pattern = re.compile(
        r'([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(<\|"\|>[\s\S]*?<\|"\|>|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[^,}]+)'
    )
    for m in pattern.finditer(inner):
        args[m.group(1)] = _parse_gemma_value(m.group(2))
    return args


_TC_LEFTOVER = re.compile(
    r"```[ \t]*(?:tool_call|tool_code|python|json)?[ \t]*>?|<\|?/?tool_call\|?>|</?tool_code>|(?<![A-Za-z_<])/?tool_call>",
    re.I,
)
_PY_CALL_FENCE_RE = re.compile(
    r"```[ \t]*(?:tool_code|tool_call)\s*\n([A-Za-z_][A-Za-z0-9_]*)\(\s*\)\s*\n?```",
    re.I,
)


def _scan_json_tool_calls(
    text: str,
    allowed_names: set[str] | None,
    *,
    has_wrapper: bool = False,
) -> tuple[list[ToolCall], list[tuple[int, int]]]:
    """Every JSON tool call object in the text, including zero-arg `{"name": "blender_open"}`."""
    dec = json.JSONDecoder()
    found: list[ToolCall] = []
    spans: list[tuple[int, int]] = []
    i = 0
    while True:
        j = text.find("{", i)
        if j < 0:
            break
        try:
            obj, end = dec.raw_decode(text, j)
        except ValueError:
            i = j + 1
            continue
        if not isinstance(obj, dict):
            i = j + 1
            continue
        name = str(obj.get("name") or obj.get("tool") or obj.get("function") or "").strip()
        has_args_key = any(k in obj for k in ("arguments", "parameters", "args"))
        in_allowed = bool(name and allowed_names is not None and name in allowed_names)
        zero_arg_wrapped = bool(name and allowed_names is None and has_wrapper and set(obj.keys()) <= {"name", "tool", "function"})
        if name and (
            (has_args_key and (allowed_names is None or in_allowed))
            or in_allowed
            or zero_arg_wrapped
        ):
            if has_args_key:
                args = obj.get("arguments", obj.get("parameters", obj.get("args"))) or {}
            else:
                # Some small models flatten arguments at top level: {"name": "load_tools", "groups": ["blender"]}
                args = {k: v for k, v in obj.items() if k not in ("name", "tool", "function")}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except Exception:
                    args = {}
            found.append(ToolCall(name=name, arguments=args if isinstance(args, dict) else {}, call_id=f"text_tc_{len(found)}"))
            spans.append((j, end))
            i = end
        else:
            i = j + 1
    return found, spans


def parse_leaked_tool_calls(content: str, allowed_names: set[str] | None = None) -> tuple[list[ToolCall], str]:
    """
    Recover structured ToolCalls when a model writes its tool call as text instead of using native tool calling:
      - Gemma4: `call:launch_app{app:<|"|>blender<|"|>}<tool_call|><|tool_response>`
      - Qwen3 / the text bridge: `<tool_call>{"name": "write_file", "arguments": {...}}</tool_call>`
      - Zero-arg small-model variants: ```tool_call\n{"name": "blender_open"}\n```, ```tool_code\nblender_open()\n```
    """
    has_wrapper = bool(content and ("tool_call" in content or "tool_code" in content))
    if not content or (
        "call:" not in content
        and not has_wrapper
        and '"arguments"' not in content
        and not (allowed_names and ('"name"' in content or '"tool"' in content))
    ):
        return [], content
    found: list[ToolCall] = []
    cleaned = content

    # 1. JSON tool calls in any wrapper (including zero-arg `{"name": "blender_open"}`)
    if "{" in cleaned and ('"name"' in cleaned or '"tool"' in cleaned or '"function"' in cleaned):
        j_found, spans = _scan_json_tool_calls(cleaned, allowed_names, has_wrapper=has_wrapper)
        if j_found:
            found.extend(j_found)
            for a, b in reversed(spans):
                cleaned = cleaned[:a] + cleaned[b:]
            cleaned = _TC_LEFTOVER.sub("", cleaned)
            cleaned = re.sub(r"```\s*```", "", cleaned).strip()

    # 1b. Zero-arg Python call inside ```tool_code / ```tool_call fences (e.g. `blender_open()`)
    if not found and has_wrapper:
        p_found: list[ToolCall] = []
        for idx, m in enumerate(_PY_CALL_FENCE_RE.finditer(cleaned)):
            name = m.group(1).strip()
            if allowed_names is not None and name not in allowed_names:
                continue
            p_found.append(ToolCall(name=name, arguments={}, call_id=f"py_tc_{idx}"))
        if p_found:
            found.extend(p_found)
            cleaned = _PY_CALL_FENCE_RE.sub("", cleaned).strip()

    # 2. Gemma4 `call:tool_name{...}`
    if "call:" in cleaned:
        pattern = re.compile(r"call:([A-Za-z_][A-Za-z0-9_]*)\s*(\{[\s\S]*?\})(?:<tool_call\|>|<\|tool_response>|\s)*")
        g_found: list[ToolCall] = []
        for idx, m in enumerate(pattern.finditer(cleaned)):
            name = m.group(1).strip()
            if allowed_names is not None and name not in allowed_names:
                continue
            args = _parse_gemma_args(m.group(2))
            g_found.append(ToolCall(name=name, arguments=args, call_id=f"leaked_{idx}"))
        if g_found:
            found.extend(g_found)
            cleaned = pattern.sub("", cleaned)
            cleaned = re.sub(r"<\|?tool_(?:call|response)\|?>", "", cleaned).strip()

    if not found:
        return [], content
    return found, cleaned


# Models that answered "does not support tools" (they get the text tool bridge directly from then on)
_NO_TOOLS_MODELS: set[str] = set()


class OllamaBackend(LLMBackend):
    name = "ollama"

    def __init__(self, base_url: str | None = None, model: str = "gemma4:26b") -> None:
        self.base_url = (base_url or settings.get("llm.ollama_url", "http://127.0.0.1:11434")).rstrip("/")
        self.model = model
        # Read timeout = max silence between streamed chunks. Prompt evaluation of a long context on a
        # partly CPU-offloaded model emits nothing for a while, so local models get a generous limit.
        self._timeout = float(settings.get("llm.ollama_timeout_seconds", 600))
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(self._timeout, connect=10.0))
        self._embed_available: bool | None = None

    async def close(self) -> None:
        await self._client.aclose()

    def _build_payload(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
        temperature: float | None = None,
        stream: bool = False,
        num_ctx_override: int | None = None,
        effort: str | None = None,
        think_override: bool | str | None = None,
    ) -> dict[str, Any]:
        eff = (effort or "medium").strip().lower()
        target_name = model or self.model or ""
        prof = local_profile(target_name)
        base_ctx = int(num_ctx_override or prof["num_ctx"])
        opts: dict[str, Any] = {
            "num_ctx": base_ctx,
            "num_predict": local_num_predict(eff),
        }
        # In Ollama `prompt_tokens + thinking_tokens + output_tokens <= num_ctx`: only think when
        # there is real headroom left, otherwise the model burns it all and returns empty output.
        est_prompt_tok = estimate_messages_tokens(messages) + (len(tools or []) * 160)
        headroom_tok = max(0, base_ctx - est_prompt_tok)
        think_levels = prof.get("think_levels") if isinstance(prof.get("think_levels"), dict) else None
        want_think: bool | str
        if eff == "low":
            want_think = False
        elif headroom_tok < 6000:
            want_think = False
        elif think_levels and prof.get("think") is not False:
            want_think = think_levels.get(eff, True)
        elif eff in ("high", "extra", "max"):
            want_think = True
        else:
            want_think = bool(prof.get("think"))
        if think_override is not None:
            want_think = think_override if isinstance(think_override, str) else bool(think_override)
        opts.update(local_sampling_options(target_name, temperature))
        payload: dict[str, Any] = {
            "model": model or self.model,
            "messages": _strip_private_keys(messages),
            "stream": stream,
            "think": want_think,
            "keep_alive": settings.get("llm.ollama_keep_alive", "5m"),
            "options": opts,
        }
        if tools:
            payload["tools"] = tools
        return payload

    async def _stream_chat_collect(
        self,
        payload: dict[str, Any],
        progress_callback=None,
    ) -> tuple[int, dict[str, Any], str]:
        """
        Execute `/api/chat` with `stream: True` so:
          1. Thinking tokens, content tokens, and tool-call activity stream live to the UI.
          2. Cancelling the asyncio task aborts Ollama generation IMMEDIATELY!
        Returns `(status_code, synthesized_final_json, error_text)`.
        """
        import time as _time

        stream_payload = dict(payload)
        stream_payload["stream"] = True
        thinking_parts: list[str] = []
        content_parts: list[str] = []
        tool_calls_acc: list[dict[str, Any]] = []
        last_meta: dict[str, Any] = {}
        t0 = _time.monotonic()
        last_emit = 0.0
        tok_est = 0

        async with self._client.stream("POST", f"{self.base_url}/api/chat", json=stream_payload) as resp:
            if resp.status_code != 200:
                body = (await resp.aread()).decode("utf-8", errors="replace")
                return resp.status_code, {}, body

            async for line in resp.aiter_lines():
                if not line:
                    continue
                try:
                    chunk = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if chunk.get("error"):
                    return 500, {}, str(chunk.get("error"))
                msg = chunk.get("message") or {}
                th = msg.get("thinking") or ""
                ct = msg.get("content") or ""
                tcs = msg.get("tool_calls") or []
                if th:
                    thinking_parts.append(th)
                    tok_est += 1
                if ct:
                    content_parts.append(ct)
                    tok_est += 1
                if tcs:
                    tool_calls_acc.extend(tcs)
                    tok_est += 4
                if chunk.get("done"):
                    last_meta = chunk

                now = _time.monotonic()
                if progress_callback and (now - last_emit >= 0.28 or tcs):
                    last_emit = now
                    phase = "tool_call" if tcs else ("thinking" if (th or (thinking_parts and not content_parts)) else "generating")
                    th_full = "".join(thinking_parts)
                    ct_full = "".join(content_parts)
                    try:
                        await progress_callback(
                            {
                                "phase": phase,
                                "tokens": tok_est,
                                "elapsed_s": round(now - t0, 1),
                                "thinking": th_full[-900:],
                                "content_preview": ct_full[-400:],
                                "tool_names": [
                                    str((x.get("function") or {}).get("name") or "")
                                    for x in tool_calls_acc
                                    if isinstance(x, dict)
                                ],
                            }
                        )
                    except Exception:
                        pass

        final_data = dict(last_meta)
        final_data["message"] = {
            "role": "assistant",
            "thinking": "".join(thinking_parts),
            "content": "".join(content_parts),
            "tool_calls": tool_calls_acc,
        }
        if "done" not in final_data:
            final_data["done"] = True
        return 200, final_data, ""

    async def describe_image_with_vlm(self, b64_image: str, prompt: str = "") -> str:
        """Fallback dedicated VLM (`qwen3-vl:8b`) when the main LLM hits CUDA OOM on vision."""
        vlm = settings.get("llm.vision_model", "qwen3-vl:8b")
        q = prompt.strip() or "Bu ekran görüntüsünü veya fotoğrafı ayrıntılı şekilde Türkçe açıkla (yazılar, nesneler, uygulama durumu)."
        payload = {
            "model": vlm,
            "stream": False,
            "think": False,
            "keep_alive": "2m",
            "options": {"num_ctx": 4096, "temperature": 0.2},
            "messages": [{"role": "user", "content": q, "images": [b64_image]}],
        }
        r = await self._client.post(f"{self.base_url}/api/chat", json=payload)
        r.raise_for_status()
        data = r.json()
        return (data.get("message", {}).get("content", "") or "").strip()

    async def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
        temperature: float | None = None,
        effort: str | None = None,
        progress_callback=None,
    ) -> ChatResponse:
        target_model = model or self.model
        has_images = any(isinstance(m, dict) and m.get("images") for m in messages)
        allowed_tool_names = (
            {t["function"]["name"] for t in tools if isinstance(t, dict) and "function" in t}
            if tools
            else None
        )

        payload = self._build_payload(
            messages,
            tools=tools,
            model=target_model,
            temperature=temperature,
            stream=bool(progress_callback),
            effort=effort,
        )

        async def _send(p: dict[str, Any]) -> tuple[int, dict[str, Any], str]:
            # Always stream: the read timeout then applies between chunks, not to the whole generation
            return await self._stream_chat_collect(p, progress_callback=progress_callback)

        if tools and target_model in _NO_TOOLS_MODELS:
            # Known to have no native tool calling: go straight to the text bridge below
            status_code, data, err_text = 400, {}, "does not support tools (known)"
        else:
            status_code, data, err_text = await _send(payload)

        # Retry with boolean think if an older Ollama server rejects string think levels (e.g. "low"/"high")
        if (
            status_code != 200
            and isinstance(payload.get("think"), str)
            and ("think" in err_text.lower() or (status_code == 400 and "does not support tools" not in err_text.lower()))
        ):
            log.info("Model %s rejected string think=%r (%s); retrying with think=True", target_model, payload.get("think"), err_text[:120])
            payload["think"] = True
            status_code, data, err_text = await _send(payload)

        # Retry with think=False if a non-thinking model (e.g. gemma3:4b) rejects `think: true`
        if (
            status_code != 200
            and payload.get("think")
            and ("think" in err_text.lower() or (status_code == 400 and "does not support tools" not in err_text.lower()))
        ):
            log.info("Model %s rejected think=%r (%s); retrying with think=False", target_model, payload.get("think"), err_text[:120])
            payload["think"] = False
            status_code, data, err_text = await _send(payload)

        # Smart Overthinking Guard: if a local model burned ALL tokens inside `thinking` and hit
        # `done_reason == "length"` with empty content & zero tool_calls, retry IMMEDIATELY with `think=False`!
        if status_code == 200 and payload.get("think"):
            _m0 = data.get("message") or {}
            _dr0 = str(data.get("done_reason") or "").strip().lower()
            if (
                _dr0 == "length"
                and not (_m0.get("content") or "").strip()
                and not _m0.get("tool_calls")
                and (_m0.get("thinking") or "").strip()
            ):
                log.warning(
                    "Model %s exhausted context/length inside thinking (%d chars, 0 output) — retrying cleanly with think=False",
                    target_model,
                    len(_m0.get("thinking") or ""),
                )
                payload["think"] = False
                status_code, data, err_text = await _send(payload)

        # Retry with prompt-based `<tool_call>` bridge if the model explicitly rejects native Ollama tools (e.g. gemma3:4b)!
        if status_code != 200 and tools and ("does not support tools" in err_text.lower() or status_code == 400):
            if target_model not in _NO_TOOLS_MODELS:
                log.info("Model %s rejected native tools; activating prompt-based <tool_call> bridge", target_model)
            _NO_TOOLS_MODELS.add(target_model)
            payload.pop("tools", None)
            tool_lines = []
            for t in tools[:40]:
                fn = (t.get("function") or {}) if isinstance(t, dict) else {}
                tname = fn.get("name") or ""
                if not tname:
                    continue
                props = (fn.get("parameters") or {}).get("properties") or {}
                pdesc = ", ".join(f"{k}: {v.get('type', 'str')}" for k, v in list(props.items())[:6])
                tdesc = str(fn.get("description") or "")[:120]
                tool_lines.append(f"- {tname}({pdesc}): {tdesc}")
            bridge_sys = (
                "[TOOLS]\n"
                "Answer greetings and simple questions directly, without tools. When the request needs a real action or "
                "live data, call ONE tool by writing exactly this and nothing else:\n"
                '<tool_call>{"name": "tool_name", "arguments": {"arg": "value"}}</tool_call>\n'
                'For a tool with no arguments, pass empty arguments: <tool_call>{"name": "blender_open", "arguments": {}}</tool_call>\n'
                "Then wait for the result. Never invent results.\n"
                "Available tools:\n" + "\n".join(tool_lines)
            )
            # Also flatten any prior `tool` role messages and serialize prior assistant `tool_calls` cleanly
            compat_msgs: list[dict[str, Any]] = []
            for m in payload.get("messages") or []:
                mc = dict(m)
                if mc.get("role") == "tool":
                    mc["role"] = "user"
                    mc["content"] = f"[TOOL RESULT: {mc.pop('name', 'tool')}]\n{mc.get('content', '')}"
                prior_tcs = mc.pop("tool_calls", None)
                if prior_tcs and mc.get("role") == "assistant" and not (mc.get("content") or "").strip():
                    parts = []
                    for ptc in prior_tcs:
                        fn_p = (ptc.get("function") or {}) if isinstance(ptc, dict) else {}
                        pn = fn_p.get("name") or ""
                        pa = fn_p.get("arguments") or {}
                        if isinstance(pa, str):
                            try:
                                pa = json.loads(pa)
                            except Exception:
                                pa = {}
                        if pn:
                            parts.append(f"<tool_call>{json.dumps({'name': pn, 'arguments': pa}, ensure_ascii=False)}</tool_call>")
                    if parts:
                        mc["content"] = "\n".join(parts)
                compat_msgs.append(mc)
            compat_msgs.insert(1 if compat_msgs and compat_msgs[0].get("role") == "system" else 0, {"role": "system", "content": bridge_sys})
            payload["messages"] = compat_msgs
            status_code, data, err_text = await _send(payload)
            if status_code != 200 and payload.get("think") and "think" in err_text.lower():
                payload["think"] = False
                status_code, data, err_text = await _send(payload)

        # Detect silent Ollama vision OOM (HTTP 500 OR HTTP 200 with done=false & empty message!)
        vision_failed = False
        if status_code != 200:
            if has_images:
                log.warning("Ollama vision call failed (%d): %s", status_code, err_text[:240])
                vision_failed = True
            else:
                raise RuntimeError(f"Ollama HTTP {status_code}: {err_text[:300]}")
        else:
            msg_probe = data.get("message", {}) or {}
            if has_images and (
                not data.get("done", True)
                or (
                    not (msg_probe.get("content") or "").strip()
                    and not (msg_probe.get("thinking") or "").strip()
                    and not msg_probe.get("tool_calls")
                )
            ):
                log.warning("Ollama returned incomplete/empty vision response (done=%s); falling back to dedicated VLM", data.get("done"))
                vision_failed = True

        # Automatic Vision Recovery: analyze image via dedicated VLM (`qwen3-vl:8b`), inject description, and retry main LLM cleanly!
        if vision_failed and has_images:
            last_img_b64 = ""
            user_prompt_for_vlm = ""
            cleaned_msgs: list[dict[str, Any]] = []
            for m in messages:
                m_copy = dict(m)
                imgs = m_copy.pop("images", None)
                if imgs:
                    last_img_b64 = imgs[-1]
                    user_prompt_for_vlm = str(m_copy.get("content", ""))
                cleaned_msgs.append(m_copy)
            try:
                vlm_desc = await self.describe_image_with_vlm(last_img_b64, user_prompt_for_vlm)
                if vlm_desc:
                    log.info("Dedicated VLM (%s) analyzed image (%d chars)", settings.get("llm.vision_model"), len(vlm_desc))
                    for m in reversed(cleaned_msgs):
                        if m.get("role") == "user":
                            m["content"] = f"{m.get('content', '')}\n\n[GÖRSEL ANALİZİ ({settings.get('llm.vision_model')}):\n{vlm_desc}]"
                            break
                    retry_payload = self._build_payload(
                        cleaned_msgs,
                        tools=tools,
                        model=target_model,
                        temperature=temperature,
                        stream=bool(progress_callback),
                        effort=effort,
                        think_override=payload.get("think"),
                    )
                    st2, d2, e2 = await _send(retry_payload)
                    if st2 != 200:
                        raise RuntimeError(f"Ollama retry HTTP {st2}: {e2[:250]}")
                    data = d2
            except Exception as exc:
                log.error("Dedicated VLM fallback also failed: %s", exc)
                return ChatResponse(
                    content=f"❌ Görsel işlenirken GPU bellek hatası oluştu: {exc}",
                    tool_calls=[],
                    model=target_model,
                    raw=data,
                )

        # Expose Ollama's real token counts in the same shape as remote APIs (`usage`)
        if isinstance(data, dict) and "usage" not in data and (data.get("prompt_eval_count") or data.get("eval_count")):
            data["usage"] = {
                "input_tokens": int(data.get("prompt_eval_count") or 0),
                "output_tokens": int(data.get("eval_count") or 0),
            }

        msg = data.get("message", {}) or {}
        content = msg.get("content", "") or ""
        tcs: list[ToolCall] = []
        for idx, raw_tc in enumerate(msg.get("tool_calls") or []):
            fn = raw_tc.get("function", {})
            args = fn.get("arguments", {})
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {}
            tcs.append(
                ToolCall(
                    name=fn.get("name", ""),
                    arguments=args if isinstance(args, dict) else {},
                    call_id=raw_tc.get("id", f"call_{idx}"),
                )
            )

        # Recover tool calls written as text (Gemma4 `call:tool{...}`, `<tool_call>{...}</tool_call>`, zero-arg JSON, variants)
        if not tcs and content and (
            "call:" in content
            or "tool_call" in content
            or '"arguments"' in content
            or "tool_code" in content
            or (allowed_tool_names and ('"name"' in content or '"tool"' in content))
        ):
            recovered, cleaned_content = parse_leaked_tool_calls(content, allowed_tool_names)
            if recovered:
                log.info("Recovered %d leaked text tool call(s): %s", len(recovered), [tc.name for tc in recovered])
                tcs = recovered
                content = cleaned_content

        return ChatResponse(content=content, tool_calls=tcs, model=target_model, raw=data)

    async def chat_stream(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None = None,
        temperature: float | None = None,
        effort: str | None = None,
    ) -> AsyncIterator[str]:
        payload = self._build_payload(
            messages, tools=None, model=model, temperature=temperature, stream=True, effort=effort
        )
        async with self._client.stream("POST", f"{self.base_url}/api/chat", json=payload) as resp:
            if resp.status_code != 200 and payload.get("think"):
                payload["think"] = False
            else:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line:
                        continue
                    try:
                        chunk = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    delta = chunk.get("message", {}).get("content", "")
                    if delta:
                        yield delta
                return
        async with self._client.stream("POST", f"{self.base_url}/api/chat", json=payload) as resp2:
            resp2.raise_for_status()
            async for line in resp2.aiter_lines():
                if not line:
                    continue
                try:
                    chunk = json.loads(line)
                except json.JSONDecodeError:
                    continue
                delta = chunk.get("message", {}).get("content", "")
                if delta:
                    yield delta

    async def embed(self, text: str, model: str | None = None) -> list[float] | None:
        if self._embed_available is False:
            return None
        emb_model = model or settings.get("llm.embedding_model", "")
        if not emb_model:
            return None
        try:
            r = await self._client.post(
                f"{self.base_url}/api/embed",
                json={"model": emb_model, "input": text[:4000]},
                timeout=15.0,
            )
            if r.status_code == 200:
                self._embed_available = True
                embs = r.json().get("embeddings") or []
                if embs and isinstance(embs[0], list):
                    return embs[0]
            elif r.status_code == 404:
                self._embed_available = False
        except Exception:
            pass
        return None

    async def list_models(self) -> list[dict[str, Any]]:
        try:
            r = await self._client.get(f"{self.base_url}/api/tags", timeout=5.0)
            if r.status_code == 200:
                out = []
                for m in r.json().get("models", []):
                    out.append(
                        {
                            "name": m.get("name", ""),
                            "size_gb": round((m.get("size", 0) or 0) / 1e9, 2),
                            "parameter_size": m.get("details", {}).get("parameter_size", ""),
                            "quantization": m.get("details", {}).get("quantization_level", ""),
                            "family": m.get("details", {}).get("family", ""),
                        }
                    )
                return out
        except Exception as exc:
            log.warning("Could not list Ollama models: %s", exc)
        return []
