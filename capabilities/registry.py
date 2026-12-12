"""
Blob Assistant — Capability & Tool Registry.
Supports tool groups, risk classification, dynamic MCP tool registration,
and clean runtime context injection.
"""

from __future__ import annotations

import asyncio
import contextvars
import inspect
import logging
from dataclasses import dataclass, field
from typing import Any, Callable

from core.models import ToolResult

log = logging.getLogger("my_assistant.tools")

# Active project folder of the tool call being executed. Relative paths given by the model are
# resolved against it (not against the daemon's own working directory).
CURRENT_WORKSPACE: contextvars.ContextVar[str] = contextvars.ContextVar("my_assistant_workspace", default="")
# Backend of the model whose tool call is running ("ollama" = local); commands use it to pick the sandbox rules
CURRENT_BACKEND: contextvars.ContextVar[str] = contextvars.ContextVar("my_assistant_backend", default="")


@dataclass
class ToolContext:
    db: Any
    bus: Any
    vram: Any
    llm_factory: Any
    channel_manager: Any = None
    persona_id: str = "ass"
    scope: str = "persona:ass"
    workspace_dir: str = ""
    sender_id: str = "owner"
    is_admin: bool = True
    approvals: Any = None
    permission_mode: str = "auto"
    active_backend: str = ""
    active_model: str = ""
    target_lang: str = "tr"
    # Max characters one tool result may use in the model context (0 = tool default).
    # Tools paginate/trim to this and say so explicitly.
    output_budget_chars: int = 0
    # Tool groups this persona may use (for `load_tools`)
    allowed_groups: list[str] = field(default_factory=list)
    # The user's request for this turn and the latest tool errors (used by `ask_advisor`)
    user_request: str = ""
    recent_errors: list[str] = field(default_factory=list)
    # Chat session of this turn and, when the turn was started by another agent's message, its chain
    # ({"chain_id", "hop", "from_session"}) — used by agent-to-agent messaging
    session_id: str = ""
    agent_chain: dict[str, Any] = field(default_factory=dict)
    # Outside content read during this turn (web pages, other people's messages, MCP results …): while not empty,
    # outbound actions need the user's approval (see capabilities/outbound_guard.py). Shared with sub-agents.
    taint: list[str] = field(default_factory=list)


MUTATING_APPROVAL_TOOLS: set[str] = {
    "write_file",
    "append_file",
    "patch_file",
    "multi_edit_file",
    "file_ops",
    "run_shell",
    "git_write",
    "process_manager",
    "blender_exec_python",
    "blob_matter_action",
    "call_local_api",
    "launch_local_app",
    "launch_app",
    "close_app",
    "gui_computer_use",
}

_READONLY_SUBACTIONS: dict[str, set[str]] = {
    "file_ops": {"stat"},
    "process_manager": {"list", "logs"},
    "blob_matter_action": {"describe", "scene_summary", "inspect", "list_presets", "list_operators"},
}


