"""Subscription sign-in adapters (only providers that offer an official sign-in for third-party apps)."""

from __future__ import annotations

from core.subscriptions.base import SubscriptionAdapter


def all_adapters() -> list[SubscriptionAdapter]:
    from core.subscriptions.providers.chatgpt import ChatGPTAdapter

    return [ChatGPTAdapter()]
