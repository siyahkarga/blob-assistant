"""
Blob Assistant — Per-model runtime profiles.

Single place that answers, for any (backend, model):
  - How big is the context window we actually use?
  - Which sampling parameters should be sent (or should the model's own Modelfile defaults win)?
  - Should local "thinking" be on by default?
  - How many output tokens may a remote model produce?

Every value can be overridden from config:
  llm.ollama_context_length          global default num_ctx for unknown local models
  llm.ollama_model_overrides         {"<substring>": {"num_ctx": 65536, "think": true}}
  llm.ollama_sampling                "model" (default: keep Modelfile sampling) | "persona"
  llm.ollama_think                   "auto" (profile default) | true | false
  llm.remote_context_windows         {"<substring>": 200000}
"""

from __future__ import annotations

from typing import Any

from config.settings import settings

# Local (Ollama) model families. First match wins, so keep specific names first.
# num_ctx values were chosen for a 24 GB GPU; gemma4 uses sliding-window attention so its
# KV cache stays small (measured: 16k → 64k changes the CPU/GPU split by only ~2%).
_LOCAL_FAMILIES: list[tuple[tuple[str, ...], dict[str, Any]]] = [
    (("gemma4",), {"family": "gemma", "num_ctx": 65536, "think": True}),
    (("gemma3", "gemma2", "gemma"), {"family": "gemma", "num_ctx": 32768, "think": False}),
    (("qwen4",), {
        "family": "qwen4",
        "num_ctx": 32768,
        "think": True,
        "think_levels": {"low": False, "medium": "low", "high": "high", "extra": "xhigh", "max": "xhigh"},
    }),
    (("inkling",), {"family": "inkling", "num_ctx": 32768, "think": True}),
    (("qwen3.8", "qwen3.5", "qwen35", "qwen3:", "qwen3-"), {"family": "qwen3", "num_ctx": 32768, "think": True, "min_temperature": 0.6}),
    (("qwen2.5",), {"family": "qwen2", "num_ctx": 32768, "think": False}),
    (("llama3", "llama-3"), {"family": "llama", "num_ctx": 32768, "think": False}),
    (("mistral", "devstral", "magistral"), {"family": "mistral", "num_ctx": 32768, "think": False}),
    (("deepseek",), {"family": "deepseek", "num_ctx": 32768, "think": True}),
    (("gpt-oss",), {"family": "gpt-oss", "num_ctx": 32768, "think": True}),
]

# Output-token budget for local generations per effort level.
_LOCAL_NUM_PREDICT = {"low": 4096, "medium": 12288, "high": 24576, "extra": 24576, "max": 24576}


def _int_setting(key: str, default: int) -> int:
    try:
        return int(settings.get(key, default))
    except (TypeError, ValueError):
        return default


def local_profile(model: str | None) -> dict[str, Any]:
    """Return the effective runtime profile for a local Ollama model."""
    name = (model or "").lower()
    prof: dict[str, Any] = {"family": "generic", "num_ctx": 0, "think": False}
    for keys, fam in _LOCAL_FAMILIES:
        if any(k in name for k in keys):
            prof.update(fam)
            break
    global_ctx = _int_setting("llm.ollama_context_length", 32768)
    if not prof.get("num_ctx"):
        prof["num_ctx"] = global_ctx

    overrides = settings.get("llm.ollama_model_overrides", {}) or {}
    if isinstance(overrides, dict):
        for key, ov in overrides.items():
            if key and str(key).lower() in name and isinstance(ov, dict):
                prof.update(ov)

    think_cfg = settings.get("llm.ollama_think", "auto")
    if isinstance(think_cfg, bool):
        prof["think"] = think_cfg
    elif str(think_cfg).strip().lower() in ("true", "on", "yes", "1"):
        prof["think"] = True
    elif str(think_cfg).strip().lower() in ("false", "off", "no", "0"):
        prof["think"] = False

    prof["num_ctx"] = max(2048, int(prof["num_ctx"]))
    return prof


