"""
Blob Assistant — "Sign in with ChatGPT": use a ChatGPT plan (Go/Plus/Pro/Business …) for chats.

Follows OpenAI's open-source token-sharing flow (https://developers.openai.com/siwc/token-sharing-open-source):

  * First sign-in registers Blob Assistant as its own client (`client_id=dynamic_agent_client`,
    `agent_name_hint="Blob Assistant"`, a stable per-install `ext_agent_host_id`). OpenAI returns the issued client id
    in the callback; it is kept and reused for later sign-ins. No other program's identity is used.
  * Authorization code + PKCE (S256) with a loopback redirect on 127.0.0.1 (port 1455, another free port if taken),
    or the user pastes the address the browser ends on.
  * The ID token is checked (RS256 signature against OpenAI's JWKS, issuer, audience, expiry, nonce) and the grant
    must contain `chatgpt.tokens.use.direct`.
  * Inference: `POST https://api.openai.com/v1/responses` with the access token, `store:false`, `stream:true`, no
    unsupported fields; function tools are declared in an `additional_tools` input item.
  * Refresh: rotating refresh token (30 days), access token 1 h. Sign-out revokes the refresh token.
"""

from __future__ import annotations

import logging
import re
import time
import uuid
from typing import Any
from urllib.parse import urlencode

import httpx

from core.llm.openai_compat import OpenAICompatBackend, _ResponsesUnavailable
from core.llm.remote_providers import OPENAI_EFFORT_LEVELS, REMOTE_PROVIDER_MAP
from core.models import ChatResponse
from core.subscriptions.base import ReauthRequired, SubscriptionAdapter, SubscriptionError, token_response_error
from core.subscriptions.oauth import expires_at, jwt_claims, random_state, verify_rs256

log = logging.getLogger("my_assistant.subscriptions.chatgpt")

ISSUER = "https://auth.openai.com"
AUTHORIZE_URL = f"{ISSUER}/api/accounts/authorize"
TOKEN_URL = f"{ISSUER}/api/accounts/oauth/token"
REVOKE_URL = f"{ISSUER}/api/accounts/oauth/revoke"
JWKS_URL = f"{ISSUER}/.well-known/jwks.json"
RESOURCE = "https://api.openai.com/v1"
API_BASE = "https://api.openai.com/v1"
DYNAMIC_CLIENT_ID = "dynamic_agent_client"
AGENT_NAME = "Blob Assistant"
DIRECT_SCOPE = "chatgpt.tokens.use.direct"
SCOPE = f"openid profile email offline_access resource.invoke {DIRECT_SCOPE}"
USAGE_URL = "https://chatgpt.com/settings/usage"
HOST_ID_KEY = "subscriptions.chatgpt.host_id"
_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)

# Refresh-token errors after which only a new sign-in helps (OpenAI "Errors and recovery")
_DEAD_REFRESH = (
    "invalid_grant",
    "invalid_refresh_token",
    "token_expired",
    "refresh_token_expired",
    "refresh_token_invalidated",
    "refresh_token_reused",
)


