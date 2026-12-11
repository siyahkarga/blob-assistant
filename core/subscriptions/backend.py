"""
Blob Assistant — model client for a subscription sign-in.

Wraps the provider's real client (Responses / Chat Completions / Anthropic Messages …): before every request it
asks the manager for fresh tokens (refreshing when they are about to expire), rebuilds the inner client when the
access token or endpoint changed, and retries once with a forced refresh when the server answers 401.
"""

from __future__ import annotations

import inspect
import logging
from typing import Any, AsyncIterator

from core.llm.base import LLMBackend
from core.subscriptions.base import SubscriptionError

log = logging.getLogger("my_assistant.subscriptions.backend")


def _is_auth_error(exc: BaseException) -> bool:
    msg = str(exc)
    return any(k in msg for k in (" 401", "401:", "API 401", "Unauthorized", "token expired", "invalid_token"))


class SubscriptionBackend(LLMBackend):
    def __init__(self, manager: Any, pid: str, model: str = "") -> None:
        self._mgr = manager
        self._adapter = manager.adapter(pid)
        self.name = self._adapter.id
        self.model = model or ((self._adapter.default_models or [{}])[0].get("name", ""))
        self._inner: LLMBackend | None = None
        self._key = ""

    async def _client(self, *, force: bool = False) -> LLMBackend:
        tokens = await self._mgr.fresh_tokens(self.name, force=force)
        key = self._adapter.runtime_key(tokens)
        if self._inner is None or key != self._key:
            old = self._inner
            self._inner = self._adapter.build_backend(tokens, self.model)
            self._key = key
            if old is not None:
                try:
                    await old.close()
                except Exception:
                    pass
        return self._inner

    @staticmethod
    def _kw(fn: Any, **kw: Any) -> dict[str, Any]:
        params = inspect.signature(fn).parameters
        return {k: v for k, v in kw.items() if v is not None and k in params}

    async def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
        temperature: float | None = None,
        effort: str | None = None,
        progress_callback: Any = None,
        **kwargs: Any,
    ):
        target = model or self.model
        for attempt in (0, 1):
            inner = await self._client(force=attempt == 1)
            extra = self._kw(inner.chat, effort=effort, progress_callback=progress_callback)
            try:
                return await inner.chat(messages, tools=tools, model=target, temperature=temperature, **extra, **kwargs)
            except SubscriptionError:
                raise
            except Exception as exc:
                if attempt == 0 and _is_auth_error(exc):
                    log.info("%s: 401 — refreshing the sign-in and retrying once", self.name)
                    continue
                raise
        raise RuntimeError("unreachable")

    async def chat_stream(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None = None,
        temperature: float | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[str]:
        inner = await self._client()
        async for chunk in inner.chat_stream(messages, model=model or self.model, temperature=temperature, **kwargs):
            yield chunk

    async def list_models(self) -> list[dict[str, Any]]:
        tokens = await self._mgr.fresh_tokens(self.name)
        return await self._adapter.list_models(self._mgr.http(), tokens)

    async def close(self) -> None:
        if self._inner is not None:
            try:
                await self._inner.close()
            except Exception:
                pass
            self._inner = None
