"""
Blob Assistant — Frontier "advisor" for local models (`ask_advisor`).

A local model does the hands-on work; when it is stuck (same error twice, unknown API, unclear plan)
it can ask a stronger remote model for concrete guidance. Only a short problem summary is sent, so the
cost stays small. Configure in ~/.my_assistant/config.yaml:

    llm:
      advisor_backend: "anthropic"        # any configured remote provider id
      advisor_model: "claude-sonnet-4-5"  # model id of that provider
"""

from __future__ import annotations

import logging
from typing import Any

from capabilities.registry import ToolContext, tool
from config.settings import settings

log = logging.getLogger("my_assistant.advisor")

_ADVISOR_SYSTEM = (
    "You are a senior software engineer advising a smaller AI agent that is working on the user's computer "
    "(Linux, Blender 5.x, Python, web). The agent is stuck. Give concrete, correct, minimal guidance it can follow "
    "immediately: the cause, then numbered steps, with exact code/commands/API names. If the agent is using a "
    "wrong or outdated API, say so and give the correct one for the version mentioned. Be brief (under 250 words). "
    "Do not ask questions back; if information is missing, state the most likely assumption."
)


def advisor_config() -> tuple[str, str]:
    backend = str(settings.get("llm.advisor_backend", "") or "").strip().lower()
    model = str(settings.get("llm.advisor_model", "") or "").strip()
    return backend, model


def advisor_available(active_backend: str = "") -> bool:
    """The advisor is used only when configured and different from the model already running the turn."""
    backend, model = advisor_config()
    if not backend or not model or backend == "ollama":
        return False
    return (active_backend or "ollama").strip().lower() == "ollama"


async def consult_advisor(llm_factory: Any, question: str, context: str = "") -> str:
    backend_id, model = advisor_config()
    if not backend_id or not model:
        return ""
    client = llm_factory.get(backend_id, model=model)
    msgs = [
        {"role": "system", "content": _ADVISOR_SYSTEM},
        {"role": "user", "content": f"{question.strip()}\n\n--- Context ---\n{context.strip()[:12000]}"},
    ]
    resp = await client.chat(msgs, tools=None, temperature=0.3)
    return (resp.content or "").strip()


@tool(
    name="ask_advisor",
    description=(
        "Ask a stronger remote expert model for guidance when you are stuck: the same error keeps coming back, you "
        "are unsure which API/function/parameter is correct for this software version, or you need a plan for a "
        "complex task. Describe the goal, what you tried and the exact error. Returns concrete steps/code. "
        "Only available when an advisor model is configured."
    ),
    group="files",
    risk="safe",
    timeout=150,
    parameters={
        "question": {"type": "string", "description": "What you need help with (goal + what failed)", "required": True},
        "context": {"type": "string", "description": "Relevant code, exact error messages, versions"},
    },
    keywords=["advisor", "danış", "yardım", "help", "stuck", "takıldım"],
)
async def ask_advisor(question: str, context: str = "", ctx: ToolContext | None = None) -> str:
    backend_id, model = advisor_config()
    if not backend_id or not model:
        return (
            "❌ No advisor model is configured (llm.advisor_backend / llm.advisor_model). "
            "Use web_search or the documentation tools instead."
        )
    if ctx is None or ctx.llm_factory is None:
        return "❌ Advisor unavailable in this context."
    extra = []
    if ctx.user_request:
        extra.append(f"User request: {ctx.user_request[:2000]}")
    if ctx.recent_errors:
        extra.append("Recent tool errors:\n" + "\n".join(f"- {e}" for e in ctx.recent_errors[-5:]))
    if context:
        extra.append(context)
    try:
        advice = await consult_advisor(ctx.llm_factory, question, "\n\n".join(extra))
    except Exception as exc:
        log.warning("Advisor call failed: %s", exc)
        return f"❌ Advisor call failed: {exc}"
    return f"🧭 Advisor ({backend_id}/{model}):\n{advice or '(empty answer)'}"
