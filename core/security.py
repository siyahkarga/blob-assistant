"""
Blob Assistant — Request origin guard (ASGI middleware, covers HTTP *and* WebSocket).

The assistant listens on localhost and can run shell commands, so a web page the user happens to visit must
never be able to talk to it:

  * Cross-site WebSocket hijacking — browsers do not apply CORS to WebSockets; a page on evil.com can open
    ws://127.0.0.1:8090/ws. Every WebSocket must come from the app's own origin.
  * Cross-site request forgery — a cross-site form POST (multipart/urlencoded needs no CORS preflight)
    reaches the API. State-changing requests with a foreign Origin are rejected.
  * DNS rebinding — evil.com re-resolving to 127.0.0.1 makes the attacker "same-origin". Only known
    Host names are accepted (localhost, 127.0.0.1, ::1, configured hosts, Tailscale *.ts.net).

Non-browser clients (curl, the dock launcher) send no Origin header and are unaffected; they still need auth.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Callable
from urllib.parse import urlsplit

from config.settings import settings

log = logging.getLogger("my_assistant.security")

_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def _split_host(host_header: str) -> tuple[str, str]:
    """'Host' header → (hostname lowercased, port string or '')."""
    h = (host_header or "").strip().lower()
    if h.startswith("["):  # [::1]:8090
        end = h.find("]")
        return h[1:end], h[end + 2 :] if end >= 0 and len(h) > end + 1 else ""
    if h.count(":") == 1:
        name, port = h.split(":", 1)
        return name, port
    return h, ""


def allowed_hostnames() -> set[str]:
    hosts = set(_LOCAL_HOSTS)
    for h in settings.get("security.allowed_hosts", []) or []:
        if str(h).strip():
            hosts.add(str(h).strip().lower())
    bind = str(settings.get("app.host", "127.0.0.1") or "").strip().lower()
    if bind and bind not in ("0.0.0.0", "::"):
        hosts.add(bind)
    return hosts


def host_allowed(host_header: str) -> bool:
    name, _ = _split_host(host_header)
    if not name:
        return False
    if name in allowed_hostnames():
        return True
    suffixes = settings.get("security.allowed_host_suffixes", [".ts.net"]) or []
    return any(name.endswith(str(sfx).lower()) for sfx in suffixes if str(sfx).startswith("."))


def same_origin(origin: str, host_header: str) -> bool:
    if not origin or origin == "null":
        return False
    try:
        parts = urlsplit(origin)
    except ValueError:
        return False
    o_name = (parts.hostname or "").lower()
    o_port = str(parts.port or ({"http": 80, "https": 443}.get(parts.scheme, "")))
    h_name, h_port = _split_host(host_header)
    if not h_port:
        h_port = o_port if parts.scheme in ("http", "https") else ""
    return bool(o_name) and o_name == h_name and o_port == h_port


def is_proxied(headers: dict[str, str]) -> bool:
    """Request forwarded by a reverse proxy (Tailscale serve, nginx …) — then it is NOT a local user."""
    return any(
        k in headers
        for k in ("x-forwarded-for", "x-forwarded-host", "x-real-ip", "forwarded", "tailscale-user-login", "tailscale-user-name")
    )


def _agent_caller(scope: dict[str, Any]) -> str:
    client = scope.get("client") or ("", 0)
    server = scope.get("server") or ("", 0)
    if str(client[0]) not in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
        return ""
    try:
        from capabilities import sandbox

        return sandbox.agent_peer(int(client[1] or 0), int(server[1] or 0))
    except Exception as exc:  # never lock the owner out because the check itself failed
        log.debug("caller check failed: %s", exc)
        return ""


class OriginGuardMiddleware:
    def __init__(self, app: Callable) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Callable, send: Callable) -> None:
        if scope.get("type") not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers") or []}
        host = headers.get("host", "")
        origin = headers.get("origin", "")
        reason = ""
        if not host_allowed(host):
            reason = f"host not allowed: {host!r}"
        elif (agent := _agent_caller(scope)):
            # Contacts wall: commands an agent started, and Blob Assistant's own tools, never use this server
            reason = f"request from {agent}"
        elif scope["type"] == "websocket":
            if not same_origin(origin, host):
                reason = f"websocket from foreign origin {origin!r}"
        else:
            method = str(scope.get("method") or "GET").upper()
            if method not in _SAFE_METHODS:
                if origin and not same_origin(origin, host):
                    reason = f"{method} from foreign origin {origin!r}"
                elif headers.get("sec-fetch-site") == "cross-site":
                    reason = f"{method} cross-site request"
        if not reason:
            await self.app(scope, receive, send)
            return

        log.warning("Blocked request %s %s — %s", scope["type"], scope.get("path"), reason)
        if scope["type"] == "websocket":
            msg = await receive()
            if msg.get("type") == "websocket.connect":
                await send({"type": "websocket.close", "code": 1008})
            return
        body = json.dumps({"detail": "Request blocked by origin/host protection."}).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 403,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())],
            }
        )
        await send({"type": "http.response.body", "body": body})


SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "SAMEORIGIN",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Permissions-Policy": "geolocation=(), payment=(), usb=()",
}
