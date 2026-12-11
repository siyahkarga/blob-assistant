"""
Blob Assistant — Agent Skills tools: `load_skill` (read a SKILL.md when a task matches it) and `save_skill`
(save a reusable procedure as a new skill — always asks the user first). See core/skills.py.
"""

from __future__ import annotations

from capabilities.registry import ToolContext, tool
from core.models import ToolResult


@tool(
    name="load_skill",
    description=(
        "Read the full instructions of a skill (a saved procedure listed under 'Skills' in your instructions). "
        "Call it before doing a task that matches a skill's description, then follow the instructions. The result "
        "also lists the skill's helper files (scripts, templates) with their folder, ready for read_file/run_shell."
    ),
    group="files",
    risk="safe",
    parameters={"name": {"type": "string", "description": "Exact skill name, e.g. `release-notes`", "required": True}},
    keywords=["skill", "beceri", "yetenek", "procedure", "prosedür", "SKILL.md"],
)
def load_skill(name: str, ctx: ToolContext | None = None) -> ToolResult:
    from core import skills

    ws = (getattr(ctx, "workspace_dir", "") or "") if ctx else ""
    sk = skills.get(name, ws)
    if not sk:
        known = ", ".join(s.name for s in skills.discover(ws)[:30]) or "none installed"
        return ToolResult.error(f"No skill named `{name}`. Available: {known}.")
    files = sk.files()
    parts = [
        f"# Skill `{sk.name}` ({sk.source})",
        f"Folder: {sk.folder}",
        "",
        sk.body()[:40000],
    ]
    if files:
        parts += ["", "Helper files in the skill folder (paths relative to the folder):", *[f"- {f}" for f in files]]
    return ToolResult(text="\n".join(parts))


@tool(
    name="save_skill",
    description=(
        "Save a reusable procedure as a skill (SKILL.md) so future chats can follow it. Use it when the user asks, "
        "or offer it after finishing a multi-step task that is likely to come up again. The user always approves "
        "first. Write `instructions` as clear numbered steps with the exact commands/paths that worked; "
        "`description` says what it does AND when to use it."
    ),
    group="files",
    risk="moderate",
    parameters={
        "name": {"type": "string", "description": "lowercase-with-hyphens, e.g. `deploy-site`", "required": True},
        "description": {"type": "string", "description": "What it does and when to use it (one or two sentences)", "required": True},
        "instructions": {"type": "string", "description": "The procedure in Markdown", "required": True},
        "scope": {"type": "string", "description": "user (all chats, default) | project (only this project folder)"},
        "overwrite": {"type": "boolean", "description": "Replace an existing skill with the same name"},
    },
    keywords=["skill", "beceri", "kaydet", "save skill", "procedure"],
)
def save_skill(
    name: str,
    description: str,
    instructions: str,
    scope: str = "user",
    overwrite: bool = False,
    ctx: ToolContext | None = None,
) -> ToolResult:
    from core import skills

    ws = (getattr(ctx, "workspace_dir", "") or "") if ctx else ""
    try:
        sk = skills.save_skill(
            name, description, instructions,
            scope="project" if str(scope).strip().lower() == "project" else "user",
            workspace_dir=ws, overwrite=bool(overwrite),
        )
    except ValueError as exc:
        return ToolResult.error(f"Skill not saved: {exc}")
    return ToolResult(text=f"✅ Skill `{sk.name}` saved to {sk.path}. New chats see it under Skills; the user can run it with /{sk.name}.")
