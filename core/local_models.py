"""
Blob Assistant — Local models (Ollama): what is installed, what fits this computer, which one to use.

  * `installed()`        installed Ollama models with size, capabilities (tools / vision / thinking) and whether
                         they fit the GPU memory
  * `best_model()`       the model "auto" resolves to: fits the memory > supports tools > newer family > larger
  * `recommendations()`  a short curated list of models that fit, offered for download in Settings
  * `pull()`             download a model through Ollama (progress is published on the event bus)

Nothing is ever downloaded on its own — only when the user presses "Download".
"""

from __future__ import annotations

import json
import logging
import re
import sys
import time
from typing import Any

import httpx

from config.settings import settings

log = logging.getLogger("my_assistant.local_models")

EMBED_HINTS = ("embed", "bge-", "nomic-", "mxbai", "minilm", "e5-", "rerank", "snowflake-arctic-embed")

# Newer families first; used as a tie-breaker after "fits" and "supports tools"
FAMILY_ORDER = (
    "gemma4", "qwen3.8", "qwen3.5", "qwen3", "gpt-oss", "mistral-small", "llama4", "devstral", "qwen2.5",
    "llama3.3", "llama3.1", "mistral", "llama3.2", "deepseek", "gemma3", "phi4", "phi3",
)
# Families whose Ollama builds have no native tool calling (they still work through a text bridge)
NO_TOOL_FAMILIES = ("gemma3", "gemma2", "deepseek-r1", "phi3", "llava")

# Offered for download in Settings (exact Ollama tags; size = download size in GB)
RECOMMENDED: list[dict[str, Any]] = [
    {"name": "gemma4:26b", "size_gb": 18.7, "note": "Google Gemma 4 — strong agent, vision, thinking"},
    {"name": "qwen3.5:27b", "size_gb": 17.5, "note": "Qwen 3.5 — strong coder and agent, vision"},
    {"name": "gpt-oss:20b", "size_gb": 13.8, "note": "OpenAI open-weight model, good tool use"},
    {"name": "qwen3:14b", "size_gb": 9.3, "note": "Qwen 3 — solid all-rounder"},
    {"name": "gemma4:12b", "size_gb": 8.0, "note": "Gemma 4 mid-size"},
    {"name": "qwen3.5:9b", "size_gb": 6.6, "note": "Qwen 3.5 small, vision"},
    {"name": "gemma4:e4b", "size_gb": 6.6, "note": "Gemma 4 for laptops"},
    {"name": "qwen3:8b", "size_gb": 5.2, "note": "Qwen 3 small"},
    {"name": "gemma4:e2b", "size_gb": 4.6, "note": "Gemma 4 for small GPUs / CPU"},
    {"name": "qwen3:4b", "size_gb": 2.5, "note": "Very small, runs on CPU"},
]

_caps_cache: dict[str, tuple[str, list[str]]] = {}
_installed_cache: dict[str, Any] = {"ts": 0.0, "models": []}


def base_url() -> str:
    return str(settings.get("llm.ollama_url", "http://127.0.0.1:11434")).rstrip("/")


def is_chat_model(name: str) -> bool:
    low = (name or "").lower()
    return bool(low) and not any(h in low for h in EMBED_HINTS)


def params_b(name: str, parameter_size: str = "") -> float:
    for src in (parameter_size, name):
        m = re.search(r"(\d+(?:\.\d+)?)\s*([bm])\b", (src or "").lower())
        if m:
            v = float(m.group(1))
            return v / 1000 if m.group(2) == "m" else v
    m = re.search(r":e(\d+)b", (name or "").lower())  # gemma "e4b" = effective 4B
    return float(m.group(1)) if m else 7.0


def family_rank(name: str) -> int:
    low = (name or "").lower()
    for idx, fam in enumerate(FAMILY_ORDER):
        if low.startswith(fam) or f"/{fam}" in low:
            return len(FAMILY_ORDER) - idx
    return 0


def usable_memory_gb(vram: Any = None) -> tuple[float | None, str]:
    """Memory a local model can use: NVIDIA VRAM, Apple unified memory, else None (unknown)."""
    try:
        if vram is not None:
            stats = vram.get_gpu_stats()
            if stats.get("available") and stats.get("total_mb"):
                return round(float(stats["total_mb"]) / 1024, 1), f"GPU: {stats.get('gpu_name') or 'NVIDIA'}"
    except Exception:
        pass
    if sys.platform == "darwin":
        try:
            import psutil

            total = psutil.virtual_memory().total / 1024**3
            return round(total * 0.65, 1), "Apple unified memory"
        except Exception:
            pass
    return None, "unknown GPU"


def fits(size_gb: float, mem_gb: float | None) -> bool:
    if mem_gb is None:
        return size_gb <= 7.0  # no GPU information: stay with models that also run acceptably on a CPU
    return size_gb <= mem_gb * 0.9