class ChatGPTAdapter(SubscriptionAdapter):
    id = "chatgpt"
    name = "ChatGPT"
    flow = "browser"
    plan_hint = "ChatGPT Go, Plus, Pro or Business (Business: your admin must allow it)"
    notice = (
        "Blob Assistant will use your ChatGPT plan's usage. The limit is shared with ChatGPT and other apps; "
        "you can see and cap it in ChatGPT settings → Usage."
    )
    docs_url = "https://help.openai.com/en/articles/20001542"
    usage_url = USAGE_URL
    signin_label = "Continue with ChatGPT"
    redirect_host = "127.0.0.1"
    redirect_ports = (1455, 0)
    redirect_path = "/auth/callback"

    def __init__(self) -> None:
        spec = REMOTE_PROVIDER_MAP.get(self.id) or {}
        self.default_models = list(spec.get("default_models") or [])
        self.effort_levels = list(spec.get("effort_levels") or OPENAI_EFFORT_LEVELS)
        self._jwks: dict[str, Any] | None = None
        self._jwks_at = 0.0

    def describe(self) -> dict[str, Any]:
        d = super().describe()
        d.update({"signin_label": self.signin_label, "usage_url": self.usage_url})
        return d

    # ── helpers ───────────────────────────────────────────────────────────

    @staticmethod
    def host_id(mgr: Any) -> str:
        """Stable per-installation agent host id (`urn:uuid:…`), created once and kept."""
        db = getattr(mgr, "_db", None)
        val = str(db.get_kv(HOST_ID_KEY, "") or "") if db is not None else ""
        if not _UUID_RE.match(val):
            val = str(uuid.uuid4())
            if db is not None:
                db.set_kv(HOST_ID_KEY, val)
        return f"urn:uuid:{val.lower()}"

    async def _jwks_doc(self, http: httpx.AsyncClient, *, force: bool = False) -> dict[str, Any]:
        if self._jwks is None or force or time.time() - self._jwks_at > 3600:
            r = await http.get(JWKS_URL, headers={"Accept": "application/json"})
            r.raise_for_status()
            self._jwks = r.json()
            self._jwks_at = time.time()
        return self._jwks or {}

    async def _validated_claims(self, http: httpx.AsyncClient, id_token: str, *, client_id: str, nonce: str) -> dict[str, Any]:
        try:
            try:
                claims = verify_rs256(id_token, await self._jwks_doc(http))
            except ValueError:
                claims = verify_rs256(id_token, await self._jwks_doc(http, force=True))  # keys may have rotated
        except (ValueError, httpx.HTTPError) as exc:
            raise SubscriptionError(f"ChatGPT: the sign-in could not be verified ({exc}). Try again.") from exc
        aud = claims.get("aud")
        auds = aud if isinstance(aud, list) else [aud]
        if claims.get("iss") != ISSUER or client_id not in auds:
            raise SubscriptionError("ChatGPT: the sign-in answer was not issued for Blob Assistant. Try again.")
        if float(claims.get("exp") or 0) < time.time() - 120:
            raise SubscriptionError("ChatGPT: the sign-in answer has expired. Try again.")
        if nonce and claims.get("nonce") != nonce:
            raise SubscriptionError("ChatGPT: the sign-in answer did not match this attempt. Try again.")
        return claims

    @staticmethod
    def _registration(tokens: dict[str, Any] | None) -> dict[str, Any]:
        t = tokens or {}
        return {k: t[k] for k in ("client_id", "sub", "email") if t.get(k)}

    # ── sign-in ───────────────────────────────────────────────────────────

    async def prepare_login(self, mgr: Any, *, fresh: bool = False) -> dict[str, Any]:
        saved = {} if fresh else (mgr.tokens(self.id) or {})
        client_id = str(saved.get("client_id") or "")
        return {
            "mgr": mgr,
            "nonce": random_state(32),
            "host_id": self.host_id(mgr),
            "client_id": client_id,  # "" → first registration
            "sub": str(saved.get("sub") or "") if client_id else "",
            "email": str(saved.get("email") or "") if client_id else "",
            "id_token": "" if saved.get("signed_out") else str(saved.get("id_token") or ""),
            "consent": bool(saved.get("plan_disabled")),
        }

    def authorize_url(self, *, state: str, code_challenge: str, redirect_uri: str, ctx: dict[str, Any]) -> str:
        q: dict[str, str] = {"client_id": ctx.get("client_id") or DYNAMIC_CLIENT_ID}
        if not ctx.get("client_id"):
            q["agent_name_hint"] = AGENT_NAME
        q["ext_agent_host_id"] = ctx["host_id"]
        if ctx.get("client_id"):
            if ctx.get("id_token"):
                q["id_token_hint"] = ctx["id_token"]
            if ctx.get("email"):
                q["login_hint"] = ctx["email"]
        q.update(
            {
                "response_type": "code",
                "redirect_uri": redirect_uri,
                "resource": RESOURCE,
                "scope": SCOPE,
                "state": state,
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
                "nonce": ctx["nonce"],
            }
        )
        if ctx.get("consent"):
            q["prompt"] = "consent"
        return f"{AUTHORIZE_URL}?{urlencode(q)}"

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
        returned = (params.get("client_id") or "").strip()
        client_id = ctx.get("client_id") or ""
        first = not client_id
        if first:
            if not returned or returned == DYNAMIC_CLIENT_ID:
                raise SubscriptionError("ChatGPT: registration did not finish (no client id came back). Start the sign-in again.")
            client_id = returned
        elif returned and returned != client_id:
            raise SubscriptionError(
                "ChatGPT: this sign-in belongs to another registration. Use “Different account” to connect it."
            )
        if not code:
            raise SubscriptionError("ChatGPT: no authorization code came back. Start the sign-in again.")
        r = await http.post(
            TOKEN_URL,
            data={
                "grant_type": "authorization_code",
                "client_id": client_id,
                "code": code,
                "code_verifier": code_verifier,
                "redirect_uri": redirect_uri,
                "resource": RESOURCE,
            },
            headers={"Accept": "application/json"},
        )
        if r.status_code != 200:
            raise SubscriptionError(f"ChatGPT: sign-in failed ({token_response_error(r)}). Start it again.")
        data = r.json()
        access = str(data.get("access_token") or "")
        refresh = str(data.get("refresh_token") or "")
        id_token = str(data.get("id_token") or "")
        if not access or not refresh or not id_token:
            raise SubscriptionError("ChatGPT: the sign-in answer was incomplete. Start it again.")
        claims = await self._validated_claims(http, id_token, client_id=client_id, nonce=ctx.get("nonce", ""))
        sub = str(claims.get("sub") or "")
        if ctx.get("sub") and sub != ctx["sub"]:
            raise SubscriptionError(
                "ChatGPT: you signed in with a different account than the connected one. "
                "Use “Different account” to switch accounts."
            )
        email = str(claims.get("email") or "")
        scopes = str(data.get("scope") or "").split()
        if DIRECT_SCOPE not in scopes:
            mgr = ctx.get("mgr")
            if mgr is not None:  # keep the registration so a later attempt can ask for consent again
                mgr.save_tokens(
                    self.id,
                    {"client_id": client_id, "sub": sub, "email": email, "id_token": id_token,
                     "plan_disabled": True, "signed_out": True},
                )
            raise SubscriptionError(
                "ChatGPT plan use was not allowed (declined, or not available for this account or workspace). "
                "Sign in again and allow it, or use an OpenAI API key."
            )
        return {
            "access_token": access,
            "refresh_token": refresh,
            "id_token": id_token,
            "expires_at": expires_at(data.get("expires_in"), skew=180),
            "client_id": client_id,
            "sub": sub,
            "email": email,
            "scopes": scopes,
            "_welcome": first,
        }

    # ── tokens ────────────────────────────────────────────────────────────

    async def refresh(self, http: httpx.AsyncClient, tokens: dict[str, Any]) -> dict[str, Any]:
        client_id = str(tokens.get("client_id") or "")
        refresh = str(tokens.get("refresh_token") or "")
        if not client_id or not refresh:
            raise ReauthRequired("ChatGPT: please sign in again.")
        try:
            r = await http.post(
                TOKEN_URL,
                data={"grant_type": "refresh_token", "client_id": client_id, "refresh_token": refresh, "resource": RESOURCE},
                headers={"Accept": "application/json"},
            )
        except httpx.HTTPError as exc:
            raise SubscriptionError(f"ChatGPT: could not renew the sign-in ({type(exc).__name__}). Check the connection.") from exc
        if r.status_code != 200:
            err = token_response_error(r)
            low = err.lower()
            if any(code in low for code in _DEAD_REFRESH) or "invalid_client" in low or r.status_code in (400, 401):
                raise ReauthRequired("ChatGPT: the sign-in is no longer valid (expired or disconnected). Sign in again.")
            raise SubscriptionError(f"ChatGPT: could not renew the sign-in ({err}). Try again in a moment.")
        data = r.json()
        scopes = str(data.get("scope") or "").split() or list(tokens.get("scopes") or [])
        if DIRECT_SCOPE not in scopes:
            raise ReauthRequired("ChatGPT plan use is no longer allowed for this sign-in. Sign in again.")
        new = {
            "access_token": str(data.get("access_token") or ""),
            "refresh_token": str(data.get("refresh_token") or refresh),
            "expires_at": expires_at(data.get("expires_in"), skew=180),
            "scopes": scopes,
        }
        if data.get("id_token"):
            new["id_token"] = str(data["id_token"])
        if not new["access_token"]:
            raise SubscriptionError("ChatGPT: the renewal answer had no access token. Try again.")
        return new

    async def sign_out(self, http: httpx.AsyncClient, tokens: dict[str, Any]) -> dict[str, Any]:
        keep = self._registration(tokens)
        refresh = str(tokens.get("refresh_token") or "")
        if refresh and tokens.get("client_id"):
            try:
                r = await http.post(
                    REVOKE_URL,
                    data={"token": refresh, "token_type_hint": "refresh_token", "client_id": tokens["client_id"]},
                )
                ok = r.status_code == 200
            except httpx.HTTPError:
                ok = False
            if not ok:
                err = SubscriptionError(
                    "Signed out here, but OpenAI did not confirm it. You can also disconnect Blob Assistant in "
                    "ChatGPT settings → Connected apps."
                )
                err.keep = keep  # type: ignore[attr-defined]
                raise err
        return keep

    def account_label(self, tokens: dict[str, Any]) -> str:
        email = str(tokens.get("email") or "")
        if not email:
            email = str(jwt_claims(str(tokens.get("id_token") or "")).get("email") or "")
        return email or "ChatGPT account"

    # ── models ────────────────────────────────────────────────────────────

    def build_backend(self, tokens: dict[str, Any], model: str):
        return ChatGPTPlanBackend(access_token=str(tokens.get("access_token") or ""), model=model)

    async def list_models(self, http: httpx.AsyncClient, tokens: dict[str, Any]) -> list[dict[str, Any]]:
        r = await http.get(f"{API_BASE}/models", headers={"Authorization": f"Bearer {tokens.get('access_token', '')}"})
        if r.status_code != 200:
            raise SubscriptionError(f"ChatGPT: could not load your models ({chatgpt_error_text(r.status_code, r.text)})")
        data = r.json()
        out: list[dict[str, Any]] = []
        for m in data.get("models") or data.get("data") or []:
            if not isinstance(m, dict):
                continue
            slug = str(m.get("slug") or m.get("id") or "").strip()
            if not slug or (m.get("visibility") and m.get("visibility") != "list"):
                continue
            out.append({"name": slug, "label": str(m.get("display_name") or slug), "meta": "ChatGPT plan"})
        return out


