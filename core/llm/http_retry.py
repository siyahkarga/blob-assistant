"""
Blob Assistant — Shared retry policy for remote LLM APIs.

Retries rate limits, overloads, gateway errors and network drops with exponential backoff
(honouring `Retry-After`). Client errors (400/401/403/404) are never retried.
"""

from __future__ import annotations

import asyncio
import logging
import random

import httpx

from config.settings import settings

log = logging.getLogger("my_assistant.llm.retry")

RETRYABLE_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 520, 522, 524, 529}
RETRYABLE_EXC = (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError)


class RetryableStreamError(RuntimeError):
    """An error reported inside an already-open stream that is worth retrying (e.g. `overloaded_error`)."""


def max_retries() -> int:
    try:
        return max(0, int(settings.get("llm.remote_max_retries", 4)))
    except (TypeError, ValueError):
        return 4


def backoff_delay(attempt: int, retry_after: str | None = None) -> float:
    delay = min(30.0, 2.0 * (2 ** max(0, attempt - 1))) + random.uniform(0, 1.0)
    if retry_after:
        try:
            delay = max(delay, min(60.0, float(retry_after)))
        except ValueError:
            pass
    return delay


async def sleep_before_retry(provider: str, attempt: int, reason: str, retry_after: str | None = None) -> None:
    delay = backoff_delay(attempt, retry_after)
    log.warning("%s: %s — retry %d/%d in %.1fs", provider, reason[:200], attempt, max_retries(), delay)
    await asyncio.sleep(delay)


def stream_timeout() -> httpx.Timeout:
    """Read timeout = max silence between streamed chunks (not the total generation time)."""
    read_s = float(settings.get("llm.timeout_seconds", 180) or 180)
    return httpx.Timeout(connect=15.0, read=read_s, write=60.0, pool=30.0)
