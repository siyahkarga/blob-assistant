"""
Blob Assistant — Universal MCP (Model Context Protocol) Client.

Loads external MCP servers from `config/mcp.yaml` (stdio JSON-RPC 2.0 or HTTP)
and dynamically registers all their tools under the `mcp` tool group so `/age` (or `/ass`)
can control ANY program with an MCP server (OBS, GIMP, VS Code, GitHub, Spotify, Calendar, etc.).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from typing import Any

import httpx
import yaml

from capabilities.registry import ToolSpec, registry
from config.settings import MCP_CONFIG_PATH

log = logging.getLogger("my_assistant.mcp")


def _expand_env(val: str) -> str:
    return re.sub(r"\$\{(\w+)\}", lambda m: os.environ.get(m.group(1), ""), str(val))


class StdioMCPConnection:
    def __init__(self, name: str, command: list[str], env: dict[str, str] | None = None) -> None:
        self.name = name
        self.command = command
        self.env = {**os.environ, **{k: _expand_env(v) for k, v in (env or {}).items()}}
        self._proc: asyncio.subprocess.Process | None = None
        self._req_id = 0
        self._lock = asyncio.Lock()

    async def start(self) -> bool:
        try:
            self._proc = await asyncio.create_subprocess_exec(
                *self.command,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=self.env,
            )
            await self.rpc(
                "initialize",
                {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "Blob Assistant", "version": "1.0"},
                },
            )
            return True
        except Exception as exc:
            log.warning("MCP stdio '%s' failed to start: %s", self.name, exc)
            return False

    async def rpc(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self._proc or not self._proc.stdin or not self._proc.stdout:
            raise RuntimeError(f"MCP server '{self.name}' is not running")
        async with self._lock:
            self._req_id += 1
            req = {"jsonrpc": "2.0", "id": self._req_id, "method": method, "params": params or {}}
            self._proc.stdin.write((json.dumps(req) + "\n").encode("utf-8"))
            await self._proc.stdin.drain()
            raw = await asyncio.wait_for(self._proc.stdout.readline(), timeout=30.0)
            return json.loads(raw.decode("utf-8", errors="replace"))

    async def list_tools(self) -> list[dict[str, Any]]:
        res = await self.rpc("tools/list")
        return (res.get("result") or {}).get("tools", [])

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> str:
        res = await self.rpc("tools/call", {"name": tool_name, "arguments": arguments})
        content = (res.get("result") or {}).get("content", [])
        if isinstance(content, list):
            parts = [c.get("text", str(c)) for c in content if isinstance(c, dict)]
            return "\n".join(parts) or json.dumps(res)
        return json.dumps(res, ensure_ascii=False)

    async def close(self) -> None:
        if self._proc and self._proc.returncode is None:
            self._proc.terminate()
            try:
                await asyncio.wait_for(self._proc.wait(), timeout=4)
            except Exception:
                self._proc.kill()


class HTTPMCPConnection:
    def __init__(self, name: str, url: str) -> None:
        self.name = name
        self.url = url.rstrip("/")
        self._req_id = 0

    async def start(self) -> bool:
        return bool(self.url)

    async def rpc(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._req_id += 1
        async with httpx.AsyncClient(timeout=30.0) as client:
            r = await client.post(
                self.url,
                json={"jsonrpc": "2.0", "id": self._req_id, "method": method, "params": params or {}},
            )
            r.raise_for_status()
            return r.json()

    async def list_tools(self) -> list[dict[str, Any]]:
        res = await self.rpc("tools/list")
        return (res.get("result") or {}).get("tools", [])

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> str:
        res = await self.rpc("tools/call", {"name": tool_name, "arguments": arguments})
        content = (res.get("result") or {}).get("content", [])
        if isinstance(content, list):
            return "\n".join(c.get("text", str(c)) for c in content if isinstance(c, dict))
        return json.dumps(res, ensure_ascii=False)

    async def close(self) -> None:
        return None


class MCPManager:
    def __init__(self) -> None:
        self._connections: dict[str, Any] = {}

    async def start_all(self) -> int:
        if not MCP_CONFIG_PATH.exists():
            return 0
        cfg = yaml.safe_load(MCP_CONFIG_PATH.read_text(encoding="utf-8")) or {}
        servers = cfg.get("servers") or {}
        registered = 0
        for name, scfg in servers.items():
            if not isinstance(scfg, dict) or not scfg.get("enabled", False):
                continue
            transport = scfg.get("transport", "stdio")
            conn = (
                HTTPMCPConnection(name, scfg["url"])
                if transport == "http"
                else StdioMCPConnection(name, scfg.get("command", []), scfg.get("env"))
            )
            if not await conn.start():
                continue
            self._connections[name] = conn
            try:
                tools = await conn.list_tools()
                for t in tools:
                    tname = f"mcp_{name}_{t['name']}"
                    schema_props = (t.get("inputSchema") or {}).get("properties", {})
                    required = set((t.get("inputSchema") or {}).get("required", []))
                    params = {
                        k: {**v, **({"required": True} if k in required else {})}
                        for k, v in schema_props.items()
                    }

                    def _make_caller(c=conn, orig=t["name"]):
                        async def _caller(**kwargs):
                            return await c.call_tool(orig, kwargs)
                        return _caller

                    registry.register(
                        ToolSpec(
                            name=tname,
                            description=f"[MCP:{name}] {t.get('description', orig := t['name'])}",
                            group="mcp",
                            parameters=params,
                            func=_make_caller(),
                            risk="moderate",
                            timeout=60,
                        )
                    )
                    registered += 1
                log.info("MCP server '%s' loaded %d tools", name, len(tools))
            except Exception as exc:
                log.warning("MCP server '%s' tool discovery error: %s", name, exc)
        return registered

    async def stop_all(self) -> None:
        for conn in self._connections.values():
            await conn.close()
        self._connections.clear()
        registry.unregister_prefix("mcp_")
