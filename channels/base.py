"""Abstract ChannelAdapter interface implemented by Signal, WhatsApp, and Telegram bridges."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Awaitable, Callable

from core.models import InboundMessage, OutboundMessage

InboundHandler = Callable[[InboundMessage], Awaitable[None]]


class ChannelAdapter(ABC):
    name: str = "base"

    @abstractmethod
    async def start(self, on_inbound: InboundHandler) -> bool:
        ...

    @abstractmethod
    async def send(self, msg: OutboundMessage) -> bool:
        ...

    @abstractmethod
    async def stop(self) -> None:
        ...

    def status(self) -> dict[str, Any]:
        return {"name": self.name, "connected": False}
