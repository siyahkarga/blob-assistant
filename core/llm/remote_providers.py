"""
Blob Assistant — Multi-Provider Remote LLM Registry, Model Ranking/Formatting,
Per-Provider Effort Profiles & Native Anthropic Backend.

All API keys are encrypted at rest via `memory.crypto.FieldCipher` (Fernet AES+HMAC)
and NEVER exposed in plaintext to the frontend or logs.
"""

from __future__ import annotations

import json
import logging
import re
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
from core.llm.model_profiles import anthropic_max_output_tokens
from core.models import ChatResponse, ToolCall
from core.version import __version__

log = logging.getLogger("my_assistant.llm.remote")

# Lets Claude 5.x drop thinking blocks whose conversation prefix changed instead of rejecting the request
THINKING_BINDING_BETA = "thinking-binding-controls-2026-08-01"


# Per-provider Effort level definitions (matched to each provider's actual capabilities)
LOCAL_EFFORT_LEVELS: list[dict[str, Any]] = [
    {"id": "low", "label": "Low", "desc": "Fastest response, minimal thinking"},
    {"id": "medium", "label": "Medium", "recommended": True, "desc": "Balanced speed and reasoning"},
    {"id": "high", "label": "High", "desc": "Deep local thinking & more tool steps"},
]

ANTHROPIC_EFFORT_LEVELS: list[dict[str, Any]] = [
    {"id": "low", "label": "Low", "desc": "Fast answers, no extended thinking"},
    {"id": "medium", "label": "Medium", "recommended": True, "desc": "Balanced thinking (4K token budget)"},
    {"id": "high", "label": "High", "desc": "Thorough extended thinking (12K budget)"},
    {"id": "extra", "label": "Extra", "desc": "Very deep analysis (24K budget)"},
    {"id": "max", "label": "Max", "warn": "8×+ usage", "desc": "Maximum thinking budget (48K tokens)"},
]

OPENAI_EFFORT_LEVELS: list[dict[str, Any]] = [
    {"id": "low", "label": "Low", "desc": "Quickest reasoning"},
    {"id": "medium", "label": "Medium", "recommended": True, "desc": "Balanced reasoning"},
    {"id": "high", "label": "High", "desc": "Deep multi-step reasoning"},
    {"id": "extra", "label": "Extra", "desc": "Maximum reasoning effort"},
]

STANDARD_CLOUD_EFFORT_LEVELS: list[dict[str, Any]] = [
    {"id": "low", "label": "Low", "desc": "Fast & concise"},
    {"id": "medium", "label": "Medium", "recommended": True, "desc": "Balanced speed & depth"},
    {"id": "high", "label": "High", "desc": "Deep reasoning & verification"},
    {"id": "max", "label": "Max", "desc": "Maximum depth & step budget"},
]


