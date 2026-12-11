"""
Blob Assistant — Agent-to-agent messaging between chats of the same project.

  list_project_agents  → the other agent chats in this project (id, title, busy/idle, model)
  send_agent_message   → deliver a message into another chat; that agent starts working on it right away
                         (or after its current turn). The message is shown in that chat as an agent message.

Safety: same project only, a chat cannot message itself, and every conversation chain has a hop limit
(`agents.max_message_hops`, default 6) so two agents can never ping-pong forever.
The runtime (daemon) plugs in the actual delivery with `set_runtime()`.
"""

from __future__ import annotations

import uuid
from typing import Any

from capabilities.registry import ToolContext, tool
from config.settings import settings
from core.models import ToolResult

_RUNTIME: Any = None


def set_runtime(rt: Any) -> None:
    global _RUNTIME
    _RUNTIME = rt


def max_hops() -> int:
    try:
        return max(1, int(settings.get("agents.max_message_hops", 6)))
    except (TypeError, ValueError):
        return 6


def _need_session(ctx: ToolContext | None) -> str:
    sid = str(getattr(ctx, "session_id", "") or "")
    if not sid or getattr(ctx, "persona_id", "") != "age":
        return ""
    return sid


@tool(
    name="list_project_agents",
    description=(
        "List the other agent chats in the same project (session_id, title, whether they are busy, model). "
        "Use it before `send_agent_message` to find the right chat."
    ),
    group="files",
    risk="safe",
    parameters={},
    keywords=["agent", "ajan", "chat", "sohbet"],
)
async def list_project_agents(ctx: ToolContext | None = None) -> ToolResult:
    sid = _need_session(ctx)
    if not sid or _RUNTIME is None:
        return ToolResult.error("Agent messaging is only available in Agent project chats.")
    agents = _RUNTIME.list_project_agents(sid)
    if not agents:
        return ToolResult(text="No other agent chats in this project.")
    lines = [f"Other agent chats in this project ({len(agents)}):"]
    for a in agents:
        state = "busy" if a.get("busy") else "idle"
        model = f", {a['model']}" if a.get("model") else ""
        lines.append(f"- session_id={a['id']} · \"{a['title']}\" · {state}{model}")
    return ToolResult(text="\n".join(lines))


@tool(
    name="send_agent_message",
    description=(
        "Send a message to another agent chat in the same project (e.g. ask it something, hand over a result, "
        "or tell it about a change that affects its work). That agent works on it immediately — or right after "
        "its current turn — and can answer you the same way. The user sees the message in both chats. "
        "Be short and concrete. Do not send acknowledgements or thanks."
    ),
    group="files",
    risk="safe",
    parameters={
        "to_session": {"type": "string", "description": "Target chat session_id (see list_project_agents)", "required": True},
        "message": {"type": "string", "description": "The message for the other agent", "required": True},
    },
    keywords=["agent", "ajan", "mesaj", "message", "haber"],
)
async def send_agent_message(to_session: str, message: str, ctx: ToolContext | None = None) -> ToolResult:
    sid = _need_session(ctx)
    if not sid or _RUNTIME is None:
        return ToolResult.error("Agent messaging is only available in Agent project chats.")
    text = (message or "").strip()
    target = (to_session or "").strip()
    if not text:
        return ToolResult.error("`message` is empty.")
    if not target:
        return ToolResult.error("`to_session` is required — call list_project_agents to find it.")
    if target == sid:
        return ToolResult.error("A chat cannot message itself.")
    chain = dict(getattr(ctx, "agent_chain", None) or {})
    hop = int(chain.get("hop") or 0) + 1
    chain_id = str(chain.get("chain_id") or f"c_{uuid.uuid4().hex[:8]}")
    if hop > max_hops():
        return ToolResult.error(
            f"Message limit reached for this conversation chain ({max_hops()} hops). Finish your work and report "
            "to the user instead of messaging again."
        )
    res = await _RUNTIME.deliver_agent_message(
        from_sid=sid, to_sid=target, text=text[:8000], chain_id=chain_id, hop=hop,
        tainted=bool(getattr(ctx, "taint", None)),
    )
    if not res.get("ok"):
        return ToolResult.error(f"Message not delivered: {res.get('error') or 'unknown error'}")
    where = f"\"{res.get('to_title') or target}\""
    if res.get("status") == "queued":
        return ToolResult(text=f"✉️ Message queued for {where} — it is busy and will read it after its current turn.")
    return ToolResult(text=f"✉️ Message delivered to {where}; it is working on it now. Its answer arrives as a new message in this chat.")
