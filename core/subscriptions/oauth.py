"""
Blob Assistant — small OAuth helpers for subscription sign-in.

  * PKCE (RFC 7636, S256) and random `state` values.
  * A one-shot loopback callback server (`http://localhost:<port>/<path>`) for browser sign-in. It accepts exactly
    one matching request, answers with a short "you can close this tab" page and stops.
  * Parsing of a redirect URL the user pastes (when the browser is on another device and cannot reach the
    loopback address — e.g. the app is opened over Tailscale on a phone).
  * Unverified JWT claim decoding (only to read the account id / e-mail / expiry the server put in *our own* token).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import secrets
import time
from typing import Any
from urllib.parse import parse_qs, urlsplit

log = logging.getLogger("my_assistant.subscriptions.oauth")


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def pkce_pair() -> tuple[str, str]:
    """(code_verifier, code_challenge) with method S256."""
    verifier = b64url(secrets.token_bytes(48))
    challenge = b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    return verifier, challenge


def random_state(nbytes: int = 24) -> str:
    return b64url(secrets.token_bytes(nbytes))


def jwt_claims(token: str) -> dict[str, Any]:
    """Payload of a JWT without verifying it (used only on tokens the provider just issued to us)."""
    try:
        parts = (token or "").split(".")
        if len(parts) < 2:
            return {}
        pad = "=" * (-len(parts[1]) % 4)
        data = json.loads(base64.urlsafe_b64decode(parts[1] + pad).decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def expires_at(expires_in: Any, *, skew: int = 60, default: int = 3600) -> float:
    """Absolute expiry (epoch seconds) from an `expires_in`, minus a safety margin."""
    try:
        secs = int(float(expires_in))
    except (TypeError, ValueError):
        secs = default
    return time.time() + max(30, secs - skew)


def parse_pasted_redirect(text: str) -> dict[str, str]:
    """
    Accept what a user may paste after signing in on another device:
      - the full redirect URL (`http://localhost:1455/auth/callback?code=…&state=…`)
      - just the query string (`code=…&state=…`)
      - `code#state` (some providers show this on a page)
      - the bare code.
    Returns the query parameters ({"code": …, "state": …, "client_id": …, "error": …}).
    """
    raw = (text or "").strip().strip('"').strip("'")
    if not raw:
        return {}
    query = ""
    if "://" in raw:
        parts = urlsplit(raw)
        query = parts.query or ""
        if not query and parts.fragment:
            query = parts.fragment
    elif "=" in raw and ("code=" in raw or "error=" in raw):
        query = raw.lstrip("?#")
    if query:
        qs = parse_qs(query, keep_blank_values=False)
        return {k: v[0] for k, v in qs.items() if v}
    if "#" in raw:
        code, _, state = raw.partition("#")
        return {"code": code.strip(), "state": state.strip()}
    return {"code": raw}


_DONE_PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>Blob Assistant</title>
<style>body{{font:15px system-ui,sans-serif;background:#111;color:#eee;display:grid;place-items:center;height:100vh;margin:0}}
.c{{max-width:420px;text-align:center}}h1{{font-size:20px}}</style></head>
<body><div class="c"><h1>{title}</h1><p>{text}</p></div></body></html>"""