# Curated catalog of remote providers (plus custom OpenAI-compatible endpoint)
REMOTE_PROVIDERS: list[dict[str, Any]] = [
    # Subscription sign-in (core/subscriptions): no API key, the user signs in with their plan.
    {
        "id": "chatgpt",
        "name": "ChatGPT (your plan)",
        "protocol": "openai_responses",
        "auth": "subscription",
        "subscription": "ChatGPT Go / Plus / Pro / Business",
        "base_url": "https://api.openai.com/v1",
        "docs_hint": "Sign in with ChatGPT",
        "effort_levels": OPENAI_EFFORT_LEVELS,
        "default_models": [
            {"name": "gpt-6.2-sol", "label": "GPT-6.2 Sol", "tier": "Flagship"},
            {"name": "gpt-6.1-sol", "label": "GPT-6.1 Sol", "tier": "Balanced"},
        ],
    },
    {
        "id": "anthropic",
        "name": "Anthropic Claude",
        "protocol": "anthropic",
        "base_url": "https://api.anthropic.com/v1",
        "env_var": "ANTHROPIC_API_KEY",
        "key_placeholder": "sk-ant-...",
        "docs_hint": "console.anthropic.com/settings/keys",
        "key_guide": [
            "Claude Pro/Max subscriptions cannot be used by other apps; Claude in Blob Assistant needs an API key (billed per use, separate from Pro/Max).",
            "Open the [Claude Console](https://console.anthropic.com/) and sign in (or create an account).",
            "Add credit under Settings → Billing (API usage is prepaid).",
            "Go to Settings → [API keys](https://console.anthropic.com/settings/keys) and click “Create key”.",
            "Name it (e.g. Blob Assistant), copy the key that starts with sk-ant- — it is shown only once.",
            "Paste it here and click Save. The key is stored encrypted on this computer only.",
        ],
        "effort_levels": ANTHROPIC_EFFORT_LEVELS,
        "default_models": [
            {"name": "claude-opus-4-20250514", "label": "Opus 4", "tier": "Flagship"},
            {"name": "claude-sonnet-4-20250514", "label": "Sonnet 4", "tier": "Balanced"},
            {"name": "claude-3-7-sonnet-20250219", "label": "Sonnet 3.7", "tier": "Thinking"},
            {"name": "claude-3-5-haiku-20241022", "label": "Haiku 3.5", "tier": "Fast"},
        ],
    },
    {
        "id": "gemini",
        "name": "Google Gemini",
        "protocol": "openai_compat",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "env_var": "GEMINI_API_KEY",
        "key_placeholder": "AIzaSy...",
        "docs_hint": "aistudio.google.com/apikey",
        "key_guide": [
            "Google AI Pro/Ultra plans cannot be used in Blob Assistant yet (Google allows only a few partner apps); use a Gemini API key.",
            "Open [Google AI Studio → API keys](https://aistudio.google.com/apikey) and sign in with your Google account.",
            "Click “Create API key”, pick or create a project, and copy the key (starts with AIza).",
            "Paste it here and click Save. Free-tier keys have low limits; add billing in AI Studio for more.",
        ],
        "effort_levels": STANDARD_CLOUD_EFFORT_LEVELS,
        "default_models": [
            {"name": "gemini-2.5-pro", "label": "Gemini 2.5 Pro", "tier": "Flagship"},
            {"name": "gemini-2.5-flash", "label": "Gemini 2.5 Flash", "tier": "Balanced"},
            {"name": "gemini-2.5-flash-lite", "label": "Gemini 2.5 Flash Lite", "tier": "Fast"},
            {"name": "gemini-2.0-flash", "label": "Gemini 2.0 Flash", "tier": "Fast"},
        ],
    },
    {
        "id": "openai",
        "name": "OpenAI",
        "protocol": "openai_compat",
        "base_url": "https://api.openai.com/v1",
        "env_var": "OPENAI_API_KEY",
        "key_placeholder": "sk-proj-...",
        "docs_hint": "platform.openai.com/api-keys",
        "key_guide": [
            "Have ChatGPT Go/Plus/Pro/Business? Use “ChatGPT (your plan)” above instead — no API key needed.",
            "Otherwise open the [OpenAI Platform → API keys](https://platform.openai.com/api-keys) and sign in.",
            "Add credit under Settings → Billing, then click “Create new secret key” and copy it (starts with sk-).",
            "Paste it here and click Save.",
        ],
        "effort_levels": OPENAI_EFFORT_LEVELS,
        "default_models": [
            {"name": "o3", "label": "o3", "tier": "Reasoning"},
            {"name": "gpt-4.1", "label": "GPT-4.1", "tier": "Flagship"},
            {"name": "o4-mini", "label": "o4 Mini", "tier": "Fast Reasoning"},
            {"name": "gpt-4.1-mini", "label": "GPT-4.1 Mini", "tier": "Fast"},
            {"name": "gpt-4o", "label": "GPT-4o", "tier": "Multimodal"},
        ],
    },
    {
        "id": "openrouter",
        "name": "OpenRouter",
        "protocol": "openai_compat",
        "base_url": "https://openrouter.ai/api/v1",
        "env_var": "OPENROUTER_API_KEY",
        "key_placeholder": "sk-or-v1-...",
        "docs_hint": "openrouter.ai/keys",
        "extra_headers": {"HTTP-Referer": "https://blobidea.com", "X-Title": "Blob Assistant"},
        "effort_levels": STANDARD_CLOUD_EFFORT_LEVELS,
        "default_models": [
            {"name": "anthropic/claude-opus-4", "label": "Claude Opus 4", "tier": "Flagship"},
            {"name": "google/gemini-2.5-pro", "label": "Gemini 2.5 Pro", "tier": "Flagship"},
            {"name": "openai/gpt-4.1", "label": "GPT-4.1", "tier": "Flagship"},
            {"name": "deepseek/deepseek-r1", "label": "DeepSeek R1", "tier": "Reasoning"},
            {"name": "qwen/qwen3-235b-a22b", "label": "Qwen 3 235B", "tier": "Open"},
        ],
    },
    {
        "id": "deepseek",
        "name": "DeepSeek",
        "protocol": "openai_compat",
        "base_url": "https://api.deepseek.com/v1",
        "env_var": "DEEPSEEK_API_KEY",
        "key_placeholder": "sk-...",
        "docs_hint": "platform.deepseek.com",
        "effort_levels": STANDARD_CLOUD_EFFORT_LEVELS,
        "default_models": [
            {"name": "deepseek-reasoner", "label": "DeepSeek R1", "tier": "Reasoning"},
            {"name": "deepseek-chat", "label": "DeepSeek V3", "tier": "Balanced"},
        ],
    },
    {
        "id": "xai",
        "name": "xAI Grok",
        "protocol": "openai_compat",
        "base_url": "https://api.x.ai/v1",
        "env_var": "XAI_API_KEY",
        "key_placeholder": "xai-...",
        "docs_hint": "console.x.ai",
        "effort_levels": STANDARD_CLOUD_EFFORT_LEVELS,
        "default_models": [
            {"name": "grok-3", "label": "Grok 3", "tier": "Flagship"},
            {"name": "grok-3-mini", "label": "Grok 3 Mini", "tier": "Fast Reasoning"},
            {"name": "grok-2-vision-1212", "label": "Grok 2 Vision", "tier": "Vision"},
        ],
    },
    {
        "id": "groq",
        "name": "Groq",
        "protocol": "openai_compat",
        "base_url": "https://api.groq.com/openai/v1",
        "env_var": "GROQ_API_KEY",
        "key_placeholder": "gsk_...",
        "docs_hint": "console.groq.com/keys",
        "effort_levels": LOCAL_EFFORT_LEVELS,
        "default_models": [
            {"name": "llama-3.3-70b-versatile", "label": "Llama 3.3 70B", "tier": "Fast LPU"},
            {"name": "qwen-qwq-32b", "label": "Qwen QwQ 32B", "tier": "Reasoning"},
            {"name": "meta-llama/llama-4-scout-17b-16e-instruct", "label": "Llama 4 Scout", "tier": "Vision"},
        ],
    },
    {
        "id": "mistral",
        "name": "Mistral AI",
        "protocol": "openai_compat",
        "base_url": "https://api.mistral.ai/v1",
        "env_var": "MISTRAL_API_KEY",
        "key_placeholder": "...",
        "docs_hint": "console.mistral.ai/api-keys",
        "effort_levels": STANDARD_CLOUD_EFFORT_LEVELS,
        "default_models": [
            {"name": "mistral-large-latest", "label": "Mistral Large", "tier": "Flagship"},
            {"name": "codestral-latest", "label": "Codestral", "tier": "Coding"},
            {"name": "pixtral-large-latest", "label": "Pixtral Large", "tier": "Vision"},
        ],
    },
    {
        "id": "kimi_code",
        "name": "Kimi Code (plan key)",
        "protocol": "openai_compat",
        "base_url": "https://api.kimi.ai/coding/v1",
        "env_var": "KIMI_CODE_API_KEY",
        "key_placeholder": "Kimi Code API key",
        "docs_hint": "kimi.com/code → Console → API Keys",
        "effort_levels": STANDARD_CLOUD_EFFORT_LEVELS,
        "key_guide": [
            "Kimi Code members can use their plan in other tools with a Kimi Code API key (this is Kimi's official way).",
            "Open [Kimi Code](https://www.kimi.com/code/) and sign in with the account that has the membership.",
            "Open the Console → API Keys and create a key; copy it.",
            "Paste it here and click Save. Blob Assistant identifies itself honestly to Kimi (no client spoofing).",
            "Kimi Code is for personal, interactive use: do not run scripted batch jobs with it.",
            "Mainland China accounts: use “Custom OpenAI API” with https://api.kimi.com/coding/v1 instead.",
        ],
        "default_models": [
            {"name": "kimi-for-coding", "label": "Kimi for Coding", "tier": "Flagship"},
            {"name": "kimi-for-coding-highspeed", "label": "Kimi for Coding (high speed)", "tier": "Fast"},
        ],
    },
    {
        "id": "custom",
        "name": "Custom OpenAI API",
        "protocol": "openai_compat",
        "base_url": "",
        "env_var": "CUSTOM_LLM_API_KEY",
        "key_placeholder": "sk-... (optional for local)",
        "docs_hint": "Any OpenAI-compatible /v1 endpoint",
        "needs_base_url": True,
        "effort_levels": STANDARD_CLOUD_EFFORT_LEVELS,
        "default_models": [],
    },
]