def local_num_predict(effort: str | None) -> int:
    return _LOCAL_NUM_PREDICT.get((effort or "medium").strip().lower(), _LOCAL_NUM_PREDICT["medium"])


def local_sampling_options(model: str | None, requested_temperature: float | None) -> dict[str, Any]:
    """
    Sampling options to send to Ollama.

    Default policy ("model"): send nothing, so the model's own tuned Modelfile values apply
    (gemma4: temperature 1.0 / top_k 64 / top_p 0.95; qwen3.x: 1.0 / 20 / 0.95). Forcing a
    greedy 0.2 on these models makes them loop on the same broken call.
    Policy "persona": send the persona temperature (with the qwen3 low-temperature clamp).
    """
    policy = str(settings.get("llm.ollama_sampling", "model") or "model").strip().lower()
    if policy != "persona" or requested_temperature is None:
        return {}
    prof = local_profile(model)
    t_val = float(requested_temperature)
    opts: dict[str, Any] = {}
    min_t = prof.get("min_temperature")
    if min_t is not None and t_val < float(min_t):
        t_val = 0.65
        opts["top_p"] = 0.9
        opts["top_k"] = 20
    opts["temperature"] = t_val
    return opts


# Remote context windows (tokens). Substring match on the lowercase model id; first match wins.
_REMOTE_WINDOWS: list[tuple[tuple[str, ...], int]] = [
    (("gemini",), 1_000_000),
    (("gpt-4.1",), 1_000_000),
    (("gpt-5",), 400_000),
    (("o3", "o4"), 200_000),
    (("gpt-4o",), 128_000),
    (("claude", "opus", "sonnet", "haiku", "fable"), 200_000),
    (("grok-4",), 256_000),
    (("grok",), 131_072),
    (("codestral",), 256_000),
    (("deepseek",), 128_000),
    (("qwen3-coder",), 256_000),
    (("llama-4", "llama4"), 128_000),
]


def remote_context_window(backend: str | None, model: str | None) -> int:
    low = (model or "").lower()
    overrides = settings.get("llm.remote_context_windows", {}) or {}
    if isinstance(overrides, dict):
        for key, val in overrides.items():
            if key and str(key).lower() in low:
                try:
                    return int(val)
                except (TypeError, ValueError):
                    pass
    for keys, window in _REMOTE_WINDOWS:
        if any(k in low for k in keys):
            return window
    if (backend or "").lower() == "anthropic":
        return 200_000
    return 128_000


def context_window_for(backend: str | None, model: str | None) -> int:
    """Context window (tokens) actually available for this (backend, model)."""
    bk = (backend or "ollama").strip().lower()
    if bk == "ollama":
        return int(local_profile(model)["num_ctx"])
    if bk in ("openai_compat", "llamacpp", "llama.cpp", "vllm", "local"):
        return _int_setting("llm.openai_compat_context_length", 32768)
    return remote_context_window(bk, model)


def is_local_backend(backend: str | None) -> bool:
    return (backend or "ollama").strip().lower() == "ollama"


def anthropic_max_output_tokens(model: str | None) -> int:
    """Best-known output-token ceiling for a Claude model (the API error path corrects unknown ones)."""
    low = (model or "").lower()
    if "3-5-haiku" in low or "3-haiku" in low:
        return 8192
    if "3-5-sonnet" in low:
        return 8192
    if "opus-4-0" in low or "opus-4-1" in low or "opus-4-2" in low or low.startswith("claude-opus-4-2025"):
        return 32000
    return 64000


def tool_output_budget_chars(backend: str | None, model: str | None) -> int:
    """
    Max characters a single tool result may occupy in the model context.
    Tools paginate/trim themselves to this budget and say so explicitly — never a silent cut.
    """
    if is_local_backend(backend):
        ctx_tokens = context_window_for(backend, model)
        # ~15% of the window per result, ~3.5 chars/token, clamped to a sane range
        return max(4000, min(16000, int(ctx_tokens * 0.15 * 3.5)))
    return 30000
