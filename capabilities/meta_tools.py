"""
Blob Assistant — `load_tools`: let the model discover and enable tools that were not pre-selected.

Each turn only a focused subset of tools is sent (especially for local models). When the model needs
something outside that subset it calls `load_tools(query=...)`; the orchestrator then adds the matching
tool schemas for the rest of the turn.
"""

from __future__ import annotations

import re
from typing import Any

from capabilities.registry import ToolContext, registry, tool
from core.models import ToolResult


def _score(spec: Any, words: list[str]) -> int:
    hay_name = spec.name.lower()
    hay_desc = (spec.description or "").lower()
    hay_kw = " ".join(spec.keywords or []).lower()
    score = 0
    for w in words:
        if w in hay_name:
            score += 6
        if w in hay_kw:
            score += 3
        if w in hay_desc:
            score += 2
        if w == spec.group:
            score += 4
    return score


@tool(
    name="load_tools",
    description=(
        "Find and enable extra tools that are not in your current tool list (e.g. browser, Blender, desktop, image, "
        "app API tools). Pass a short `query` describing the capability (e.g. 'browser click', 'blender render', "
        "'screenshot window') or exact tool `names`. The matching tools become callable from your next step."
    ),
    group="files",
    risk="safe",
    parameters={
        "query": {"type": "string", "description": "What capability you need, in a few words"},
        "names": {"type": "array", "items": {"type": "string"}, "description": "Exact tool names to enable"},
    },
    keywords=["tool", "araç", "load", "enable", "find tool"],
)
def load_tools(query: str = "", names: list[str] | None = None, ctx: ToolContext | None = None) -> ToolResult:
    allowed = set(ctx.allowed_groups) if ctx and ctx.allowed_groups else None
    specs = [s for s in registry.list_tools() if (allowed is None or s.group in allowed) and s.name != "load_tools"]
    chosen: list[Any] = []
    wanted = [str(n).strip() for n in (names or []) if str(n).strip()]
    by_name = {s.name: s for s in specs}
    for n in wanted:
        if n in by_name and by_name[n] not in chosen:
            chosen.append(by_name[n])
    words = [w for w in re.split(r"[^a-z0-9_çğıöşü]+", (query or "").lower()) if len(w) >= 3]
    if words:
        ranked = sorted(((_score(s, words), s) for s in specs), key=lambda x: x[0], reverse=True)
        for sc, s in ranked:
            if sc <= 0 or len(chosen) >= 8:
                break
            if s not in chosen:
                chosen.append(s)
    if not chosen:
        groups = sorted({s.group for s in specs})
        return ToolResult(
            text=(
                "No matching tools found. Try other words. Available tool groups: "
                + ", ".join(groups)
                + ". Tool names: "
                + ", ".join(sorted(by_name))[:1500]
            ),
            meta={"add_tools": []},
        )
    lines = [f"- {s.name}: {(s.description or '')[:160]}" for s in chosen]
    return ToolResult(
        text="Enabled these tools (callable from your next step):\n" + "\n".join(lines),
        meta={"add_tools": [s.name for s in chosen]},
    )