REMOTE_PROVIDER_MAP: dict[str, dict[str, Any]] = {p["id"]: p for p in REMOTE_PROVIDERS}


def detect_image_media_type(b64_data: str) -> str:
    """Detect real image MIME type from base64 magic header so Anthropic/OpenAI never 400 on JPEG vs PNG."""
    s = (b64_data or "").strip()
    if s.startswith("/9j/"):
        return "image/jpeg"
    if s.startswith("iVBOR"):
        return "image/png"
    if s.startswith("R0lGO"):
        return "image/gif"
    if s.startswith("UklGR"):
        return "image/webp"
    return "image/jpeg"


def mask_api_key(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    if len(s) <= 8:
        return "•" * len(s)
    return f"{s[:4]}…{s[-4:]}"


# ── Clean Human Model Naming & Strongest-First Ranking ─────────

_DATE_SUFFIX_RE = re.compile(r"(?:[-_](?:20\d{6}|20\d{2}-\d{2}-\d{2}|\d{4}))+$")


def _extract_date_int(model_id: str) -> int:
    m = re.search(r"(20\d{2})[-_]?(\d{2})[-_]?(\d{2})", model_id)
    if m:
        return int(m.group(1) + m.group(2) + m.group(3))
    return 99999999  # clean un-dated alias is treated as newest!


def _format_anthropic_model(mid: str, raw_display: str = "") -> tuple[str, str, tuple]:
    """
    Turn raw Anthropic IDs like `claude-fable-5-2`, `claude-opus-5-5`, `claude-sonnet-4-20250514`,
    `claude-3-7-sonnet-20250219` into clean human names (`Fable 5.2`, `Opus 5.5`, `Sonnet 4`, `Sonnet 3.7`)
    and compute a strongest-first sort key matching Claude's hierarchy:
      Generation (major) desc -> Tier (Fable > Opus > Sonnet > Haiku) desc -> Minor version desc -> Newest date.
    """
    low = mid.lower().strip()
    date_score = _extract_date_int(low)
    base = re.sub(r"^claude[-_]", "", low)
    base = _DATE_SUFFIX_RE.sub("", base)
    base = re.sub(r"[-_](?:latest|preview|beta)$", "", base)

    # Detect family
    tier_map = {"fable": (40, "Flagship"), "opus": (30, "Flagship"), "sonnet": (20, "Balanced"), "haiku": (10, "Fast")}
    family = ""
    for f in ("fable", "opus", "sonnet", "haiku"):
        if f in base:
            family = f
            break

    # Extract version numbers (`5-2` -> (5, 2), `4` -> (4, 0), `3-7` -> (3, 7))
    ver_nums = [int(n) for n in re.findall(r"(?<![0-9])\d{1,2}(?![0-9])", base)][:2]
    major = ver_nums[0] if len(ver_nums) >= 1 else 0
    minor = ver_nums[1] if len(ver_nums) >= 2 else 0
    ver_str = f"{major}.{minor}" if (major and minor) else (str(major) if major else "")

    if family:
        label = f"{family.capitalize()} {ver_str}".strip()
        tier_rank, tier_badge = tier_map[family]
    elif raw_display:
        label = re.sub(r"^Claude\s+", "", raw_display).strip()
        label = re.sub(r"\s*\(20\d{2}[^)]*\)\s*$", "", label).strip()
        tier_rank, tier_badge = (15, "Claude")
    else:
        label = base.replace("-", " ").title()
        tier_rank, tier_badge = (5, "Claude")

    # Sort key: strongest & newest first!
    # E.g. Fable 5.2 > Fable 5.1 > Fable 5 > Opus 5.5 > Opus 5 > Sonnet 5.5 > Sonnet 5 > Haiku 5.5 > Opus 4.8 ...
    sort_key = (major, tier_rank, minor, date_score, mid)
    return label, tier_badge, sort_key


def _format_gemini_model(mid: str) -> tuple[str, str, tuple]:
    low = mid.lower().strip()
    date_score = _extract_date_int(low)
    base = _DATE_SUFFIX_RE.sub("", low)
    base = re.sub(r"[-_](?:latest|exp|experimental|preview(?:-\d{2}-\d{2})?|00\d)$", "", base)

    m_ver = re.search(r"gemini[-_](\d+(?:\.\d+)?)", base)
    ver_f = float(m_ver.group(1)) if m_ver else 0.0
    major = int(ver_f)
    minor = int(round((ver_f - major) * 10))

    if "ultra" in base:
        tier_rank, tier_name, badge = 40, "Ultra", "Flagship"
    elif "pro" in base:
        tier_rank, tier_name, badge = 30, "Pro", "Flagship"
    elif "flash-lite" in base or "lite" in base:
        tier_rank, tier_name, badge = 10, "Flash Lite", "Fast"
    elif "flash" in base:
        tier_rank, tier_name, badge = 20, "Flash", "Balanced"
    else:
        tier_rank, tier_name, badge = 5, "", "Gemini"

    if ver_f > 0:
        ver_s = f"{major}.{minor}" if minor else str(major)
        label = f"Gemini {ver_s} {tier_name}".strip()
    else:
        label = base.replace("-", " ").title()
    if "thinking" in low:
        label += " Thinking"
        tier_rank += 2
    return label, badge, (major, minor, tier_rank, date_score, mid)


def _format_openai_model(mid: str) -> tuple[str, str, tuple]:
    low = mid.lower().strip()
    date_score = _extract_date_int(low)
    base = _DATE_SUFFIX_RE.sub("", low)
    base = re.sub(r"[-_](?:preview|latest)$", "", base)

    # Rank: GPT-5 / o3-pro > o3 > o4-mini > GPT-4.5 > GPT-4.1 > GPT-4o > Mini/Nano
    score_major = 0
    score_minor = 0
    tier_rank = 10
    badge = "OpenAI"

    m_gpt = re.match(r"gpt-(\d+)(?:\.(\d+))?(.*)", base)
    m_o = re.match(r"o(\d+)(.*)", base)
    if m_gpt:
        score_major = int(m_gpt.group(1)) * 10
        score_minor = int(m_gpt.group(2) or 0)
        rest = m_gpt.group(3) or ""
        if "pro" in rest:
            tier_rank, badge = 45, "Flagship"
        elif "nano" in rest:
            tier_rank, badge = 5, "Ultra-fast"
        elif "mini" in rest:
            tier_rank, badge = 15, "Fast"
        elif rest.startswith("o"):
            tier_rank, badge = 25, "Multimodal"
        else:
            tier_rank, badge = 35, "Flagship"
        ver_s = f"{m_gpt.group(1)}.{m_gpt.group(2)}" if m_gpt.group(2) else m_gpt.group(1)
        rest_clean = rest.lstrip("-")
        if rest_clean == "o":
            label = f"GPT-{ver_s}o"
        elif rest_clean.startswith("o-"):
            label = f"GPT-{ver_s}o " + rest_clean[2:].replace("-", " ").title()
        elif rest_clean:
            label = f"GPT-{ver_s} " + rest_clean.replace("-", " ").title()
        else:
            label = f"GPT-{ver_s}"
    elif m_o:
        onum = int(m_o.group(1))
        rest = (m_o.group(2) or "").lstrip("-")
        score_major = 45 + onum  # o3/o4 sit alongside GPT-4.5/5
        if "pro" in rest:
            tier_rank, badge = 48, "Deep Reasoning"
        elif "mini" in rest:
            tier_rank, badge = 22, "Fast Reasoning"
        else:
            tier_rank, badge = 38, "Reasoning"
        label = f"o{onum}" + (f" {rest.replace('-', ' ').title()}" if rest else "")
    else:
        label = base.replace("-", " ").title()

    return label, badge, (score_major, score_minor, tier_rank, date_score, mid)


def _format_generic_model(provider_id: str, mid: str, raw_meta: str = "") -> tuple[str, str, tuple]:
    low = mid.lower().strip()
    date_score = _extract_date_int(low)
    short = mid.split("/")[-1] if "/" in mid else mid
    base = _DATE_SUFFIX_RE.sub("", short)
    base = re.sub(r"[-_](?:latest|instruct|versatile)$", "", base, flags=re.I)

    # Extract parameter count (e.g., 235b, 70b, 32b) or version numbers for strongest-first sorting
    m_b = re.search(r"(\d+)b\b", low)
    size_b = int(m_b.group(1)) if m_b else 0
    tier_rank = 10
    badge = provider_id.capitalize()
    if any(k in low for k in ("reasoner", "r1", "qwq", "thinking", "pro", "large", "opus", "fable")):
        tier_rank, badge = 35, "Flagship"
    elif any(k in low for k in ("sonnet", "v3", "chat", "codestral", "grok-3")):
        tier_rank, badge = 25, "Balanced"
    elif any(k in low for k in ("mini", "lite", "small", "haiku", "flash")):
        tier_rank, badge = 12, "Fast"

    # Special clean names
    if provider_id == "deepseek":
        if "reasoner" in low:
            label = "DeepSeek R1"
        elif "chat" in low:
            label = "DeepSeek V3"
        else:
            label = base.replace("-", " ").title()
    else:
        label = re.sub(r"\b(gpt|llm|vl|r1|v\d+)\b", lambda m: m.group(1).upper(), base.replace("-", " ").title(), flags=re.I)
        if "/" in mid and provider_id == "openrouter":
            vendor = mid.split("/")[0].capitalize()
            badge = vendor

    return label.strip(), badge, (tier_rank, size_b, date_score, mid)


def format_and_rank_models(provider_id: str, raw_models: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Format raw API models into clean human labels (NO ugly `-20250514` date IDs),
    deduplicate identical labels keeping the newest/alias ID, and sort strictly
    from STRONGEST / NEWEST down to lightest!
    """
    pid = (provider_id or "").lower().strip()
    if REMOTE_PROVIDER_MAP.get(pid, {}).get("auth") == "subscription":
        # Subscription catalogs come per account, already ordered and labelled by the provider: keep them
        seen: set[str] = set()
        kept: list[dict[str, Any]] = []
        for item in raw_models or []:
            mid = str((item or {}).get("name") or (item or {}).get("id") or "").strip() if isinstance(item, dict) else ""
            if not mid or mid in seen:
                continue
            seen.add(mid)
            kept.append({"name": mid, "label": str(item.get("label") or mid), "tier": item.get("tier") or "", "meta": item.get("meta") or ""})
        return kept
    enriched: list[tuple[tuple, dict[str, Any]]] = []
    for item in raw_models or []:
        if not isinstance(item, dict):
            continue
        mid = str(item.get("name") or item.get("id") or "").strip()
        if not mid:
            continue
        raw_meta = str(item.get("meta") or item.get("display_name") or "").strip()
        if pid == "anthropic":
            label, tier, skey = _format_anthropic_model(mid, raw_meta)
        elif pid == "gemini":
            label, tier, skey = _format_gemini_model(mid)
        elif pid == "openai":
            label, tier, skey = _format_openai_model(mid)
        else:
            label, tier, skey = _format_generic_model(pid, mid, raw_meta)

        enriched.append(
            (
                skey,
                {
                    "name": mid,
                    "label": label,
                    "tier": item.get("tier") or tier,
                    "meta": tier,
                },
            )
        )

    # Sort strongest / newest first
    enriched.sort(key=lambda pair: pair[0], reverse=True)

    # Deduplicate same clean label (keep highest-ranked / newest alias!)
    seen_labels: set[str] = set()
    seen_ids: set[str] = set()
    out: list[dict[str, Any]] = []
    for _, model_dict in enriched:
        mid = model_dict["name"]
        lkey = model_dict["label"].lower()
        if mid in seen_ids or lkey in seen_labels:
            continue
        seen_ids.add(mid)
        seen_labels.add(lkey)
        out.append(model_dict)
    return out


class AnthropicBackend(LLMBackend):
    """Native Anthropic Messages API backend (Claude 5 / 4 / 3.7 / 3.5 with tools, vision, extended thinking & effort)."""

    def __init__(self, *, api_key: str, model: str = "claude-sonnet-4-20250514", base_url: str = "https://api.anthropic.com/v1") -> None:
        self.name = "anthropic"
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self._client = httpx.AsyncClient(
            headers={
                "Content-Type": "application/json",
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "User-Agent": f"BlobAssistant/{__version__} (+https://blobidea.com)",
            },
            timeout=stream_timeout(),
        )

    async def close(self) -> None:
        await self._client.aclose()

    def _split_system_and_messages(self, messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
        sys_parts: list[str] = []
        out: list[dict[str, Any]] = []
        pending_call_ids: list[str] = []
        call_seq = 0

        def _flush_unmatched_tool_ids() -> None:
            nonlocal pending_call_ids
            if not pending_call_ids:
                return
            missing_blocks = [
                {"type": "tool_result", "tool_use_id": cid, "content": "(no tool result recorded)"}
                for cid in pending_call_ids
            ]
            pending_call_ids = []
            if out and out[-1]["role"] == "user":
                if isinstance(out[-1]["content"], list):
                    lst = out[-1]["content"]
                    ins_idx = 0
                    while ins_idx < len(lst) and isinstance(lst[ins_idx], dict) and lst[ins_idx].get("type") == "tool_result":
                        ins_idx += 1
                    for b in missing_blocks:
                        lst.insert(ins_idx, b)
                        ins_idx += 1
                else:
                    prev_txt = str(out[-1]["content"] or "")
                    out[-1]["content"] = missing_blocks + ([{"type": "text", "text": prev_txt}] if prev_txt.strip() else [])
            else:
                out.append({"role": "user", "content": missing_blocks})

        for m in messages:
            role = m.get("role", "user")
            content = m.get("content", "")
            if role == "system":
                if content:
                    sys_parts.append(str(content))
                continue

            if role == "assistant" and m.get("tool_calls"):
                _flush_unmatched_tool_ids()
                blocks: list[dict[str, Any]] = []
                if content:
                    blocks.append({"type": "text", "text": str(content)})
                pending_call_ids = []
                for tc in m.get("tool_calls") or []:
                    fn = tc.get("function", {}) if isinstance(tc, dict) else {}
                    cid = tc.get("id") or f"toolu_{call_seq}"
                    call_seq += 1
                    args = fn.get("arguments", {})
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except Exception:
                            args = {}
                    pending_call_ids.append(cid)
                    blocks.append(
                        {
                            "type": "tool_use",
                            "id": cid,
                            "name": fn.get("name", "tool"),
                            "input": args if isinstance(args, dict) else {},
                        }
                    )
                # Extended-thinking blocks (with signatures) must be sent back unchanged in front of the
                # tool_use blocks they produced, so Claude keeps its reasoning across tool calls.
                think_blocks = ((m.get("_provider_state") or {}).get("anthropic_thinking") or []) if isinstance(m.get("_provider_state"), dict) else []
                if out and out[-1]["role"] == "assistant":
                    # Thinking blocks are only valid at the start of an assistant message — drop them when merging
                    if isinstance(out[-1]["content"], list):
                        out[-1]["content"].extend(blocks)
                    else:
                        prev_txt = str(out[-1]["content"] or "")
                        out[-1]["content"] = ([{"type": "text", "text": prev_txt}] if prev_txt.strip() else []) + blocks
                else:
                    out.append({"role": "assistant", "content": [dict(b) for b in think_blocks] + blocks})
                continue

            if role == "tool":
                raw_cid = m.get("tool_call_id")
                if raw_cid and raw_cid in pending_call_ids:
                    pending_call_ids.remove(raw_cid)
                    cid = raw_cid
                elif pending_call_ids:
                    cid = pending_call_ids.pop(0)
                else:
                    # Orphan tool message with no preceding tool_use — convert to plain user text instead of causing 400!
                    txt = f"[tool_result {raw_cid or 'orphan'}]: {content}"
                    if out and out[-1]["role"] == "user":
                        if isinstance(out[-1]["content"], list):
                            out[-1]["content"].append({"type": "text", "text": txt})
                        else:
                            out[-1]["content"] = str(out[-1]["content"]) + "\n" + txt
                    else:
                        out.append({"role": "user", "content": txt})
                    continue
                res_block = {"type": "tool_result", "tool_use_id": cid, "content": str(content)}
                if out and out[-1]["role"] == "user":
                    if isinstance(out[-1]["content"], list):
                        # Anthropic requires ALL `tool_result` blocks to precede any `image`/`text` blocks in the same user message!
                        lst = out[-1]["content"]
                        ins_idx = 0
                        while ins_idx < len(lst) and isinstance(lst[ins_idx], dict) and lst[ins_idx].get("type") == "tool_result":
                            ins_idx += 1
                        lst.insert(ins_idx, res_block)
                    else:
                        prev_txt = str(out[-1]["content"] or "")
                        out[-1]["content"] = [res_block] + ([{"type": "text", "text": prev_txt}] if prev_txt.strip() else [])
                else:
                    out.append({"role": "user", "content": [res_block]})
                continue

            if role == "assistant":
                _flush_unmatched_tool_ids()

            if m.get("images"):
                blocks = []
                for img_b64 in m["images"]:
                    blocks.append(
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": detect_image_media_type(img_b64),
                                "data": img_b64,
                            },
                        }
                    )
                if content:
                    blocks.append({"type": "text", "text": str(content)})
                r_img = "user" if role != "assistant" else "assistant"
                if out and out[-1]["role"] == r_img:
                    if isinstance(out[-1]["content"], list):
                        out[-1]["content"].extend(blocks)
                    else:
                        prev_txt = str(out[-1]["content"] or "")
                        out[-1]["content"] = ([{"type": "text", "text": prev_txt}] if prev_txt.strip() else []) + blocks
                else:
                    out.append({"role": r_img, "content": blocks})
            else:
                r = "assistant" if role == "assistant" else "user"
                txt_val = str(content or " ")
                if out and out[-1]["role"] == r:
                    if isinstance(out[-1]["content"], str):
                        out[-1]["content"] += "\n" + txt_val
                    elif isinstance(out[-1]["content"], list):
                        out[-1]["content"].append({"type": "text", "text": txt_val})
                    else:
                        out.append({"role": r, "content": txt_val})
                else:
                    out.append({"role": r, "content": txt_val})

        _flush_unmatched_tool_ids()
        return "\n\n".join(sys_parts), out or [{"role": "user", "content": "Hello"}]

    @staticmethod
    def _convert_tools(tools: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
        converted: list[dict[str, Any]] = []
        for t in tools or []:
            fn = t.get("function", {}) if isinstance(t, dict) else {}
            if not fn.get("name"):
                continue
            converted.append(
                {
                    "name": fn["name"],
                    "description": fn.get("description", ""),
                    "input_schema": fn.get("parameters") or {"type": "object", "properties": {}},
                }
            )
        return converted

    @staticmethod
    def _thinking_budget_for_effort(effort: str | None, model: str | None = None) -> tuple[int, int]:
        """
        Return (thinking_budget_tokens, max_tokens) for Anthropic effort levels: low|medium|high|extra|max.
        Responses stream, so a large max_tokens is safe (it is a ceiling, not a cost) and lets the model write
        big files in one tool call. Clipped to the model's known output limit when `model` is given.
        """
        eff = (effort or "medium").strip().lower()
        table = {
            "low": (0, 16000),
            "medium": (4096, 32000),
            "high": (12000, 48000),
            "extra": (24000, 64000),
            "max": (48000, 64000),
        }
        budget, max_tok = table.get(eff, table["medium"])
        if model:
            max_tok = min(max_tok, anthropic_max_output_tokens(model))
            if budget and budget >= max_tok - 2048:
                budget = max(1024, max_tok - 4096)
        return budget, max_tok

    @staticmethod
    def _supports_temperature(model_id: str) -> bool:
        """Newer Claude 4.7+ / 5.x / Fable models deprecate `temperature` (API 400)."""
        low = _DATE_SUFFIX_RE.sub("", (model_id or "").lower())
        if "fable" in low:
            return False
        m = re.search(r"(?:opus|sonnet|haiku)[-_](\d{1,2})(?:[-_.](\d{1,2}))?(?![0-9])", low)
        if m:
            maj = int(m.group(1))
            min_v = int(m.group(2) or 0)
            if maj >= 5 or (maj == 4 and min_v >= 7):
                return False
        return True

    @staticmethod
    def _flatten_tool_blocks(norm_msgs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """
        The API rejects tool_use/tool_result blocks when a request has no `tools`. For tool-free calls
        (e.g. a final prose report) turn them into plain text and drop thinking blocks.
        """
        out: list[dict[str, Any]] = []
        for m in norm_msgs:
            content = m.get("content")
            if not isinstance(content, list):
                out.append(m)
                continue
            new_blocks: list[dict[str, Any]] = []
            for b in content:
                bt = b.get("type") if isinstance(b, dict) else None
                if bt == "tool_use":
                    args = json.dumps(b.get("input") or {}, ensure_ascii=False)
                    new_blocks.append({"type": "text", "text": f"[called tool {b.get('name')} {args[:1500]}]"})
                elif bt == "tool_result":
                    c = b.get("content")
                    c_txt = c if isinstance(c, str) else json.dumps(c, ensure_ascii=False)
                    new_blocks.append({"type": "text", "text": f"[tool result]: {str(c_txt)[:6000]}"})
                elif bt in ("thinking", "redacted_thinking"):
                    continue
                else:
                    new_blocks.append(b)
            out.append({"role": m["role"], "content": new_blocks or [{"type": "text", "text": " "}]})
        return out

    @staticmethod
    def _add_cache_breakpoints(payload: dict[str, Any]) -> None:
        """
        Prompt caching: mark the tool list, the system prompt and the newest message as cache breakpoints.
        In an agent loop every step re-sends the whole conversation; cached prefixes cost ~10% and are faster.
        """
        eph = {"type": "ephemeral"}
        if payload.get("tools"):
            payload["tools"][-1] = {**payload["tools"][-1], "cache_control": eph}
        sys_val = payload.get("system")
        if isinstance(sys_val, str) and sys_val:
            payload["system"] = [{"type": "text", "text": sys_val, "cache_control": eph}]
        msgs = payload.get("messages") or []
        if msgs:
            last = msgs[-1]
            content = last.get("content")
            if isinstance(content, str):
                if content.strip():
                    last["content"] = [{"type": "text", "text": content, "cache_control": eph}]
            elif isinstance(content, list) and content:
                for i in range(len(content) - 1, -1, -1):
                    blk = content[i]
                    if isinstance(blk, dict) and blk.get("type") in ("text", "image", "tool_result", "tool_use"):
                        content[i] = {**blk, "cache_control": eph}
                        break

    def _build_payload(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None,
        model: str,
        temperature: float | None,
        effort: str | None,
    ) -> dict[str, Any]:
        sys_txt, norm_msgs = self._split_system_and_messages(messages)
        ctools = self._convert_tools(tools)
        if not ctools:
            norm_msgs = self._flatten_tool_blocks(norm_msgs)
        think_budget, max_tok = self._thinking_budget_for_effort(effort, model)
        payload: dict[str, Any] = {"model": model, "max_tokens": max_tok, "messages": norm_msgs}
        if sys_txt:
            payload["system"] = sys_txt
        if think_budget > 0:
            if not self._supports_temperature(model):
                # Claude 4.7+ / 5.x / Fable: adaptive thinking + output_config effort;
                # `display: "summarized"` exposes the thinking summary at no extra token cost.
                eff_clean = (effort or "medium").strip().lower()
                eff_map = {"low": "low", "medium": "medium", "high": "high", "extra": "max", "max": "max"}
                payload["thinking"] = {
                    "type": "adaptive",
                    "display": "summarized",
                    # The agent loop legitimately changes the request mid-turn (load_tools adds tools, old tool
                    # output is pruned). Claude 5.x binds each thinking block to the exact prefix it was made
                    # with; drop such blocks instead of failing the whole request with a 400.
                    "block_binding": {"prefix_mismatch_behavior": "drop_block"},
                }
                payload["output_config"] = {"effort": eff_map.get(eff_clean, "medium")}
                payload["_betas"] = [THINKING_BINDING_BETA]
            else:
                # Anthropic requires temperature omitted when extended thinking is enabled
                payload["thinking"] = {"type": "enabled", "budget_tokens": think_budget}
        elif temperature is not None and self._supports_temperature(model):
            payload["temperature"] = min(1.0, max(0.0, float(temperature)))
        if ctools:
            payload["tools"] = ctools
        self._add_cache_breakpoints(payload)
        return payload

    @staticmethod
    def _adapt_payload_on_400(payload: dict[str, Any], err_text: str, effort: str | None) -> bool:
        """Adjust a request after a model-specific 400 (temperature, thinking mode, max_tokens). Returns True if changed."""
        err_low = err_text.lower()
        changed = False
        th0 = payload.get("thinking")
        if "signature" in err_low and ("thinking" in err_low or "different conversation" in err_low):
            # A thinking block the API will not accept (bound to another prefix, altered or undecryptable):
            # send the conversation without earlier thinking. If the model then insists on a thinking block,
            # the next round turns thinking off for this request.
            if AnthropicBackend._strip_thinking_blocks(payload):
                return True
        if (
            "block_binding" in err_low
            and ("extra inputs" in err_low or "not permitted" in err_low or "not supported" in err_low or "unknown" in err_low)
            and isinstance(th0, dict)
            and "block_binding" in th0
        ):
            th0.pop("block_binding", None)
            payload.pop("_betas", None)
            return True
        if "temperature" in err_low and "temperature" in payload:
            payload.pop("temperature", None)
            changed = True
        if "display" in err_low and isinstance(payload.get("thinking"), dict) and "display" in payload["thinking"]:
            payload["thinking"].pop("display", None)
            changed = True
        m_max = re.search(r"max_tokens[^0-9]*\d+\s*>\s*(\d+)", err_text)
        if m_max:
            allowed = int(m_max.group(1))
            payload["max_tokens"] = allowed
            th = payload.get("thinking")
            if isinstance(th, dict) and th.get("budget_tokens") and th["budget_tokens"] >= allowed - 2048:
                th["budget_tokens"] = max(1024, allowed - 4096)
            changed = True
        if ("thinking" in err_low or "budget_tokens" in err_low or "output_config" in err_low) and not changed:
            if isinstance(payload.get("thinking"), dict) and payload["thinking"].get("type") == "enabled" and "adaptive" in err_low:
                eff_clean = (effort or "medium").strip().lower()
                eff_map = {"low": "low", "medium": "medium", "high": "high", "extra": "max", "max": "max"}
                payload["thinking"] = {"type": "adaptive"}
                payload["output_config"] = {"effort": eff_map.get(eff_clean, "medium")}
                changed = True
            elif "thinking" in payload or "output_config" in payload:
                payload.pop("thinking", None)
                payload.pop("output_config", None)
                payload.pop("_betas", None)
                AnthropicBackend._strip_thinking_blocks(payload)
                changed = True
        if "cache_control" in err_low:
            AnthropicBackend._strip_cache_control(payload)
            changed = True
        if not changed and "max_tokens" in err_low and payload.get("max_tokens", 0) > 8192:
            payload["max_tokens"] = 8192
            th = payload.get("thinking")
            if isinstance(th, dict) and "budget_tokens" in th:
                th["budget_tokens"] = min(4096, th["budget_tokens"])
            changed = True
        return changed

    @staticmethod
    def _strip_thinking_blocks(payload: dict[str, Any]) -> bool:
        """Remove every thinking / redacted_thinking block from the request messages. True if any was removed."""
        removed = False
        for m in payload.get("messages") or []:
            content = m.get("content")
            if isinstance(content, list):
                kept = [b for b in content if not (isinstance(b, dict) and b.get("type") in ("thinking", "redacted_thinking"))]
                if len(kept) != len(content):
                    removed = True
                    m["content"] = kept or [{"type": "text", "text": " "}]
        return removed

    @staticmethod
    def _request_parts(payload: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
        """JSON body without internal keys, plus per-request headers (beta features)."""
        body = {k: v for k, v in payload.items() if not k.startswith("_")}
        betas = payload.get("_betas") or []
        return body, ({"anthropic-beta": ",".join(betas)} if betas else {})

    @staticmethod
    def _strip_cache_control(payload: dict[str, Any]) -> None:
        for t in payload.get("tools") or []:
            t.pop("cache_control", None)
        if isinstance(payload.get("system"), list):
            for b in payload["system"]:
                b.pop("cache_control", None)
        for m in payload.get("messages") or []:
            if isinstance(m.get("content"), list):
                for b in m["content"]:
                    if isinstance(b, dict):
                        b.pop("cache_control", None)

    async def _stream_once(self, payload: dict[str, Any], progress_callback=None) -> tuple[int, dict[str, Any], str, dict[str, str]]:
        """One streamed /messages request. Returns (status, assembled_response, error_text, headers)."""
        import time as _time

        body, extra_headers = self._request_parts(payload)
        body["stream"] = True
        blocks: dict[int, dict[str, Any]] = {}
        partial_json: dict[int, list[str]] = {}
        usage: dict[str, Any] = {}
        stop_reason = ""
        t0 = _time.monotonic()
        last_emit = 0.0
        n_chunks = 0
        async with self._client.stream("POST", f"{self.base_url}/messages", json=body, headers=extra_headers) as resp:
            if resp.status_code != 200:
                err_body = (await resp.aread()).decode("utf-8", errors="replace")
                return resp.status_code, {}, err_body, {k.lower(): v for k, v in resp.headers.items()}
            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                try:
                    ev = json.loads(line[5:].strip())
                except Exception:
                    continue
                et = ev.get("type")
                if et == "message_start":
                    usage.update(((ev.get("message") or {}).get("usage")) or {})
                    dropped = [t for t in ((ev.get("message") or {}).get("input_transformations") or []) if isinstance(t, dict)]
                    if dropped:
                        log.info("Anthropic dropped %d earlier thinking block(s): %s", len(dropped),
                                 sorted({str(t.get("reason")) for t in dropped}))
                elif et == "content_block_start":
                    idx = int(ev.get("index", len(blocks)))
                    cb = dict(ev.get("content_block") or {})
                    if cb.get("type") == "tool_use":
                        cb["input"] = {}
                        partial_json[idx] = []
                    blocks[idx] = cb
                elif et == "content_block_delta":
                    idx = int(ev.get("index", 0))
                    d = ev.get("delta") or {}
                    cb = blocks.setdefault(idx, {"type": "text", "text": ""})
                    dt = d.get("type")
                    n_chunks += 1
                    if dt == "text_delta":
                        cb["text"] = cb.get("text", "") + d.get("text", "")
                    elif dt == "thinking_delta":
                        cb["thinking"] = cb.get("thinking", "") + d.get("thinking", "")
                    elif dt == "signature_delta":
                        cb["signature"] = cb.get("signature", "") + d.get("signature", "")
                    elif dt == "input_json_delta":
                        partial_json.setdefault(idx, []).append(d.get("partial_json", ""))
                elif et == "content_block_stop":
                    idx = int(ev.get("index", 0))
                    if idx in partial_json:
                        raw_js = "".join(partial_json.pop(idx))
                        try:
                            blocks[idx]["input"] = json.loads(raw_js) if raw_js.strip() else {}
                        except Exception:
                            blocks[idx]["input"] = {}
                elif et == "message_delta":
                    stop_reason = (ev.get("delta") or {}).get("stop_reason") or stop_reason
                    usage.update(ev.get("usage") or {})
                elif et == "error":
                    err = ev.get("error") or {}
                    etype = str(err.get("type") or "")
                    msg = f"{etype}: {err.get('message') or ''}"
                    if etype in ("overloaded_error", "api_error", "rate_limit_error", "timeout_error"):
                        raise RetryableStreamError(msg)
                    return 500, {}, msg, {}

                now = _time.monotonic()
                if progress_callback and now - last_emit >= 0.35:
                    last_emit = now
                    kinds = [b.get("type") for b in blocks.values()]
                    phase = "tool_call" if "tool_use" in kinds else ("thinking" if kinds and kinds[-1] == "thinking" else "generating")
                    th_full = "".join(b.get("thinking", "") for b in blocks.values() if b.get("type") == "thinking")
                    ct_full = "".join(b.get("text", "") for b in blocks.values() if b.get("type") == "text")
                    try:
                        await progress_callback(
                            {
                                "phase": phase,
                                "tokens": n_chunks,
                                "elapsed_s": round(now - t0, 1),
                                "thinking": th_full[-900:],
                                "content_preview": ct_full[-400:],
                                "tool_names": [str(b.get("name") or "") for b in blocks.values() if b.get("type") == "tool_use"],
                            }
                        )
                    except Exception:
                        pass
        # Stream ended without content_block_stop for some tool blocks (e.g. max_tokens)
        for idx, parts in partial_json.items():
            try:
                blocks[idx]["input"] = json.loads("".join(parts))
            except Exception:
                blocks[idx]["input"] = {}
        data = {
            "content": [blocks[i] for i in sorted(blocks)],
            "stop_reason": stop_reason,
            "usage": usage,
            "model": payload.get("model"),
        }
        return 200, data, "", {}

    async def _request_with_retries(self, payload: dict[str, Any], *, effort: str | None, progress_callback=None) -> dict[str, Any]:
        retries = max_retries()
        attempt = 0
        adapt_rounds = 0
        target = payload.get("model")
        while True:
            try:
                status, data, err_text, headers = await self._stream_once(payload, progress_callback)
            except (*RETRYABLE_EXC, RetryableStreamError) as exc:
                if attempt < retries:
                    attempt += 1
                    await sleep_before_retry(f"Anthropic {target}", attempt, f"{type(exc).__name__}: {exc}")
                    continue
                raise RuntimeError(f"Anthropic API failed after {attempt} retries: {type(exc).__name__}: {exc}") from exc
            if status == 200:
                return data
            if status == 400 and adapt_rounds < 4 and self._adapt_payload_on_400(payload, err_text, effort):
                adapt_rounds += 1
                log.info("Anthropic model %s auto-adapted request on 400 (%s)", target, err_text[:160])
                continue
            if status in RETRYABLE_STATUS and attempt < retries:
                attempt += 1
                await sleep_before_retry(f"Anthropic {target}", attempt, f"HTTP {status}: {err_text[:160]}", headers.get("retry-after"))
                continue
            raise RuntimeError(f"Anthropic API {status}: {err_text[:400]}")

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
        payload = self._build_payload(messages, tools=tools, model=target, temperature=temperature, effort=effort)
        data = await self._request_with_retries(payload, effort=effort, progress_callback=progress_callback)

        text_parts: list[str] = []
        think_parts: list[str] = []
        thinking_blocks: list[dict[str, Any]] = []
        tcs: list[ToolCall] = []
        for blk in data.get("content") or []:
            btype = blk.get("type")
            if btype == "thinking":
                think_parts.append(blk.get("thinking", ""))
                thinking_blocks.append({"type": "thinking", "thinking": blk.get("thinking", ""), "signature": blk.get("signature", "")})
            elif btype == "redacted_thinking":
                thinking_blocks.append({"type": "redacted_thinking", "data": blk.get("data", "")})
            elif btype == "text":
                text_parts.append(blk.get("text", ""))
            elif btype == "tool_use":
                tcs.append(
                    ToolCall(
                        name=blk.get("name", ""),
                        arguments=blk.get("input") if isinstance(blk.get("input"), dict) else {},
                        call_id=blk.get("id", f"toolu_{len(tcs)}"),
                    )
                )
        if think_parts:
            data.setdefault("message", {})["thinking"] = "\n".join(think_parts).strip()
        if thinking_blocks and tcs:
            data["_provider_state"] = {"anthropic_thinking": thinking_blocks}
        if data.get("stop_reason") and not data.get("done_reason"):
            data["done_reason"] = str(data.get("stop_reason"))
        return ChatResponse(content="\n".join(text_parts).strip(), tool_calls=tcs, model=target, raw=data)

    async def chat_stream(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None = None,
        temperature: float | None = None,
        effort: str | None = None,
    ) -> AsyncIterator[str]:
        """Tool-free streaming reply (text deltas), with the same 400 adaptation and retry policy."""
        target = model or self.model
        payload = self._build_payload(messages, tools=None, model=target, temperature=temperature, effort=effort)
        payload["stream"] = True
        retries = max_retries()
        attempt = 0
        adapt_rounds = 0
        while True:
            emitted = False
            try:
                body, extra_headers = self._request_parts(payload)
                async with self._client.stream("POST", f"{self.base_url}/messages", json=body, headers=extra_headers) as resp:
                    if resp.status_code != 200:
                        err_body = (await resp.aread()).decode("utf-8", errors="replace")
                        if resp.status_code == 400 and adapt_rounds < 4 and self._adapt_payload_on_400(payload, err_body, effort):
                            adapt_rounds += 1
                            continue
                        if resp.status_code in RETRYABLE_STATUS and attempt < retries:
                            attempt += 1
                            await sleep_before_retry(f"Anthropic {target}", attempt, f"HTTP {resp.status_code}", resp.headers.get("retry-after"))
                            continue
                        raise RuntimeError(f"Anthropic API {resp.status_code}: {err_body[:400]}")
                    async for line in resp.aiter_lines():
                        if not line or not line.startswith("data:"):
                            continue
                        try:
                            ev = json.loads(line[5:].strip())
                        except Exception:
                            continue
                        if ev.get("type") == "content_block_delta":
                            delta = (ev.get("delta") or {}).get("text")
                            if delta:
                                emitted = True
                                yield delta
                        elif ev.get("type") == "error":
                            raise RetryableStreamError(str((ev.get("error") or {}).get("message") or "stream error"))
                    return
            except (*RETRYABLE_EXC, RetryableStreamError) as exc:
                # Retrying after text was already shown would duplicate it — only retry clean failures
                if not emitted and attempt < retries:
                    attempt += 1
                    await sleep_before_retry(f"Anthropic {target}", attempt, f"{type(exc).__name__}: {exc}")
                    continue
                raise

    async def list_models(self) -> list[dict[str, Any]]:
        try:
            r = await self._client.get(f"{self.base_url}/models", timeout=8.0)
            if r.status_code == 200:
                items = r.json().get("data") or []
                out = []
                for m in items:
                    mid = m.get("id", "")
                    if mid:
                        out.append({"name": mid, "meta": m.get("display_name") or "Anthropic"})
                if out:
                    return format_and_rank_models("anthropic", out)
        except Exception as exc:
            log.debug("Anthropic /models fetch failed: %s", exc)
        return format_and_rank_models("anthropic", list(REMOTE_PROVIDER_MAP["anthropic"]["default_models"]))