# ── errors ────────────────────────────────────────────────────────────────────

_FRIENDLY = {
    "subscription_sharing_usage_limit_exceeded": (
        f"You have reached your ChatGPT usage limit (for your plan or for Blob Assistant). Manage usage: {USAGE_URL}"
    ),
    "subscription_sharing_workplace_individual_usage_limit_exceeded": (
        "You have reached your ChatGPT workspace usage limit. Ask your workspace admin to raise it."
    ),
    "subscription_sharing_user_not_eligible": (
        "ChatGPT plan use is not available for this account or workspace (plan, region or workspace policy). "
        "Use an OpenAI API key instead."
    ),
    "subscription_sharing_route_not_supported": "ChatGPT plan: this kind of request is not supported.",
    "subscription_sharing_invalid_user": "ChatGPT: the sign-in was not accepted. Sign in again in Settings → Providers & Keys.",
    "chatpass_v2_scope_not_authorized": "ChatGPT: this sign-in does not allow the request. Sign in again.",
    "chatpass_v2_invalid_authorization_context": "ChatGPT: this sign-in does not allow the request. Sign in again.",
}
_TEMPORARY = ("subscription_sharing_usage_unavailable", "subscription_sharing_user_unavailable")


def chatgpt_error_text(status: int, body: str) -> str:
    low = (body or "").lower()
    for code, text in _FRIENDLY.items():
        if code in low:
            return text
    m = re.search(r'"param"\s*:\s*"([^"]+)"', body or "")
    if "subscription_sharing_unsupported_capability" in low:
        return f"ChatGPT plan does not support part of this request{f' ({m.group(1)})' if m else ''}."
    if status == 401:
        return "the sign-in was not accepted (401). Sign in again in Settings → Providers & Keys"
    if status == 403:
        return f"access refused (403): {(body or '')[:200]}"
    return f"HTTP {status}: {(body or '')[:240]}"


