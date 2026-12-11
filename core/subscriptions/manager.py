"""
Blob Assistant — subscription sign-in manager.

Runs sign-in flows (browser + PKCE with a loopback redirect, or device code), keeps the tokens encrypted in the
provider vault (`remote_provider_vault[<id>]["oauth"]`, Fernet at rest like API keys), refreshes them before they
expire and hands each chat an up-to-date model client.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from core.subscriptions.base import ReauthRequired, SubscriptionAdapter, SubscriptionError
from core.subscriptions.oauth import LoopbackCallback, parse_pasted_redirect, pkce_pair, random_state
from core.version import __version__

log = logging.getLogger("my_assistant.subscriptions")

LOGIN_TIMEOUT_S = 15 * 60
USER_AGENT = f"BlobAssistant/{__version__} (+https://blobidea.com)"


@dataclass
class PendingLogin:
    id: str
    pid: str
    flow: str
    created: float = field(default_factory=time.time)
    status: str = "pending"  # pending | done | error | cancelled
    error: str = ""
    account: str = ""
    auth_url: str = ""
    user_code: str = ""
    verification_uri: str = ""
    verification_uri_complete: str = ""
    expires_at: float = 0.0
    callback_ready: bool = False
    redirect_uri: str = ""
    ctx: dict[str, Any] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)
    state: str = ""
    verifier: str = ""
    callback: LoopbackCallback | None = None
    task: asyncio.Task | None = None

    def public(self) -> dict[str, Any]:
        return {
            "login_id": self.id,
            "provider": self.pid,
            "flow": self.flow,
            "status": self.status,
            "error": self.error,
            "account": self.account,
            "auth_url": self.auth_url,
            "user_code": self.user_code,
            "verification_uri": self.verification_uri,
            "verification_uri_complete": self.verification_uri_complete,
            "expires_in": max(0, int(self.expires_at - time.time())) if self.expires_at else 0,
            "callback_ready": self.callback_ready,
            "redirect_uri": self.redirect_uri,
            "returning": bool(self.ctx.get("client_id")),
            **self.extra,
        }


class SubscriptionManager:
    def __init__(self, db: Any = None, adapters: list[SubscriptionAdapter] | None = None) -> None:
        self._db = db
        if adapters is None:
            from core.subscriptions.providers import all_adapters

            adapters = all_adapters()
        self.adapters: dict[str, SubscriptionAdapter] = {a.id: a for a in adapters}
        self._pending: dict[str, PendingLogin] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._http: httpx.AsyncClient | None = None
        self.on_change: Any = None  # callback(pid) — lets the factory drop cached clients

    def attach_db(self, db: Any) -> None:
        self._db = db

    # ── plumbing ──────────────────────────────────────────────────────────

    def http(self) -> httpx.AsyncClient:
        if self._http is None or self._http.is_closed:
            self._http = httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=15.0), headers={"User-Agent": USER_AGENT})
        return self._http

    async def close(self) -> None:
        for p in list(self._pending.values()):
            self._finish(p, "cancelled")
        if self._http is not None:
            await self._http.aclose()
            self._http = None

    def _lock(self, pid: str) -> asyncio.Lock:
        lk = self._locks.get(pid)
        if lk is None:
            lk = self._locks[pid] = asyncio.Lock()
        return lk

    def adapter(self, pid: str) -> SubscriptionAdapter:
        a = self.adapters.get((pid or "").lower().strip())
        if a is None:
            raise SubscriptionError(f"Unknown subscription: {pid}")
        return a

    def is_subscription(self, pid: str) -> bool:
        return (pid or "").lower().strip() in self.adapters

    # ── token storage (encrypted provider vault) ─────────────────────────

    def tokens(self, pid: str) -> dict[str, Any] | None:
        if self._db is None:
            return None
        rec = self._db.get_provider_secret(pid) or {}
        tok = rec.get("oauth")
        return dict(tok) if isinstance(tok, dict) and tok else None

    def save_tokens(self, pid: str, tokens: dict[str, Any], *, notify: bool = True) -> None:
        """Store tokens; notify=True (new sign-in) also drops cached clients and the cached model list."""
        if self._db is None:
            raise SubscriptionError("No database attached.")
        clean = {k: v for k, v in tokens.items() if v not in (None, "")}
        clean["updated_at"] = time.time()
        if notify:
            self._db.set_provider_secret(pid, oauth=clean, models=[])
            self._changed(pid)
        else:
            self._db.set_provider_secret(pid, oauth=clean)

    async def sign_out(self, pid: str) -> dict[str, Any]:
        """Stop pending sign-ins, revoke the session at the provider when possible, clear the tokens."""
        a = self.adapter(pid)
        for p in list(self._pending.values()):
            if p.pid == a.id:
                self._finish(p, "cancelled")
        note = ""
        keep: dict[str, Any] = {}
        tok = self.tokens(a.id)
        async with self._lock(a.id):
            if tok:
                try:
                    keep = await a.sign_out(self.http(), tok) or {}
                except SubscriptionError as exc:
                    note = str(exc)
                    keep = getattr(exc, "keep", {}) or {}
                except Exception as exc:  # network trouble: still sign out here
                    note = f"{a.name}: could not confirm the sign-out with the provider ({type(exc).__name__})."
            if self._db is not None:
                if keep:
                    self._db.set_provider_secret(a.id, oauth={**keep, "signed_out": True}, models=[])
                else:
                    self._db.delete_provider_secret(a.id)
        self._changed(a.id)
        return {"note": note}

    def _changed(self, pid: str) -> None:
        if callable(self.on_change):
            try:
                self.on_change(pid)
            except Exception:
                pass

    def status(self, pid: str) -> dict[str, Any]:
        a = self.adapter(pid)
        tok = self.tokens(a.id)
        if tok and tok.get("needs_reauth"):
            return {"signed_in": True, "account": a.account_label(tok), "needs_reauth": True}
        if not a.signed_in(tok):
            return {"signed_in": False, "account": "", "needs_reauth": False}
        return {"signed_in": True, "account": a.account_label(tok or {}), "needs_reauth": False}

    async def fresh_tokens(self, pid: str, *, force: bool = False) -> dict[str, Any]:
        """Saved tokens, refreshed first when they are (about to be) expired — or always with force=True."""
        a = self.adapter(pid)
        async with self._lock(pid):
            tok = self.tokens(a.id)
            if tok and tok.get("needs_reauth"):
                raise ReauthRequired(f"{a.name}: the sign-in is no longer valid. Sign in again in Settings → Providers & Keys.")
            if not tok or not a.signed_in(tok):
                raise SubscriptionError(f"Not signed in to {a.name}. Open Settings → Providers & Keys and sign in.")
            if force or a.needs_refresh(tok):
                try:
                    new = await a.refresh(self.http(), tok)
                except ReauthRequired:
                    # The tokens are unusable: drop them, keep what identifies the registration, ask to sign in again
                    for k in ("access_token", "refresh_token", "expires_at"):
                        tok.pop(k, None)
                    tok["needs_reauth"] = True
                    self.save_tokens(a.id, tok, notify=False)
                    raise
                merged = {**tok, **new}
                merged.pop("needs_reauth", None)
                self.save_tokens(a.id, merged, notify=False)
                tok = merged
            return tok

    # ── sign-in flows ─────────────────────────────────────────────────────

    async def start_login(self, pid: str, *, fresh: bool = False) -> dict[str, Any]:
        """Begin a sign-in. fresh=True ignores a saved registration (sign in with a different account)."""
        a = self.adapter(pid)
        for p in list(self._pending.values()):
            if p.pid == a.id and p.status == "pending":
                self._finish(p, "cancelled")
        self._gc()
        login = PendingLogin(id=secrets.token_urlsafe(12), pid=a.id, flow=a.flow)
        if a.flow == "device":
            try:
                dev = await a.device_start(self.http())
            except SubscriptionError:
                raise
            except Exception as exc:
                raise SubscriptionError(f"{a.name}: could not start sign-in ({type(exc).__name__}: {exc})") from exc
            login.user_code = str(dev.get("user_code") or "")
            login.verification_uri = str(dev.get("verification_uri") or dev.get("verification_url") or "")
            login.verification_uri_complete = str(dev.get("verification_uri_complete") or "")
            login.expires_at = time.time() + int(dev.get("expires_in") or 900)
            self._pending[login.id] = login
            login.task = asyncio.create_task(self._run_device(a, login, dev))
            return login.public()

        ctx = await a.prepare_login(self, fresh=fresh)
        verifier, challenge = pkce_pair()
        login.state = random_state()
        login.verifier = verifier
        login.expires_at = time.time() + LOGIN_TIMEOUT_S
        cb: LoopbackCallback | None = None
        for port in a.redirect_ports:
            cand = LoopbackCallback(port=port, path=a.redirect_path, state=login.state, host=a.redirect_host)
            try:
                await cand.start()
                cb = cand
                login.callback_ready = True
                break
            except OSError as exc:
                log.info("%s sign-in: port %s unavailable (%s)", a.name, port or "auto", exc)
        if cb is None:
            # No port at all: the user can still paste the address the browser ends on.
            first = next((p for p in a.redirect_ports if p), 0) or 1455
            cb = LoopbackCallback(port=first, path=a.redirect_path, state=login.state, host=a.redirect_host)
            cb.prepare()
        login.callback = cb
        login.redirect_uri = f"http://{a.redirect_host}:{cb.port}{a.redirect_path}"
        login.ctx = ctx
        login.auth_url = a.authorize_url(
            state=login.state, code_challenge=challenge, redirect_uri=login.redirect_uri, ctx=ctx
        )
        self._pending[login.id] = login
        login.task = asyncio.create_task(self._run_browser(a, login))
        return login.public()

    def login_status(self, login_id: str) -> dict[str, Any]:
        p = self._pending.get(login_id)
        if p is None:
            raise SubscriptionError("This sign-in is no longer active. Start it again.")
        if p.status == "pending" and p.expires_at and time.time() > p.expires_at:
            self._finish(p, "error", "The sign-in timed out. Start it again.")
        return p.public()

    def submit_redirect(self, login_id: str, text: str) -> dict[str, Any]:
        p = self._pending.get(login_id)
        if p is None or p.status != "pending":
            raise SubscriptionError("This sign-in is no longer active. Start it again.")
        if p.flow != "browser" or p.callback is None:
            raise SubscriptionError("Nothing to paste for this sign-in.")
        params = parse_pasted_redirect(text)
        if not params.get("code") and not params.get("error"):
            raise SubscriptionError("That does not look like the sign-in address. Copy the whole address from the browser's address bar.")
        if params.get("state") and params["state"] != p.state:
            raise SubscriptionError("That address belongs to an older sign-in. Use the address from this sign-in.")
        params.setdefault("state", p.state)
        p.callback.deliver(params)
        return p.public()

    def cancel_login(self, login_id: str) -> None:
        p = self._pending.get(login_id)
        if p is not None and p.status == "pending":
            self._finish(p, "cancelled")

    def _finish(self, p: PendingLogin, status: str, error: str = "") -> None:
        if p.status == "pending":
            p.status = status
            p.error = error
        if p.callback is not None:
            p.callback.close()
        cur = asyncio.current_task() if _loop_running() else None
        if p.task is not None and not p.task.done() and p.task is not cur:
            p.task.cancel()

    def _complete(self, a: SubscriptionAdapter, p: PendingLogin, tokens: dict[str, Any]) -> None:
        p.extra = {k[1:]: v for k, v in tokens.items() if k.startswith("_")}
        store = {k: v for k, v in tokens.items() if not k.startswith("_")}
        self.save_tokens(a.id, store)
        p.account = a.account_label(store)
        self._finish(p, "done")

    def _gc(self) -> None:
        now = time.time()
        for lid, p in list(self._pending.items()):
            if p.status != "pending" and now - p.created > 3600:
                self._pending.pop(lid, None)

    async def _run_browser(self, a: SubscriptionAdapter, p: PendingLogin) -> None:
        try:
            assert p.callback is not None
            params = await p.callback.wait(timeout=max(5.0, p.expires_at - time.time()))
            if params.get("error"):
                raise SubscriptionError(f"{a.name}: {params.get('error_description') or params['error']}")
            if params.get("state") != p.state:
                raise SubscriptionError("The sign-in answer did not match. Start it again.")
            tokens = await a.exchange_code(
                self.http(),
                code=params.get("code", ""),
                code_verifier=p.verifier,
                redirect_uri=p.redirect_uri,
                params=params,
                ctx=p.ctx,
            )
            self._complete(a, p, tokens)
        except asyncio.TimeoutError:
            self._finish(p, "error", "The sign-in timed out. Start it again.")
        except asyncio.CancelledError:
            pass
        except SubscriptionError as exc:
            self._finish(p, "error", str(exc))
        except Exception as exc:
            log.exception("%s sign-in failed", a.name)
            self._finish(p, "error", f"{a.name}: sign-in failed ({type(exc).__name__}: {exc})")
        finally:
            if p.callback is not None:
                p.callback.close()

    async def _run_device(self, a: SubscriptionAdapter, p: PendingLogin, dev: dict[str, Any]) -> None:
        interval = max(1.0, float(dev.get("interval") or 5))
        try:
            while time.time() < p.expires_at:
                await asyncio.sleep(interval)
                tokens = await a.device_poll(self.http(), dev)
                if tokens:
                    self._complete(a, p, tokens)
                    return
                if dev.get("_slow_down"):
                    dev.pop("_slow_down", None)
                    interval += 5
            self._finish(p, "error", "The code expired before sign-in finished. Start it again.")
        except asyncio.CancelledError:
            pass
        except SubscriptionError as exc:
            self._finish(p, "error", str(exc))
        except Exception as exc:
            log.exception("%s device sign-in failed", a.name)
            self._finish(p, "error", f"{a.name}: sign-in failed ({type(exc).__name__}: {exc})")


def _loop_running() -> bool:
    try:
        asyncio.get_running_loop()
        return True
    except RuntimeError:
        return False