def tool_requires_approval(
    tool_name: str, args: dict[str, Any] | None, permission_mode: str = "auto", ctx: "ToolContext | None" = None
) -> tuple[bool, str]:
    """
    Single authoritative security approval check shared by BOTH the main Orchestrator
    AND isolated Subagents (so subagents can NEVER bypass dangerous-command or Manual-mode gates!).
    """
    from capabilities import outbound_guard
    from capabilities.system_tools import is_dangerous_shell_command

    mode = (permission_mode or "auto").strip().lower()
    a = args if isinstance(args, dict) else {}
    sub_act = str(a.get("action") or "").strip().lower()

    # Outbound guard: after outside content was read, anything that sends data out needs the user's OK
    spec = registry.get(tool_name)
    need, why = outbound_guard.check(tool_name, a, ctx, getattr(spec, "group", "") or "")
    if need:
        return True, why

    # Saving a skill changes how every future chat behaves: always ask
    if tool_name == "save_skill":
        return True, f"Save skill `{a.get('name', '')}` ({a.get('scope') or 'user'}): {str(a.get('description', ''))[:140]}"

    # A scheduled task acts later without anyone watching: setting one up (or re-enabling it) always asks
    if tool_name == "schedule_task" and sub_act in ("create", "resume"):
        if sub_act == "resume":
            return True, f"Resume scheduled task `{a.get('task_id', '')}`"
        return True, (
            f"Schedule `{a.get('name') or ''}` ({a.get('schedule', '')}"
            f"{', send to ' + str(a.get('deliver')) if a.get('deliver') and a.get('deliver') != 'chat' else ''}): "
            f"{str(a.get('prompt', ''))[:160]}"
        )

    if tool_name == "schedule_contact_message" and sub_act in ("create", "resume"):
        if sub_act == "resume":
            return True, f"Resume timed message `{a.get('task_id', '')}`"
        kind = "AI-generated timed message" if str(a.get("mode") or "").lower() == "ai" else "Fixed timed message"
        return True, (
            f"{kind} to `{a.get('name') or ''}` ({a.get('schedule', '')}): "
            f"{str(a.get('text', ''))[:160]}"
        )

    # 0. Leaving the sandbox always needs the user's OK (Plan mode never gets here: shell tools are removed)
    if tool_name in ("run_shell", "process_manager") and str(a.get("sandbox", "")).strip().lower() in ("false", "0", "no", "off"):
        from capabilities import sandbox as sbx

        if sbx.status().get("active") and (tool_name == "run_shell" or sub_act == "start"):
            return True, f"Run OUTSIDE the sandbox (full access to your files): `{str(a.get('command', ''))[:160]}`"

    # 1. Always guard dangerous shell commands & recursive deletions EVEN in `auto` mode
    if tool_name == "run_shell":
        cmd_str = str(a.get("command", ""))
        if is_dangerous_shell_command(cmd_str):
            return True, f"Dangerous shell command requires approval: `{cmd_str[:160]}`"
        if mode == "manual":
            return True, f"Manual mode command approval required: `{cmd_str[:160]}`"
        return False, ""

    if tool_name == "process_manager" and sub_act == "start":
        cmd_str = str(a.get("command", ""))
        if is_dangerous_shell_command(cmd_str):
            return True, f"Dangerous background command requires approval: `{cmd_str[:160]}`"
        if mode == "manual":
            return True, f"Manual mode approval required to start process: `{cmd_str[:140]}`"
        return False, ""

    if tool_name == "file_ops" and sub_act == "delete" and bool(a.get("recursive")):
        return True, f"Recursive delete requires approval: `{a.get('path', '')}`"

    # 2. In `manual` mode, require explicit user approval for ALL mutating tools (excluding read-only sub-actions)
    if mode == "manual" and tool_name in MUTATING_APPROVAL_TOOLS:
        if sub_act and sub_act in _READONLY_SUBACTIONS.get(tool_name, set()):
            return False, ""
        detail = str(a.get("path") or a.get("target") or a.get("command") or sub_act or "")[:120]
        return True, f"Manual mode approval required for `{tool_name}`" + (f" ({detail})" if detail else "")

    return False, ""


# Parameter names models were trained on (Claude Code / OpenCode / Codex style) → our canonical names.
# Only applied when the given name is NOT a real parameter of the tool and the canonical one is.
_PARAM_ALIASES: dict[str, tuple[str, ...]] = {
    "path": ("file_path", "filepath", "filename", "file", "dir", "directory", "folder"),
    "target": ("old_string", "old_str", "old_text", "search", "find", "original"),
    "replacement": ("new_string", "new_str", "new_text", "replace", "replace_with"),
    "command": ("cmd", "shell_command", "script"),
    "content": ("text", "contents", "file_content", "data", "body"),
    "pattern": ("regex", "glob", "search_pattern"),
    "query": ("q", "search_query", "keywords"),
    "start_line": ("offset", "line_start", "from_line", "start"),
    "end_line": ("line_end", "to_line", "end"),
    "root": ("path", "dir", "directory", "base_dir", "cwd"),
    "cwd": ("workdir", "working_directory", "dir"),
    "url": ("link", "href", "uri"),
    "replace_all": ("all", "global"),
}


