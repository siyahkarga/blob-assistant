"""
Blob Assistant — Shared data structures across Core, Channels, Capabilities, and WebSocket UI.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class ToolCall:
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    call_id: str = ""
    # Provider-specific data that must be echoed back with this call (e.g. Gemini `extra_content`
    # carrying the thought signature).
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class ChatResponse:
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    model: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class ToolResult:
    text: str = ""
    attachment: Path | None = None
    kind: str = "text"  # text | image | audio | file | error
    meta: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def error(cls, message: str) -> "ToolResult":
        return cls(text=message, kind="error")

    def to_llm_string(self) -> str:
        if self.attachment:
            return f"{self.text}\n[Attachment generated: {self.attachment.name} ({self.kind})]".strip()
        return self.text or "OK"


@dataclass
class InboundMessage:
    """Normalized incoming event from ANY channel (Web, Signal, WhatsApp, Telegram)."""
    channel: str  # web | signal | whatsapp | telegram
    external_id: str  # phone number / JID / telegram user_id / "owner"
    sender_name: str = ""
    text: str = ""
    is_from_owner: bool = False
    is_self_chat: bool = False  # Note-to-Self / Saved Messages / WebApp admin
    target_external_id: str = ""  # When owner writes to a contact from phone (syncMessage / fromMe)
    target_name: str = ""
    audio_path: Path | None = None
    image_path: Path | None = None
    quote_text: str = ""
    wants_voice: bool = False
    persona_id: str | None = None
    raw_timestamp: float = 0.0
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class OutboundMessage:
    channel: str
    target_external_id: str
    text: str = ""
    attachment_path: Path | None = None
    attachment_kind: str = "text"  # text | image | audio | file
    voice_note: bool = False
    reply_buttons: list[dict[str, str]] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class PersonaConfig:
    id: str  # ass | age | par | sex
    command: str  # e.g. /ass | /age
    aliases: list[str]
    name: str
    emoji: str
    accent_color: str
    admin_only: bool
    pin_protected: bool
    isolated_memory: bool
    can_access_contacts: bool
    can_access_owner_profile: bool
    backend: str
    model: str
    temperature: float
    max_tool_calls: int
    tts_engine: str
    tts_voice: str
    tool_groups: list[str]
    system_prompt: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "command": self.command,
            "aliases": list(self.aliases),
            "name": self.name,
            "emoji": self.emoji,
            "accent_color": self.accent_color,
            "admin_only": self.admin_only,
            "pin_protected": self.pin_protected,
            "isolated_memory": self.isolated_memory,
            "can_access_contacts": self.can_access_contacts,
            "can_access_owner_profile": self.can_access_owner_profile,
            "backend": self.backend,
            "model": self.model,
            "temperature": self.temperature,
            "max_tool_calls": self.max_tool_calls,
            "tts_engine": self.tts_engine,
            "tts_voice": self.tts_voice,
            "tool_groups": list(self.tool_groups),
            "system_prompt": self.system_prompt,
        }
