"""
Blob Assistant — Shared LLM Backend Factory.
Pools local Ollama + OpenAI-compatible + Encrypted Multi-Provider Remote API clients
(Google Gemini, OpenAI, Anthropic Claude, OpenRouter, DeepSeek, xAI Grok, Groq, Mistral, Custom).
"""

from __future__ import annotations

import logging
from typing import Any

from config.settings import settings
from core.llm.base import LLMBackend
from core.llm.ollama import OllamaBackend
from core.llm.openai_compat import OpenAICompatBackend
from core.llm.remote_providers import (
    LOCAL_EFFORT_LEVELS,
    REMOTE_PROVIDER_MAP,
    REMOTE_PROVIDERS,
    AnthropicBackend,
    format_and_rank_models,
    mask_api_key,
)

log = logging.getLogger("my_assistant.llm.factory")


class LLMFactory:
    def __init__(self, db: Any = None) -> None:
        self._db = db
        self._ollama: OllamaBackend | None = None
        self._openai_compat: OpenAICompatBackend | None = None
        self._remote_clients: dict[str, tuple[str, str, LLMBackend]] = {}
        self._subscriptions: Any = None

    def attach_db(self, db: Any) -> None:
        self._db = db
        if self._subscriptions is not None:
            self._subscriptions.attach_db(db)

    @property
    def subscriptions(self) -> Any:
        """Sign-in manager for subscription providers (ChatGPT, GitHub Copilot, …) — created on first use."""
        if self._subscriptions is None:
            from core.subscriptions.manager import SubscriptionManager

            self._subscriptions = SubscriptionManager(self._db)
            self._subscriptions.on_change = self.invalidate_provider
        return self._subscriptions

    def _get_provider_creds(self, provider_id: str) -> tuple[str, str]:
        """Return `(api_key, base_url)` from encrypted DB vault first, falling back to env var."""
        spec = REMOTE_PROVIDER_MAP.get(provider_id) or {}
        api_key = ""
        base_url = spec.get("base_url") or ""
        if self._db is not None:
            rec = self._db.get_provider_secret(provider_id)
            if rec:
                api_key = (rec.get("api_key") or "").strip()
                if rec.get("base_url"):
                    base_url = rec["base_url"].strip()
        if not api_key and spec.get("env_var"):
            api_key = settings.env(spec["env_var"], "").strip()
        return api_key, base_url

    def invalidate_provider(self, provider_id: str) -> None:
        self._remote_clients.pop((provider_id or "").lower(), None)

    def get(self, backend_name: str = "ollama", model: str | None = None) -> LLMBackend:
        name = (backend_name or "ollama").lower().strip()
        if name == "ollama":
            if self._ollama is None:
                self._ollama = OllamaBackend(model=model or "gemma4:26b")
            if model:
                return _ModelBoundProxy(self._ollama, model)
            return self._ollama

        if name in ("openai_compat", "llamacpp", "llama.cpp", "vllm", "local"):
            if self._openai_compat is None:
                self._openai_compat = OpenAICompatBackend(
                    name="openai_compat",
                    base_url=settings.get("llm.openai_compat_url", "http://127.0.0.1:8080/v1"),
                    model=settings.get("llm.openai_compat_model", "local-model"),
                    api_key=settings.env("OPENAI_COMPAT_API_KEY", ""),
                )
            return _ModelBoundProxy(self._openai_compat, model or self._openai_compat.model)

        if name in REMOTE_PROVIDER_MAP and REMOTE_PROVIDER_MAP[name].get("auth") == "subscription":
            from core.subscriptions.backend import SubscriptionBackend

            cached = self._remote_clients.get(name)
            if cached is not None:
                client = cached[2]
            else:
                client = SubscriptionBackend(self.subscriptions, name, model or "")
                self._remote_clients[name] = ("", "", client)
            return _ModelBoundProxy(client, model or client.model)

        if name in REMOTE_PROVIDER_MAP:
            spec = REMOTE_PROVIDER_MAP[name]
            api_key, base_url = self._get_provider_creds(name)
            if not base_url:
                raise ValueError(f"Provider '{spec['name']}' requires a Base URL.")
            if not api_key and name != "custom":
                raise ValueError(f"No API key saved for {spec['name']}. Enter your API key in Model Picker → Remote.")
            cached = self._remote_clients.get(name)
            if cached and cached[0] == api_key and cached[1] == base_url:
                client = cached[2]
            else:
                default_m = (spec.get("default_models") or [{}])[0].get("name", "")
                if spec.get("protocol") == "anthropic":
                    client = AnthropicBackend(api_key=api_key, model=model or default_m, base_url=base_url)
                else:
                    client = OpenAICompatBackend(
                        name=name,
                        base_url=base_url,
                        model=model or default_m,
                        api_key=api_key,
                        extra_headers=spec.get("extra_headers"),
                    )
                self._remote_clients[name] = (api_key, base_url, client)
            return _ModelBoundProxy(client, model or client.model)

        raise ValueError(f"Unknown LLM backend: {backend_name}")

    async def list_remote_providers(self, *, fetch_live_for: str | None = None) -> list[dict[str, Any]]:
        """Return safe provider status list (NEVER exposes plaintext API keys!)."""
        out: list[dict[str, Any]] = []
        for spec in REMOTE_PROVIDERS:
            pid = spec["id"]
            is_sub = spec.get("auth") == "subscription"
            sub_status: dict[str, Any] = {}
            if is_sub:
                api_key, base_url = "", ""
                try:
                    sub_status = self.subscriptions.status(pid)
                except Exception:
                    sub_status = {}
                configured = bool(sub_status.get("signed_in"))
            else:
                api_key, base_url = self._get_provider_creds(pid)
                configured = bool(api_key) or (pid == "custom" and bool(base_url))
            cached_models: list[dict[str, Any]] = []
            if self._db is not None:
                rec = self._db.get_provider_secret(pid)
                if rec and isinstance(rec.get("models"), list):
                    cached_models = rec["models"]

            models: list[dict[str, Any]] = []
            if configured:
                if fetch_live_for == pid:
                    try:
                        client = self.get(pid)
                        live = await client.list_models()
                        if live:
                            # Live API catalog is the source of truth — format clean labels & rank strongest first!
                            models = format_and_rank_models(pid, live[:120])
                            if self._db is not None:
                                self._db.update_provider_models_cache(pid, models)
                    except Exception as exc:
                        log.warning("Live model list fetch failed for %s: %s", pid, exc)
                if not models:
                    # Also normalize & re-rank any previously cached models so stale date IDs clean up immediately!
                    raw_cached = cached_models or list(spec.get("default_models") or [])
                    models = format_and_rank_models(pid, raw_cached)

            entry = {
                "id": pid,
                "name": spec["name"],
                "protocol": spec["protocol"],
                "base_url": base_url,
                "needs_base_url": bool(spec.get("needs_base_url")),
                "key_placeholder": spec.get("key_placeholder", "sk-..."),
                "docs_hint": spec.get("docs_hint", ""),
                "key_guide": spec.get("key_guide") or [],
                "effort_levels": list(spec.get("effort_levels") or LOCAL_EFFORT_LEVELS),
                "configured": configured,
                "key_hint": mask_api_key(api_key),
                "models": models,
                "auth": "subscription" if is_sub else "api_key",
            }
            if is_sub:
                adapter = self.subscriptions.adapter(pid)
                entry.update(adapter.describe())
                entry["key_hint"] = sub_status.get("account") or ""
                entry["needs_reauth"] = bool(sub_status.get("needs_reauth"))
                entry["subscription"] = spec.get("subscription", "")
            out.append(entry)

        # Official External CLI Harnesses (Claude Code, Gemini CLI, Codex CLI, OpenCode, DeepSeek Harness)
        # Probe all 5 CLIs concurrently so cold checks take ~max(cli) instead of sum(cli)
        import asyncio as _aio
        from pathlib import Path as _Path
        from core.cli_harnesses import CLI_HARNESSES, discover_cli_models, probe_cli

        async def _describe_cli(spec: dict[str, Any]) -> dict[str, Any]:
            hid = spec["id"]
            custom_exe = ""
            if self._db is not None:
                rec = self._db.get_provider_secret(hid)
                if rec and rec.get("base_url"):
                    custom_exe = str(rec["base_url"]).strip()
            force_this = fetch_live_for == hid
            probe = await _aio.to_thread(probe_cli, hid, custom_exe, force=force_this)
            installed = bool(probe.get("installed"))
            exe_path = str(probe.get("exe") or "")
            ver = str(probe.get("version") or "")
            hint = ver or (_Path(exe_path).name if exe_path else "")
            cli_models = await _aio.to_thread(discover_cli_models, hid, exe_path, force=force_this)
            return {
                "id": hid,
                "name": spec["name"],
                "protocol": "cli_harness",
                "auth": "cli",
                "base_url": custom_exe,
                "exe": exe_path,
                "exe_name": spec["exe"],
                "custom_exe": custom_exe,
                "version": ver,
                "needs_base_url": False,
                "key_placeholder": "",
                "docs_hint": spec.get("docs_url", ""),
                "docs_url": spec.get("docs_url", ""),
                "account_hint": spec.get("account_hint", ""),
                "install_hint": spec.get("install_hint", ""),
                "login_hint": spec.get("login_hint", ""),
                "key_guide": [],
                "effort_levels": list(spec.get("effort_levels") or []),
                "configured": installed,
                "key_hint": hint,
                "models": cli_models,
            }

        cli_entries = await _aio.gather(*(_describe_cli(spec) for spec in CLI_HARNESSES))
        out.extend(cli_entries)
        return out

    async def warmup_cli_harnesses(self) -> None:
        """Background pre-warm of CLI detection & live models so the first UI load is instant."""
        try:
            await self.list_remote_providers()
        except Exception as exc:
            log.debug("CLI harness warmup skipped: %s", exc)

    async def list_all_models(self) -> dict[str, Any]:
        ollama = self.get("ollama")
        return {
            "ollama": await ollama.list_models(),
            "remote_providers": await self.list_remote_providers(),
        }

    @staticmethod
    def rank_local_ollama_models(models: list[str], *, prefer_light: bool = False) -> list[str]:
        import re as _re

        if not models:
            return []
        embed_hints = ("embed", "bge-", "nomic-", "mxbai", "minilm", "e5-", "rerank")
        candidates = [m for m in models if not any(h in m.lower() for h in embed_hints)]
        if not candidates:
            return []

        def _score(name: str) -> tuple[int, float, int]:
            low = name.lower()
            m_b = _re.search(r"(\d+(?:\.\d+)?)\s*b\b", low)
            params_b = float(m_b.group(1)) if m_b else 7.0
            is_vl = "-vl" in low or "llava" in low
            fam = 0
            for idx, prefix in enumerate(("qwen3", "gemma4", "qwen2.5", "llama3.3", "llama3.2", "llama3.1", "mistral", "deepseek", "gemma3")):
                if prefix in low:
                    fam = 20 - idx
                    break
            if prefer_light:
                return (0 if is_vl else 1, -abs(params_b - 5.0), fam)
            return (0 if is_vl else 1, params_b, fam)

        candidates.sort(key=_score, reverse=True)
        return candidates

    async def pick_best_local_ollama_model(self, *, vram: Any = None) -> str:
        """Best installed local Ollama model for this computer (fits the GPU memory, supports tools, newest)."""
        from core.local_models import best_model

        return await best_model(vram)

    async def auto_sync_installed_ollama_models(self, persona_manager: Any, vram: Any = None) -> dict[str, Any]:
        """Bind Ollama personas on "auto" (or a model that is not installed) to the best installed model."""
        from core.local_models import bind_auto_personas

        try:
            return await bind_auto_personas(persona_manager, vram)
        except Exception as exc:
            log.debug("Auto-sync Ollama personas note: %s", exc)
            return {"installed": [], "best": "", "rebound": {}}

    async def close(self) -> None:
        for b in (self._ollama, self._openai_compat):
            if b is not None:
                await b.close()
        for _, _, client in list(self._remote_clients.values()):
            try:
                await client.close()
            except Exception:
                pass
        self._remote_clients.clear()
        if self._subscriptions is not None:
            await self._subscriptions.close()