def _coerce_value(value: Any, ptype: str) -> Any:
    """Light type coercion for values local models often send as strings."""
    import json as _json

    if ptype == "integer" and isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    if ptype == "integer" and isinstance(value, float) and value.is_integer():
        return int(value)
    if ptype == "number" and isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return value
    if ptype == "boolean" and isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "1", "yes", "on"):
            return True
        if low in ("false", "0", "no", "off", ""):
            return False
    if ptype in ("array", "object") and isinstance(value, str) and value.strip()[:1] in ("[", "{"):
        try:
            return _json.loads(value)
        except Exception:
            return value
    return value


def normalize_tool_args(spec: "ToolSpec", sig: inspect.Signature, args: dict[str, Any] | None) -> tuple[dict[str, Any], list[str], str]:
    """
    Map aliased parameter names, coerce simple types, and report problems clearly.
    Returns (kwargs, warnings, error). Unknown parameters are dropped with a visible warning
    (instead of silently) so the model learns the right names; truly missing required ones are an error.
    """
    raw = dict(args or {}) if isinstance(args, dict) else {}
    params = sig.parameters
    valid = [p for p in params if p != "ctx"]
    has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    out: dict[str, Any] = {}
    unknown: list[str] = []
    renamed: list[str] = []

    for key, val in raw.items():
        if key in valid or has_varkw:
            out[key] = val
    for key, val in raw.items():
        if key in valid or has_varkw:
            continue
        if key == "limit" and "end_line" in valid and "start_line" in valid and "end_line" not in out:
            try:
                start = int(out.get("start_line") or raw.get("offset") or 1)
                out["end_line"] = start + int(val) - 1
                renamed.append("limit→end_line")
                continue
            except (TypeError, ValueError):
                pass
        canonical = next(
            (c for c, aliases in _PARAM_ALIASES.items() if key in aliases and c in valid and c not in out),
            None,
        )
        if canonical:
            out[canonical] = val
            renamed.append(f"{key}→{canonical}")
        else:
            unknown.append(key)

    for pname, pdef in (spec.parameters or {}).items():
        if pname in out and isinstance(pdef, dict) and pdef.get("type"):
            out[pname] = _coerce_value(out[pname], str(pdef["type"]))

    def _sig_line() -> str:
        parts = []
        for pname, pdef in (spec.parameters or {}).items():
            ptype = pdef.get("type", "any") if isinstance(pdef, dict) else "any"
            req = " (required)" if isinstance(pdef, dict) and pdef.get("required") else ""
            parts.append(f"{pname}: {ptype}{req}")
        return ", ".join(parts) or "(no parameters)"

    missing = []
    for pname, pdef in (spec.parameters or {}).items():
        if not (isinstance(pdef, dict) and pdef.get("required")) or pname in out:
            continue
        p_obj = params.get(pname)
        if p_obj is not None and p_obj.default is inspect.Parameter.empty:
            missing.append(pname)
    if missing:
        return out, [], (
            f"❌ `{spec.name}` is missing required parameter(s): {', '.join(missing)}. "
            f"Valid parameters: {_sig_line()}."
            + (f" Ignored unknown parameter(s): {', '.join(unknown)}." if unknown else "")
        )

    warnings: list[str] = []
    if unknown:
        warnings.append(
            f"⚠️ Ignored unknown parameter(s) for `{spec.name}`: {', '.join(unknown)}. Valid parameters: {_sig_line()}."
        )
    return out, warnings, ""