class LoopbackCallback:
    """
    One-shot HTTP listener on 127.0.0.1:<port> for an OAuth redirect to `http://localhost:<port><path>`.

    `await cb.start()` binds the port (raises OSError if it is taken), `await cb.wait(timeout)` returns the query
    parameters of the first request to `path` whose `state` matches, `cb.close()` stops it.
    """

    def __init__(self, *, port: int = 0, path: str, state: str, host: str = "127.0.0.1") -> None:
        self.port = int(port)
        self.path = path if path.startswith("/") else "/" + path
        self.state = state
        self.host = host
        self._server: asyncio.base_events.Server | None = None
        self._result: asyncio.Future[dict[str, str]] | None = None

    async def start(self) -> None:
        loop = asyncio.get_running_loop()
        if self._result is None:
            self._result = loop.create_future()
        self._server = await asyncio.start_server(self._handle, self.host, self.port)
        if not self.port and self._server.sockets:
            self.port = int(self._server.sockets[0].getsockname()[1])

    def prepare(self) -> None:
        """Create the result future without listening (paste-only mode when no port can be bound)."""
        if self._result is None:
            self._result = asyncio.get_running_loop().create_future()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        status, title, text = "404 Not Found", "Not found", ""
        try:
            line = (await asyncio.wait_for(reader.readline(), timeout=10)).decode("latin-1")
            # Drain headers (we do not need them)
            while True:
                h = await asyncio.wait_for(reader.readline(), timeout=10)
                if not h or h in (b"\r\n", b"\n"):
                    break
            parts = line.split(" ")
            target = parts[1] if len(parts) >= 2 else "/"
            sp = urlsplit(target)
            if parts[0] == "GET" and sp.path == self.path:
                qs = {k: v[0] for k, v in parse_qs(sp.query).items() if v}
                if qs.get("state") != self.state:
                    status, title, text = "400 Bad Request", "Sign-in link expired", "Start the sign-in again in Blob Assistant."
                elif qs.get("error"):
                    status, title = "200 OK", "Sign-in was not completed"
                    text = "You can close this tab and try again in Blob Assistant."
                    if self._result and not self._result.done():
                        self._result.set_result(qs)
                else:
                    status, title, text = "200 OK", "Signed in", "You can close this tab and return to Blob Assistant."
                    if self._result and not self._result.done():
                        self._result.set_result(qs)
        except Exception as exc:  # malformed request — answer and move on
            log.debug("loopback callback: %s", exc)
        body = _DONE_PAGE.format(title=title, text=text).encode("utf-8")
        try:
            writer.write(
                (
                    f"HTTP/1.1 {status}\r\nContent-Type: text/html; charset=utf-8\r\n"
                    f"Content-Length: {len(body)}\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n"
                ).encode("latin-1")
                + body
            )
            await writer.drain()
        except Exception:
            pass
        finally:
            try:
                writer.close()
            except Exception:
                pass

    async def wait(self, timeout: float) -> dict[str, str]:
        assert self._result is not None, "start() first"
        return await asyncio.wait_for(asyncio.shield(self._result), timeout=timeout)

    def deliver(self, params: dict[str, str]) -> bool:
        """Hand over parameters obtained another way (pasted redirect URL)."""
        if self._result and not self._result.done():
            self._result.set_result(params)
            return True
        return False

    def close(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server = None


# ── ID-token signature check (RS256 against the provider's JWKS) ─────────────

def _b64url_int(val: str) -> int:
    pad = "=" * (-len(val) % 4)
    return int.from_bytes(base64.urlsafe_b64decode(val + pad), "big")


def verify_rs256(token: str, jwks: dict[str, Any]) -> dict[str, Any]:
    """Verify a JWT's RS256 signature with a JWKS document; return its claims. Raises ValueError when invalid."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding, rsa

    parts = (token or "").split(".")
    if len(parts) != 3:
        raise ValueError("malformed token")
    pad = "=" * (-len(parts[0]) % 4)
    header = json.loads(base64.urlsafe_b64decode(parts[0] + pad))
    if header.get("alg") != "RS256":
        raise ValueError(f"unexpected token algorithm {header.get('alg')!r}")
    kid = header.get("kid")
    keys = [k for k in (jwks.get("keys") or []) if isinstance(k, dict) and k.get("kty") == "RSA"]
    if kid:
        keys = [k for k in keys if k.get("kid") == kid]
    if not keys:
        raise ValueError("no matching signing key")
    sig_pad = "=" * (-len(parts[2]) % 4)
    signature = base64.urlsafe_b64decode(parts[2] + sig_pad)
    signed = f"{parts[0]}.{parts[1]}".encode("ascii")
    for k in keys:
        pub = rsa.RSAPublicNumbers(_b64url_int(k["e"]), _b64url_int(k["n"])).public_key()
        try:
            pub.verify(signature, signed, padding.PKCS1v15(), hashes.SHA256())
            return jwt_claims(token)
        except InvalidSignature:
            continue
    raise ValueError("signature check failed")
