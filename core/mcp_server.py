"""
Blob Assistant — MCP server: lets other agents (Claude Code, Codex, OpenCode, pi, Hermes …) use Blob Assistant's own
tools — desktop apps and windows, screenshots, Blender, image generation, the browser — through the Model Context
Protocol.

Transport: Streamable HTTP at `POST /mcp` on the running app (JSON responses, no server-initiated stream), plus
`scripts/blob_mcp.py`, a stdio bridge for clients that only start local commands.

Off by default. When turned on (Settings → Add-ons → MCP server) every request needs `Authorization: Bearer <token>`;
the token is kept encrypted and also written to `~/.my_assistant/mcp_token` (owner-only) for the stdio bridge. Which
tool groups are offered is configurable; file and shell tools are left out by default because the calling agent has
its own. Calls go through the same approval rules as Blob Assistant's own agent (dangerous commands, sandbox exits …):
approvals appear in Blob Assistant's window.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import secrets
from pathlib import Path
from typing import Any

from config.settings import settings
from core.version import PRODUCT_NAME, __version__

log = logging.getLogger("my_assistant.mcp_server")

PROTOCOL_VERSIONS = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]
DEFAULT_GROUPS = ["desktop", "gui_vision", "blender", "image", "browser"]
# Never offered: the calling agent has its own files/shell, and messaging people or running unattended tasks in the
# user's name stays inside Blob Assistant
NEVER_GROUPS = ("files", "shell", "mcp", "contacts")
TOKEN_KV = "mcp_server_token"
SCOPE = "mcp:server"

INSTRUCTIONS = (
    "Blob Assistant runs on this computer and offers tools for desktop apps and windows (launch, focus, place, "
    "read UI trees, screenshots, computer use), Blender (inspect, run Python, render, viewport capture, offline API "
    "docs), local image generation/editing (ComfyUI) and a controllable browser. Prefer an app's own API/scripting "
    "tools over clicking. Actions that need approval wait for the user in Blob Assistant's window."
)


def token_file() -> Path:
    return Path(settings.get("mcp_server.token_file", "~/.my_assistant/mcp_token")).expanduser()


def enabled() -> bool:
    return bool(settings.get("mcp_server.enabled", False))


def groups() -> list[str]:
    g = settings.get("mcp_server.groups", DEFAULT_GROUPS)
    return [str(x) for x in (g if isinstance(g, list) else DEFAULT_GROUPS)]


def get_token(db: Any, *, create: bool = False) -> str:
    tok = str(db.get_kv(TOKEN_KV, "") or "")
    if not tok and create:
        tok = rotate_token(db)
    return tok


def rotate_token(db: Any) -> str:
    tok = "blob_" + secrets.token_urlsafe(32)
    db.set_kv(TOKEN_KV, tok, encrypt=True)
    _write_token_file(tok)
    return tok


def _write_token_file(tok: str) -> None:
    p = token_file()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(p), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(tok + "\n")
        os.chmod(str(p), 0o600)
    except OSError as exc:
        log.warning("Could not write MCP token file %s: %s", p, exc)


def remove_token_file() -> None:
    try:
        token_file().unlink(missing_ok=True)
    except OSError:
        pass


def exposed_specs() -> list[Any]:
    from capabilities.registry import registry
    from core.router import _usable

    allowed = set(groups()) - set(NEVER_GROUPS)
    excluded = {str(x) for x in (settings.get("mcp_server.exclude_tools", []) or [])}
    # Tools that only make sense inside Blob Assistant's own chats
    excluded |= {
        "ask_user", "wait_for_condition", "manage_tasks", "render_ui_widget", "prune_context", "load_tools",
        "spawn_subagent", "spawn_subagents_parallel", "send_agent_message", "list_project_agents",
        "request_secret_input", "ask_advisor", "save_skill", "load_skill", "schedule_task",
    }
    specs = [s for s in registry.list_tools(sorted(allowed)) if s.name not in excluded]
    return _usable(specs)


def tool_list() -> list[dict[str, Any]]:
    out = []
    for s in exposed_specs():
        fn = s.to_ollama_schema().get("function", {})
        params = fn.get("parameters") or {"type": "object", "properties": {}}
        out.append({"name": s.name, "description": (fn.get("description") or "")[:4000], "inputSchema": params})
    return out


def _rpc_result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _rpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _image_block(path: str) -> dict[str, Any] | None:
    p = Path(path)
    mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}.get(
        p.suffix.lower()
    )
    try:
        if mime and p.is_file() and p.stat().st_size <= 5 * 1024 * 1024:
            return {"type": "image", "data": base64.b64encode(p.read_bytes()).decode("ascii"), "mimeType": mime}
    except OSError:
        return None
    return None


class MCPServer:
    def __init__(self, runtime: Any) -> None:
        self.rt = runtime

    def _ctx(self) -> Any:
        from capabilities.registry import ToolContext

        orch = self.rt.orchestrator
        ws = str(settings.get("mcp_server.workspace", "") or "")
        return ToolContext(
            db=self.rt.db,
            bus=self.rt.bus,
            vram=getattr(orch, "vram", None),
            llm_factory=getattr(orch, "llm_factory", None),
            channel_manager=getattr(orch, "channel_manager", None),
            persona_id="age",
            scope=SCOPE,
            workspace_dir=str(Path(ws).expanduser()) if ws else "",
            sender_id="mcp",
            is_admin=True,
            # The calling agent is an outside (online) model: the contacts wall treats it as one
            active_backend="mcp",
            approvals=getattr(orch, "approvals", None),
            permission_mode="auto",
            allowed_groups=groups(),
            user_request="(call from an external agent over MCP)",
        )

    async def _call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        from capabilities.registry import registry, tool_requires_approval

        allowed = {s.name for s in exposed_specs()}
        if name not in allowed:
            return {"content": [{"type": "text", "text": f"Unknown or disabled tool: {name}"}], "isError": True}
        ctx = self._ctx()
        need, reason = tool_requires_approval(name, args, "auto", ctx)
        if need:
            gate = ctx.approvals
            if gate is None:
                return {"content": [{"type": "text", "text": f"Needs the user's approval, which is unavailable: {reason}"}], "isError": True}
            ok = await gate.request_approval("age", name, args, reason=f"[MCP] {reason}")
            if not ok:
                return {"content": [{"type": "text", "text": "The user rejected this action or approval timed out."}], "isError": True}
        try:
            self.rt.db.log_audit(SCOPE, "mcp_call", name, {"args": {k: str(v)[:120] for k, v in (args or {}).items()}})
        except Exception:
            pass
        res = await registry.execute(name, args or {}, ctx)
        content: list[dict[str, Any]] = [{"type": "text", "text": res.to_llm_string() or "(no output)"}]
        if res.attachment:
            img = _image_block(str(res.attachment))
            if img:
                content.append(img)
            else:
                content.append({"type": "text", "text": f"File: {res.attachment}"})
        return {"content": content, "isError": res.kind == "error"}

    async def handle(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            return _rpc_error(None, -32600, "Invalid Request")
        method = str(msg.get("method") or "")
        req_id = msg.get("id")
        is_notification = "id" not in msg
        params = msg.get("params") or {}
        try:
            if method == "initialize":
                asked = str(params.get("protocolVersion") or "")
                ver = asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
                return _rpc_result(
                    req_id,
                    {
                        "protocolVersion": ver,
                        "capabilities": {"tools": {"listChanged": False}},
                        "serverInfo": {"name": "blob-assistant", "title": PRODUCT_NAME, "version": __version__},
                        "instructions": INSTRUCTIONS,
                    },
                )
            if method.startswith("notifications/"):
                return None
            if method == "ping":
                return _rpc_result(req_id, {})
            if method == "tools/list":
                return _rpc_result(req_id, {"tools": tool_list()})
            if method == "tools/call":
                name = str(params.get("name") or "")
                args = params.get("arguments") or {}
                if not isinstance(args, dict):
                    return _rpc_error(req_id, -32602, "arguments must be an object")
                return _rpc_result(req_id, await self._call_tool(name, args))
            if method in ("resources/list", "prompts/list"):
                return _rpc_result(req_id, {method.split("/")[0]: []})
            if is_notification:
                return None
            return _rpc_error(req_id, -32601, f"Method not found: {method}")
        except Exception as exc:
            log.exception("MCP request %s failed", method)
            return None if is_notification else _rpc_error(req_id, -32603, f"{type(exc).__name__}: {exc}")

    async def handle_body(self, body: Any) -> Any:
        if isinstance(body, list):
            out = [r for r in [await self.handle(m) for m in body] if r is not None]
            return out or None
        return await self.handle(body)


def client_snippets(port: int, token: str) -> dict[str, str]:
    import sys

    from config.settings import PROJECT_ROOT

    url = f"http://127.0.0.1:{port}/mcp"
    bridge = str(Path(PROJECT_ROOT) / "scripts" / "blob_mcp.py")
    py = sys.executable or "python3"
    return {
        "url": url,
        "claude_code": f'claude mcp add --transport http blob {url} --header "Authorization: Bearer {token}"',
        "codex": f'[mcp_servers.blob]\ncommand = "{py}"\nargs = ["{bridge}", "--url", "{url}"]',
        "opencode": json.dumps({"mcp": {"blob": {"type": "local", "command": [py, bridge, "--url", url]}}}, indent=2),
        "stdio": f"{py} {bridge} --url {url}",
    }