async def _capabilities(client: httpx.AsyncClient, name: str, digest: str) -> list[str]:
    hit = _caps_cache.get(name)
    if hit and hit[0] == digest:
        return hit[1]
    caps: list[str] = []
    try:
        r = await client.post(f"{base_url()}/api/show", json={"model": name}, timeout=8.0)
        if r.status_code == 200:
            caps = [str(c) for c in (r.json().get("capabilities") or [])]
    except Exception:
        caps = []
    if not caps:  # older Ollama without capabilities: guess from the family
        low = name.lower()
        caps = ["completion"] + ([] if any(f in low for f in NO_TOOL_FAMILIES) else ["tools"])
    _caps_cache[name] = (digest, caps)
    return caps


async def installed(vram: Any = None, *, max_age: float = 20.0) -> list[dict[str, Any]]:
    """Installed chat models with capabilities and fit (cached briefly)."""
    if time.time() - _installed_cache["ts"] < max_age and _installed_cache["models"]:
        return list(_installed_cache["models"])
    mem, _ = usable_memory_gb(vram)
    out: list[dict[str, Any]] = []
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            r = await client.get(f"{base_url()}/api/tags")
            r.raise_for_status()
            for m in r.json().get("models") or []:
                name = str(m.get("name") or "")
                if not is_chat_model(name):
                    continue
                size_gb = round(float(m.get("size") or 0) / 1e9, 1)
                det = m.get("details") or {}
                caps = await _capabilities(client, name, str(m.get("digest") or ""))
                out.append(
                    {
                        "name": name,
                        "size_gb": size_gb,
                        "parameter_size": det.get("parameter_size") or "",
                        "family": det.get("family") or "",
                        "capabilities": caps,
                        "tools": "tools" in caps,
                        "vision": "vision" in caps,
                        "thinking": "thinking" in caps,
                        "fits": fits(size_gb, mem),
                    }
                )
    except Exception as exc:
        log.debug("Ollama not reachable: %s", exc)
        return []
    _installed_cache.update(ts=time.time(), models=out)
    return list(out)


def rank(models: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def key(m: dict[str, Any]) -> tuple:
        return (
            1 if m.get("fits") else 0,
            1 if m.get("tools") else 0,
            family_rank(m["name"]),
            params_b(m["name"], m.get("parameter_size", "")),
        )

    return sorted(models, key=key, reverse=True)


async def best_model(vram: Any = None) -> str:
    ranked = rank(await installed(vram))
    return ranked[0]["name"] if ranked else ""


async def bind_auto_personas(persona_manager: Any, vram: Any = None) -> dict[str, Any]:
    """Give every Ollama persona whose model is "auto", empty or not installed the best installed model."""
    models = await installed(vram)
    if not models:
        return {"installed": [], "best": "", "rebound": {}}
    best = rank(models)[0]["name"]
    names = {m["name"] for m in models}
    rebound: dict[str, str] = {}
    list_fn = getattr(persona_manager, "list_personas", None) or getattr(persona_manager, "list_all", None)
    for p in (list_fn() if list_fn else []):
        if (p.backend or "ollama").strip().lower() != "ollama":
            continue
        cur = (p.model or "").strip()
        if not cur or cur == "auto" or (cur not in names and f"{cur}:latest" not in names):
            p.model = best
            rebound[p.id] = best
    return {"installed": sorted(names), "best": best, "rebound": rebound}


def recommendations(mem_gb: float | None, installed_names: set[str]) -> list[dict[str, Any]]:
    out = []
    for rec in RECOMMENDED:
        if rec["name"] in installed_names:
            continue
        out.append({**rec, "fits": fits(rec["size_gb"], mem_gb)})
    fitting = [r for r in out if r["fits"]]
    return fitting[:4] if fitting else out[-2:]


def invalidate() -> None:
    _installed_cache.update(ts=0.0, models=[])


async def ollama_status() -> dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            r = await client.get(f"{base_url()}/api/version")
            if r.status_code == 200:
                return {"running": True, "version": r.json().get("version", "")}
    except Exception:
        pass
    return {"running": False, "version": ""}


async def pull(name: str, publish=None) -> dict[str, Any]:
    """Download a model through Ollama, publishing `model_pull_progress` events."""
    name = (name or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9._/-]+(:[A-Za-z0-9._-]+)?", name):
        return {"ok": False, "error": "invalid model name"}
    last_pct = -1
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, read=600.0)) as client:
            async with client.stream("POST", f"{base_url()}/api/pull", json={"model": name, "stream": True}) as resp:
                if resp.status_code != 200:
                    return {"ok": False, "error": f"Ollama answered HTTP {resp.status_code}"}
                async for line in resp.aiter_lines():
                    if not line.strip():
                        continue
                    try:
                        evt = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if evt.get("error"):
                        return {"ok": False, "error": str(evt["error"])}
                    total, done = evt.get("total") or 0, evt.get("completed") or 0
                    pct = int(done * 100 / total) if total else -1
                    if publish and (pct != last_pct or not total):
                        last_pct = pct
                        await publish("model_pull_progress", {"name": name, "status": evt.get("status", ""), "pct": pct})
    except Exception as exc:
        return {"ok": False, "error": f"Download failed: {exc}"}
    invalidate()
    if publish:
        await publish("model_pull_progress", {"name": name, "status": "success", "pct": 100, "done": True})
    return {"ok": True, "name": name}