@dataclass
class ToolSpec:
    name: str
    description: str
    group: str  # files | shell | desktop | gui_vision | browser | blender | image | web | contacts | memory | mcp
    parameters: dict[str, Any]
    func: Callable[..., Any]
    risk: str = "safe"  # safe | moderate | dangerous
    timeout: int = 45
    keywords: list[str] = field(default_factory=list)

    def to_ollama_schema(self) -> dict[str, Any]:
        props: dict[str, Any] = {}
        required: list[str] = []
        for pname, pdef in self.parameters.items():
            clean = {k: v for k, v in pdef.items() if k != "required"}
            props[pname] = clean
            if pdef.get("required"):
                required.append(pname)
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {
                    "type": "object",
                    "properties": props,
                    "required": required,
                },
            },
        }


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        self._tools[spec.name] = spec

    def unregister_prefix(self, prefix: str) -> None:
        for k in [name for name in self._tools if name.startswith(prefix)]:
            self._tools.pop(k, None)

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def list_tools(self, groups: list[str] | None = None) -> list[ToolSpec]:
        if groups is None:
            return list(self._tools.values())
        allowed = set(groups)
        return [t for t in self._tools.values() if t.group in allowed]

    def schemas_for_groups(self, groups: list[str]) -> list[dict[str, Any]]:
        if not groups:
            return []
        return [t.to_ollama_schema() for t in self.list_tools(groups)]

    async def execute(self, name: str, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        spec = self._tools.get(name)
        if not spec:
            import difflib

            close = difflib.get_close_matches(name or "", list(self._tools.keys()), n=4, cutoff=0.5)
            hint = f" Did you mean: {', '.join(close)}?" if close else ""
            return ToolResult.error(
                f"❌ Unknown tool `{name}`.{hint} Only call tools from your tool list; use `load_tools(query=...)` "
                "to find and enable other tools."
            )

        sig = inspect.signature(spec.func)
        call_kwargs, warnings, error = normalize_tool_args(spec, sig, args)
        if error:
            return ToolResult.error(error)
        from core import contact_wall

        why = contact_wall.check_tool_call(name, spec.group, dict(call_kwargs), ctx)
        if why:
            log.warning("Contacts wall refused %s (backend=%r): %s", name, getattr(ctx, "active_backend", ""), why)
            return ToolResult.error(f"{contact_wall.BLOCKED_TEXT}{why}.")
        if "ctx" in sig.parameters:
            call_kwargs["ctx"] = ctx
        be_token = CURRENT_BACKEND.set(str(getattr(ctx, "active_backend", "") or ""))

        ws_token = CURRENT_WORKSPACE.set(str(getattr(ctx, "workspace_dir", "") or ""))
        try:
            if asyncio.iscoroutinefunction(spec.func):
                raw = await asyncio.wait_for(spec.func(**call_kwargs), timeout=spec.timeout)
            else:
                loop = asyncio.get_running_loop()
                cv_ctx = contextvars.copy_context()
                raw = await asyncio.wait_for(
                    loop.run_in_executor(None, lambda: cv_ctx.run(lambda: spec.func(**call_kwargs))),
                    timeout=spec.timeout,
                )
            result = raw if isinstance(raw, ToolResult) else ToolResult(text=str(raw))
            if warnings:
                result.text = "\n".join(warnings) + "\n" + (result.text or "")
            from capabilities import outbound_guard

            src = outbound_guard.external_source(name, spec.group)
            if src and result.kind != "error":
                outbound_guard.mark(ctx, src)
                result.text = outbound_guard.wrap_external(result.text or "", src)
            return result
        except asyncio.TimeoutError:
            return ToolResult.error(f"⏱️ Tool `{name}` timed out after {spec.timeout}s.")
        except Exception as exc:
            log.error("Tool '%s' failed: %s", name, exc)
            return ToolResult.error(f"❌ Tool `{name}` failed: {type(exc).__name__}: {exc}")
        finally:
            CURRENT_WORKSPACE.reset(ws_token)
            CURRENT_BACKEND.reset(be_token)


registry = ToolRegistry()


def tool(
    *,
    name: str,
    description: str,
    group: str,
    parameters: dict[str, Any] | None = None,
    risk: str = "safe",
    timeout: int = 45,
    keywords: list[str] | None = None,
):
    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        registry.register(
            ToolSpec(
                name=name,
                description=description,
                group=group,
                parameters=parameters or {},
                func=fn,
                risk=risk,
                timeout=timeout,
                keywords=keywords or [],
            )
        )
        return fn

    return decorator
