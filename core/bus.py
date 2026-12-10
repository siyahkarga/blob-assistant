"""
Blob Assistant — Async Event Bus for live WebSocket push & cross-module coordination.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Awaitable, Callable

log = logging.getLogger("my_assistant.bus")

EventCallback = Callable[[dict[str, Any]], Awaitable[None]]


class EventBus:
    """In-process pub/sub event bus broadcasting real-time events to WebSocket clients and listeners."""

    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._callbacks: dict[str, list[EventCallback]] = {}

    def subscribe(self, maxsize: int = 200) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=maxsize)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(q)

    def on(self, event_type: str, callback: EventCallback) -> None:
        self._callbacks.setdefault(event_type, []).append(callback)

    async def publish(self, event_type: str, payload: dict[str, Any]) -> None:
        event = {
            "type": event_type,
            "ts": time.time(),
            "data": payload,
        }
        dead: list[asyncio.Queue[dict[str, Any]]] = []
        for q in list(self._subscribers):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                try:
                    q.get_nowait()
                    q.put_nowait(event)
                except Exception:
                    dead.append(q)
        for q in dead:
            self._subscribers.discard(q)

        for cb in self._callbacks.get(event_type, []):
            try:
                await cb(event)
            except Exception as exc:
                log.warning("Event callback error (%s): %s", event_type, exc)
