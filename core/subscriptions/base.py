"""
Blob Assistant — subscription sign-in: the adapter interface.

A subscription adapter knows one provider's *official* sign-in flow and how to call its models with the tokens it
gets. Adapters never pretend to be another program: every request identifies itself as Blob Assistant where the
provider's flow allows a client to name itself.

Two sign-in flows exist:
  * "browser" — OAuth authorization code + PKCE with a loopback redirect (`http://localhost:<port>/<path>`). When
    the browser runs on another device the user pastes the final redirect URL instead.
  * "device"  — OAuth device authorization (RFC 8628): the user opens a URL and types a short code. Works from any
    device, nothing to paste.
"""

from __future__ import annotations

import time
from typing import Any

import httpx

from core.llm.base import LLMBackend


class SubscriptionError(RuntimeError):
    """A sign-in or token problem the user can act on (message is shown in the UI)."""


class ReauthRequired(SubscriptionError):
    """The saved sign-in no longer works (revoked / refresh token expired): the user must sign in again."""


class SubscriptionAdapter:
    id: str = ""
    name: str = ""
    #: "browser" or "device"
    flow: str = "browser"
    #: which plans include the access, shown under the button
    plan_hint: str = ""
    #: shown before sign-in (data use, limits …); empty for none
    notice: str = ""
    #: provider page about using the subscription in other apps
    docs_url: str = ""
    #: model catalogue used until the live list is fetched
    default_models: list[dict[str, Any]] = []
    effort_levels: list[dict[str, Any]] | None = None

    # ── browser (authorization code + PKCE) flow ─────────────────────────
    redirect_host: str = "127.0.0.1"
    #: loopback ports to try in order; 0 = any free port
    redirect_ports: tuple[int, ...] = (0,)
    redirect_path: str = "/auth/callback"

    async def prepare_login(self, mgr: Any, *, fresh: bool = False) -> dict[str, Any]:
        """Per-attempt context (nonce, saved registration …) shared by authorize_url and exchange_code."""
        return {}

    def authorize_url(self, *, state: str, code_challenge: str, redirect_uri: str, ctx: dict[str, Any]) -> str:
        raise NotImplementedError

    async def exchange_code(
        self,
        http: httpx.AsyncClient,
        *,
        code: str,
        code_verifier: str,
        redirect_uri: str,
        params: dict[str, str],
        ctx: dict[str, Any],
    ) -> dict[str, Any]:
        """Tokens to store. Keys starting with "_" are not stored; they are passed to the UI (e.g. "_welcome")."""
        raise NotImplementedError

    # ── device flow ───────────────────────────────────────────────────────

    async def device_start(self, http: httpx.AsyncClient) -> dict[str, Any]:
        """Return {device_code, user_code, verification_uri, verification_uri_complete?, interval, expires_in}."""
        raise NotImplementedError

    async def device_poll(self, http: httpx.AsyncClient, device: dict[str, Any]) -> dict[str, Any] | None:
        """Tokens when the user finished, None while still pending. Raise SubscriptionError on denial/expiry."""
        raise NotImplementedError

    # ── tokens ────────────────────────────────────────────────────────────

    def signed_in(self, tokens: dict[str, Any] | None) -> bool:
        return bool(tokens and (tokens.get("access_token") or tokens.get("refresh_token")))

    async def sign_out(self, http: httpx.AsyncClient, tokens: dict[str, Any]) -> dict[str, Any]:
        """Revoke what can be revoked; return what to keep for a later sign-in ({} = forget everything)."""
        return {}

    def needs_refresh(self, tokens: dict[str, Any]) -> bool:
        exp = float(tokens.get("expires_at") or 0)
        return bool(exp) and exp <= time.time()

    async def refresh(self, http: httpx.AsyncClient, tokens: dict[str, Any]) -> dict[str, Any]:
        raise ReauthRequired(f"{self.name}: please sign in again.")

    def account_label(self, tokens: dict[str, Any]) -> str:
        return str(tokens.get("account_label") or tokens.get("email") or "Signed in")

    # ── calling models ────────────────────────────────────────────────────

    def build_backend(self, tokens: dict[str, Any], model: str) -> LLMBackend:
        raise NotImplementedError

    def runtime_key(self, tokens: dict[str, Any]) -> str:
        """Changes whenever build_backend must build a new client (new access token, new endpoint)."""
        return str(tokens.get("access_token") or "")

    async def list_models(self, http: httpx.AsyncClient, tokens: dict[str, Any]) -> list[dict[str, Any]]:
        return list(self.default_models)

    # ── public description for the UI ────────────────────────────────────

    def describe(self) -> dict[str, Any]:
        return {
            "flow": self.flow,
            "plan_hint": self.plan_hint,
            "notice": self.notice,
            "docs_url": self.docs_url,
        }


def token_response_error(resp: httpx.Response) -> str:
    try:
        data = resp.json()
    except Exception:
        return f"HTTP {resp.status_code}: {resp.text[:200]}"
    if isinstance(data, dict):
        err = data.get("error")
        desc = data.get("error_description") or data.get("message")
        if isinstance(err, dict):
            desc = desc or err.get("message")
            err = err.get("code") or err.get("type")
        return f"{err or resp.status_code}: {desc or ''}".strip().rstrip(":")
    return f"HTTP {resp.status_code}"