class ChatGPTPlanError(RuntimeError):
    pass


class ChatGPTPlanBackend(OpenAICompatBackend):
    """Responses API on api.openai.com with a Sign-in-with-ChatGPT access token (plan usage, not API billing)."""

    def __init__(self, *, access_token: str, model: str) -> None:
        from core.subscriptions.manager import USER_AGENT

        super().__init__(name="chatgpt", base_url=API_BASE, model=model, api_key=access_token, extra_headers={"User-Agent": USER_AGENT})
        self._tool_layout = "additional_tools"

    def _uses_responses_api(self, model: str) -> bool:
        return True

    def _responses_payload(self, messages, *, tools, model, effort) -> dict[str, Any]:
        payload = super()._responses_payload(messages, tools=tools, model=model, effort=effort)
        for key in ("max_output_tokens", "temperature", "top_p", "metadata", "user", "truncation", "previous_response_id"):
            payload.pop(key, None)
        fn_tools = payload.pop("tools", None) or []
        if fn_tools:
            if self._tool_layout == "namespace":
                payload["tools"] = [
                    {"type": "namespace", "name": "blob", "description": "Blob Assistant tools.", "tools": fn_tools}
                ]
                for item in payload["input"]:
                    if isinstance(item, dict) and item.get("type") == "function_call":
                        item["namespace"] = "blob"
            else:
                payload["input"] = [{"type": "additional_tools", "role": "developer", "tools": fn_tools}, *payload["input"]]
        return payload

    def _adapt_responses_400(self, payload: dict[str, Any], err_text: str) -> bool:
        low = err_text.lower()
        if self._tool_layout == "additional_tools" and "additional_tools" in low:
            # Older model without in-place tool declarations: group the tools in a namespace instead
            log.info("ChatGPT plan: additional_tools refused; using a tool namespace")
            self._tool_layout = "namespace"
            items = [i for i in payload["input"] if not (isinstance(i, dict) and i.get("type") == "additional_tools")]
            fn_tools = next(
                (i.get("tools") for i in payload["input"] if isinstance(i, dict) and i.get("type") == "additional_tools"),
                [],
            )
            payload["input"] = items
            if fn_tools:
                payload["tools"] = [{"type": "namespace", "name": "blob", "description": "Blob Assistant tools.", "tools": fn_tools}]
                for item in items:
                    if isinstance(item, dict) and item.get("type") == "function_call":
                        item["namespace"] = "blob"
            return True
        return super()._adapt_responses_400(payload, err_text)

    def _responses_fatal(self, status: int, err_text: str) -> Exception | None:
        low = (err_text or "").lower()
        if any(code in low for code in _TEMPORARY):
            return None  # retry with backoff
        if "subscription_sharing_" in low or "chatpass_" in low or status in (401, 403):
            return ChatGPTPlanError(f"ChatGPT {status}: {chatgpt_error_text(status, err_text)}")
        return None

    async def chat(self, messages, *, tools=None, model=None, temperature=None, effort=None, progress_callback=None) -> ChatResponse:
        target = model or self.model
        try:
            return await self._chat_responses(messages, tools=tools, model=target, effort=effort, progress_callback=progress_callback)
        except _ResponsesUnavailable as exc:
            raise ChatGPTPlanError(f"ChatGPT {exc.status}: {chatgpt_error_text(exc.status, exc.body)}") from exc

    async def chat_stream(self, messages, *, model=None, temperature=None, **kwargs):
        resp = await self.chat(messages, model=model, effort=kwargs.get("effort"))
        if resp.content:
            yield resp.content

    async def list_models(self) -> list[dict[str, Any]]:
        return []