class _ModelBoundProxy(LLMBackend):
    """Lightweight view pinning a specific model on top of a pooled backend client."""

    def __init__(self, inner: LLMBackend, model: str) -> None:
        self._inner = inner
        self.name = inner.name
        self.model = model

    async def chat(
        self,
        messages,
        *,
        tools=None,
        model=None,
        temperature=None,
        effort=None,
        progress_callback=None,
        **kwargs,
    ):
        import inspect as _insp

        inner_params = _insp.signature(self._inner.chat).parameters
        call_kw = dict(kwargs)
        if effort is not None and "effort" in inner_params:
            call_kw["effort"] = effort
        if progress_callback is not None and "progress_callback" in inner_params:
            call_kw["progress_callback"] = progress_callback
        return await self._inner.chat(
            messages, tools=tools, model=model or self.model, temperature=temperature, **call_kw
        )

    async def chat_stream(
        self,
        messages,
        *,
        model=None,
        temperature=None,
        effort=None,
        **kwargs,
    ):
        import inspect as _insp

        inner_params = _insp.signature(self._inner.chat_stream).parameters
        call_kw = dict(kwargs)
        if effort is not None and "effort" in inner_params:
            call_kw["effort"] = effort
        async for chunk in self._inner.chat_stream(
            messages, model=model or self.model, temperature=temperature, **call_kw
        ):
            yield chunk

    async def embed(self, text: str, model: str | None = None):
        return await self._inner.embed(text, model=model)

    async def list_models(self):
        return await self._inner.list_models()
