"""
Blob Assistant — tests for subscription sign-in ("Sign in with ChatGPT") against a fake OpenAI.

Covers: PKCE/redirect helpers, RS256 ID-token check, first registration (dynamic client) through the loopback
callback, pasted redirect, scope check, token refresh/rotation, re-auth with the saved client id, sign-out with
revocation, the Responses request shape (store/stream, additional_tools, no unsupported fields), the namespace
fallback, plan-limit errors without retries, model list, and the HTTP API.

Run:  PYTHONPATH=. python tests/test_subscriptions.py
"""

from __future__ import annotations

import os as _os
import tempfile as _tempfile

_os.environ.setdefault("MY_ASSISTANT_USER_PERSONAS_DIR", _tempfile.mkdtemp(prefix="ma_test_personas_"))

import asyncio
import base64
import json
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
from cryptography.hazmat.primitives import hashes, serialization  # noqa: F401
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi.testclient import TestClient

from config.settings import settings as _test_settings

_test_settings._data.setdefault("security", {})["allowed_hosts"] = ["testserver"]
_test_settings._data.setdefault("update", {})["auto_check"] = False

from core.daemon import AssistantRuntime, create_app  # noqa: E402
from core.subscriptions import oauth  # noqa: E402
from core.subscriptions.base import ReauthRequired, SubscriptionError  # noqa: E402
from core.subscriptions.manager import SubscriptionManager  # noqa: E402
from core.subscriptions.providers import chatgpt as cg  # noqa: E402
from memory.db import MemoryDB  # noqa: E402

_TMP_ROOT = _os.environ.get("MY_ASSISTANT_TEST_TMP") or None
ORIGIN = {"Origin": "http://testserver"}


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


class FakeOpenAI:
    """Minimal auth.openai.com + api.openai.com for the flows above."""

    def __init__(self) -> None:
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.kid = "test-key"
        self.nonce = ""
        self.sub = "user-123"
        self.email = "person@example.com"
        self.issued_client = "oaiapp_test123"
        self.scope = "chatgpt.tokens.use.direct email offline_access openid profile resource.invoke"
        self.requests: list[tuple[str, str, dict]] = []
        self.refresh_n = 0
        self.responses_script: list[tuple[int, str]] = []
        self.revoked: list[str] = []
        self.refresh_error = ""

    def id_token(self, aud: str) -> str:
        header = {"alg": "RS256", "kid": self.kid, "typ": "JWT"}
        claims = {
            "iss": cg.ISSUER, "aud": aud, "sub": self.sub, "email": self.email, "nonce": self.nonce,
            "iat": int(time.time()), "exp": int(time.time()) + 3600,
        }
        signing = f"{_b64(json.dumps(header).encode())}.{_b64(json.dumps(claims).encode())}"
        sig = self.key.sign(signing.encode(), padding.PKCS1v15(), hashes.SHA256())
        return f"{signing}.{_b64(sig)}"

    def jwks(self) -> dict:
        nums = self.key.public_key().public_numbers()
        n = nums.n.to_bytes((nums.n.bit_length() + 7) // 8, "big")
        e = nums.e.to_bytes((nums.e.bit_length() + 7) // 8, "big")
        return {"keys": [{"kty": "RSA", "kid": self.kid, "alg": "RS256", "use": "sig", "n": _b64(n), "e": _b64(e)}]}

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        body: dict = {}
        if request.content:
            ctype = request.headers.get("content-type", "")
            if "json" in ctype:
                body = json.loads(request.content)
            else:
                body = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        self.requests.append((request.method, url, body))
        if url == cg.JWKS_URL:
            return httpx.Response(200, json=self.jwks())
        if url == cg.TOKEN_URL and body.get("grant_type") == "authorization_code":
            if body.get("client_id") != self.issued_client or body.get("resource") != cg.RESOURCE:
                return httpx.Response(400, json={"error": "invalid_client"})
            return httpx.Response(200, json={
                "access_token": "at-1", "refresh_token": "rt-1", "id_token": self.id_token(body["client_id"]),
                "expires_in": 3600, "scope": self.scope, "token_type": "Bearer",
            })
        if url == cg.TOKEN_URL and body.get("grant_type") == "refresh_token":
            if self.refresh_error:
                return httpx.Response(400, json={"error": self.refresh_error})
            self.refresh_n += 1
            assert "scope" not in body and body.get("client_id") == self.issued_client
            return httpx.Response(200, json={
                "access_token": f"at-r{self.refresh_n}", "refresh_token": f"rt-r{self.refresh_n}",
                "expires_in": 3600, "scope": self.scope,
            })
        if url == cg.REVOKE_URL:
            self.revoked.append(body.get("token", ""))
            return httpx.Response(200)
        if url == f"{cg.API_BASE}/models":
            return httpx.Response(200, json={"models": [
                {"slug": "gpt-6.2-sol", "display_name": "GPT-6.2 Sol", "visibility": "list"},
                {"slug": "internal-x", "display_name": "Hidden", "visibility": "hide"},
                {"slug": "gpt-6.1-sol", "display_name": "GPT-6.1 Sol", "visibility": "list"},
            ]})
        if url == f"{cg.API_BASE}/responses":
            status, text = self.responses_script.pop(0) if self.responses_script else (200, _sse_text("ok"))
            return httpx.Response(status, text=text, headers={"content-type": "text/event-stream" if status == 200 else "application/json"})
        return httpx.Response(404, json={"detail": f"unexpected {url}"})


def _sse(events: list[dict]) -> str:
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)


def _sse_text(text: str) -> str:
    resp = {"status": "completed", "output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}],
            "usage": {"input_tokens": 5, "output_tokens": 2}}
    return _sse([{"type": "response.output_text.delta", "delta": text}, {"type": "response.completed", "response": resp}])


def _sse_tool_call() -> str:
    resp = {"status": "completed", "output": [
        {"type": "reasoning", "id": "rs_1", "summary": [{"type": "summary_text", "text": "think"}], "encrypted_content": "enc"},
        {"type": "function_call", "call_id": "call_1", "name": "read_file", "arguments": "{\"path\": \"a.txt\"}"},
    ], "usage": {"input_tokens": 9, "output_tokens": 4}}
    return _sse([{"type": "response.completed", "response": resp}])


TOOLS = [{"type": "function", "function": {"name": "read_file", "description": "Read a file",
                                           "parameters": {"type": "object", "properties": {"path": {"type": "string"}}}}}]


class SubscriptionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(dir=_TMP_ROOT)
        cls.db = MemoryDB(db_path=Path(cls.tmp.name) / "subs.sqlite3")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def setUp(self) -> None:
        self.fake = FakeOpenAI()
        self.adapter = cg.ChatGPTAdapter()
        self.adapter.redirect_ports = (0,)  # any free port (1455 may be in use on a dev machine)
        self.mgr = SubscriptionManager(self.db, adapters=[self.adapter])
        self.mgr._http = httpx.AsyncClient(transport=httpx.MockTransport(self.fake.handler))
        self.db.delete_provider_secret("chatgpt")

    def run_async(self, coro):
        return asyncio.run(coro)

    async def _sign_in(self, *, fresh: bool = False, via_paste: bool = False, client_param: str | None = None) -> dict:
        login = await self.mgr.start_login("chatgpt", fresh=fresh)
        q = {k: v[0] for k, v in parse_qs(urlsplit(login["auth_url"]).query).items()}
        self.fake.nonce = q["nonce"]
        params = {"code": "code-1", "state": q["state"], "scope": self.fake.scope}
        cid = self.fake.issued_client if client_param is None else client_param
        if cid:
            params["client_id"] = cid
        query = "&".join(f"{k}={v}" for k, v in params.items())
        if via_paste:
            self.mgr.submit_redirect(login["login_id"], f"{login['redirect_uri']}?{query}")
        else:
            self.assertTrue(login["callback_ready"])
            async with httpx.AsyncClient() as real:
                r = await real.get(f"{login['redirect_uri']}?{query}")
                self.assertEqual(r.status_code, 200)
        for _ in range(100):
            st = self.mgr.login_status(login["login_id"])
            if st["status"] != "pending":
                break
            await asyncio.sleep(0.02)
        return {"login": login, "query": q, "status": st}

    # ── helpers ─────────────────────────────────────────────────────────

    def test_01_helpers(self):
        v, c = oauth.pkce_pair()
        import hashlib

        self.assertEqual(c, oauth.b64url(hashlib.sha256(v.encode()).digest()))
        p = oauth.parse_pasted_redirect("http://127.0.0.1:1455/auth/callback?code=abc&state=xyz&client_id=oaiapp_1")
        self.assertEqual((p["code"], p["state"], p["client_id"]), ("abc", "xyz", "oaiapp_1"))
        self.assertEqual(oauth.parse_pasted_redirect("abc#xyz"), {"code": "abc", "state": "xyz"})
        self.assertEqual(oauth.parse_pasted_redirect(" justcode "), {"code": "justcode"})
        tok = self.fake.id_token("aud-1")
        self.assertEqual(oauth.verify_rs256(tok, self.fake.jwks())["sub"], "user-123")
        bad = tok[:-6] + ("AAAAAA" if not tok.endswith("AAAAAA") else "BBBBBB")
        with self.assertRaises(ValueError):
            oauth.verify_rs256(bad, self.fake.jwks())

    # ── sign-in ─────────────────────────────────────────────────────────

    def test_10_first_sign_in_registers_own_client(self):
        async def go():
            res = await self._sign_in()
            q = res["query"]
            self.assertEqual(q["client_id"], "dynamic_agent_client")
            self.assertEqual(q["agent_name_hint"], "Blob Assistant")
            self.assertTrue(q["ext_agent_host_id"].startswith("urn:uuid:"))
            self.assertIn("chatgpt.tokens.use.direct", q["scope"])
            self.assertEqual(q["resource"], "https://api.openai.com/v1")
            self.assertEqual(q["code_challenge_method"], "S256")
            self.assertTrue(q["redirect_uri"].startswith("http://127.0.0.1:"))
            st = res["status"]
            self.assertEqual(st["status"], "done", st)
            self.assertTrue(st.get("welcome"))
            self.assertEqual(st["account"], "person@example.com")
            tok = self.mgr.tokens("chatgpt")
            self.assertEqual(tok["client_id"], "oaiapp_test123")
            self.assertEqual(tok["access_token"], "at-1")
            self.assertEqual(self.mgr.status("chatgpt")["signed_in"], True)
            # the exchange used the issued client id, the same redirect and the resource
            ex = next(b for m, u, b in self.fake.requests if u == cg.TOKEN_URL)
            self.assertEqual(ex["redirect_uri"], q["redirect_uri"])
            # host id is stable
            self.assertEqual(cg.ChatGPTAdapter.host_id(self.mgr), q["ext_agent_host_id"])

        self.run_async(go())

    def test_11_pasted_redirect_and_missing_client_id(self):
        async def go():
            res = await self._sign_in(via_paste=True)
            self.assertEqual(res["status"]["status"], "done", res["status"])
            self.db.delete_provider_secret("chatgpt")
            res = await self._sign_in(client_param="")
            self.assertEqual(res["status"]["status"], "error")
            self.assertIn("client id", res["status"]["error"])

        self.run_async(go())

    def test_12_scope_not_granted_keeps_registration_and_asks_consent(self):
        self.fake.scope = "email openid profile offline_access"

        async def go():
            res = await self._sign_in()
            self.assertEqual(res["status"]["status"], "error")
            self.assertIn("not allowed", res["status"]["error"])
            self.assertFalse(self.mgr.status("chatgpt")["signed_in"])
            ctx = await self.adapter.prepare_login(self.mgr)
            self.assertEqual(ctx["client_id"], "oaiapp_test123")
            self.assertTrue(ctx["consent"])
            url = self.adapter.authorize_url(state="s", code_challenge="c", redirect_uri="http://127.0.0.1:1/auth/callback", ctx=ctx)
            q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
            self.assertEqual(q["prompt"], "consent")
            self.assertNotIn("agent_name_hint", q)

        self.run_async(go())

    def test_13_refresh_rotation_and_dead_refresh(self):
        async def go():
            await self._sign_in()
            tok = self.mgr.tokens("chatgpt")
            tok["expires_at"] = time.time() - 1
            self.mgr.save_tokens("chatgpt", tok, notify=False)
            fresh = await self.mgr.fresh_tokens("chatgpt")
            self.assertEqual((fresh["access_token"], fresh["refresh_token"]), ("at-r1", "rt-r1"))
            fresh = await self.mgr.fresh_tokens("chatgpt")  # not expired: no new refresh
            self.assertEqual(self.fake.refresh_n, 1)
            self.fake.refresh_error = "refresh_token_reused"
            with self.assertRaises(ReauthRequired):
                await self.mgr.fresh_tokens("chatgpt", force=True)
            st = self.mgr.status("chatgpt")
            self.assertTrue(st["needs_reauth"])
            self.assertNotIn("refresh_token", self.mgr.tokens("chatgpt"))
            with self.assertRaises(ReauthRequired):
                await self.mgr.fresh_tokens("chatgpt")

        self.run_async(go())

    def test_14_sign_out_revokes_and_reauth_reuses_client(self):
        async def go():
            await self._sign_in()
            await self.mgr.sign_out("chatgpt")
            self.assertEqual(self.fake.revoked, ["rt-1"])
            self.assertFalse(self.mgr.status("chatgpt")["signed_in"])
            kept = self.mgr.tokens("chatgpt")
            self.assertEqual(kept["client_id"], "oaiapp_test123")
            self.assertNotIn("access_token", kept)
            self.assertNotIn("id_token", kept)
            res = await self._sign_in(client_param="")  # re-auth callback may omit client_id
            q = res["query"]
            self.assertEqual(q["client_id"], "oaiapp_test123")
            self.assertNotIn("agent_name_hint", q)
            self.assertEqual(q.get("login_hint"), "person@example.com")
            self.assertEqual(res["status"]["status"], "done", res["status"])
            self.assertFalse(res["status"].get("welcome"))
            # a different account on re-auth is refused
            await self.mgr.sign_out("chatgpt")
            self.fake.sub = "someone-else"
            res = await self._sign_in()
            self.assertEqual(res["status"]["status"], "error")
            self.assertIn("different account", res["status"]["error"])
            # …unless the user explicitly chose a different account (new registration)
            res = await self._sign_in(fresh=True)
            self.assertEqual(res["status"]["status"], "done", res["status"])
            self.assertEqual(res["query"]["client_id"], "dynamic_agent_client")

        self.run_async(go())

    def test_15_wrong_state_is_rejected(self):
        async def go():
            login = await self.mgr.start_login("chatgpt")
            with self.assertRaises(SubscriptionError):
                self.mgr.submit_redirect(login["login_id"], f"{login['redirect_uri']}?code=x&state=other&client_id=a")
            async with httpx.AsyncClient() as real:
                r = await real.get(f"{login['redirect_uri']}?code=x&state=other")
                self.assertEqual(r.status_code, 400)
            self.assertEqual(self.mgr.login_status(login["login_id"])["status"], "pending")
            self.mgr.cancel_login(login["login_id"])
            self.assertEqual(self.mgr.login_status(login["login_id"])["status"], "cancelled")

        self.run_async(go())

    # ── inference ───────────────────────────────────────────────────────

    def _backend(self):
        b = cg.ChatGPTPlanBackend(access_token="at-1", model="gpt-6.2-sol")
        b._client = httpx.AsyncClient(transport=httpx.MockTransport(self.fake.handler), headers=dict(b._client.headers))
        return b

    def test_20_request_shape_and_tool_calls(self):
        self.fake.responses_script = [(200, _sse_tool_call())]

        async def go():
            b = self._backend()
            msgs = [{"role": "system", "content": "You are helpful."}, {"role": "user", "content": "read a.txt"}]
            resp = await b.chat(msgs, tools=TOOLS, temperature=0.3, effort="high")
            self.assertEqual(resp.tool_calls[0].name, "read_file")
            self.assertEqual(resp.tool_calls[0].arguments, {"path": "a.txt"})
            _, url, body = next(r for r in self.fake.requests if r[1].endswith("/responses"))
            self.assertIs(body["store"], False)
            self.assertIs(body["stream"], True)
            self.assertEqual(body["instructions"], "You are helpful.")
            for k in ("temperature", "max_output_tokens", "top_p", "metadata", "user", "previous_response_id", "tools"):
                self.assertNotIn(k, body)
            head = body["input"][0]
            self.assertEqual((head["type"], head["role"]), ("additional_tools", "developer"))
            self.assertEqual(head["tools"][0]["name"], "read_file")
            self.assertFalse(any(isinstance(i, dict) and i.get("role") == "system" for i in body["input"]))
            r = self.fake.requests[-1]
            self.assertEqual(r[0], "POST")

        self.run_async(go())

    def test_21_namespace_fallback(self):
        err = json.dumps({"error": {"code": "subscription_sharing_unsupported_capability", "param": "input.additional_tools",
                                    "message": "additional_tools is not supported for this model"}})
        self.fake.responses_script = [(400, err), (200, _sse_tool_call())]

        async def go():
            b = self._backend()
            msgs = [{"role": "user", "content": "x"},
                    {"role": "assistant", "content": "", "tool_calls": [{"id": "c0", "function": {"name": "read_file", "arguments": {"path": "b"}}}]},
                    {"role": "tool", "tool_call_id": "c0", "content": "data"}]
            resp = await b.chat(msgs, tools=TOOLS)
            self.assertEqual(resp.tool_calls[0].name, "read_file")
            bodies = [b_ for _, u, b_ in self.fake.requests if u.endswith("/responses")]
            self.assertEqual(len(bodies), 2)
            second = bodies[1]
            self.assertEqual(second["tools"][0]["type"], "namespace")
            self.assertEqual(second["tools"][0]["tools"][0]["name"], "read_file")
            fc = next(i for i in second["input"] if i.get("type") == "function_call")
            self.assertEqual(fc["namespace"], "blob")
            self.assertFalse(any(i.get("type") == "additional_tools" for i in second["input"]))

        self.run_async(go())

    def test_22_plan_limit_is_not_retried(self):
        err = json.dumps({"error": {"code": "subscription_sharing_usage_limit_exceeded", "message": "limit"}})
        self.fake.responses_script = [(429, err), (200, _sse_text("never"))]

        async def go():
            b = self._backend()
            with self.assertRaises(cg.ChatGPTPlanError) as cm:
                await b.chat([{"role": "user", "content": "hi"}])
            self.assertIn("chatgpt.com/settings/usage", str(cm.exception))
            self.assertEqual(sum(1 for _, u, _b in self.fake.requests if u.endswith("/responses")), 1)
            # mid-stream failure with a plan code: also final
            failed = _sse([{"type": "response.failed", "response": {"error": {"code": "subscription_sharing_user_not_eligible", "message": "no"}}}])
            self.fake.responses_script = [(200, failed)]
            with self.assertRaises(cg.ChatGPTPlanError) as cm:
                await b.chat([{"role": "user", "content": "hi"}])
            self.assertIn("not available", str(cm.exception))

        self.run_async(go())

    def test_23_stream_text_and_models(self):
        self.fake.responses_script = [(200, _sse_text("Hello, world!"))]

        async def go():
            b = self._backend()
            parts = [p async for p in b.chat_stream([{"role": "user", "content": "hi"}])]
            self.assertEqual("".join(parts), "Hello, world!")
            models = await self.adapter.list_models(self.mgr.http(), {"access_token": "at-1"})
            self.assertEqual([m["name"] for m in models], ["gpt-6.2-sol", "gpt-6.1-sol"])
            self.assertEqual(models[0]["label"], "GPT-6.2 Sol")

        self.run_async(go())

    def test_24_backend_refreshes_on_401(self):
        async def go():
            await self._sign_in()
            from core.subscriptions.backend import SubscriptionBackend

            sb = SubscriptionBackend(self.mgr, "chatgpt", "gpt-6.2-sol")
            orig = self.adapter.build_backend

            def build(tokens, model):
                b = orig(tokens, model)
                b._client = httpx.AsyncClient(transport=httpx.MockTransport(self.fake.handler), headers=dict(b._client.headers))
                return b

            self.adapter.build_backend = build
            self.fake.responses_script = [(401, json.dumps({"detail": "Unauthorized"})), (200, _sse_text("after refresh"))]
            resp = await sb.chat([{"role": "user", "content": "hi"}])
            self.assertEqual(resp.content, "after refresh")
            self.assertEqual(self.fake.refresh_n, 1)
            auths = [r for r in self.fake.requests if r[1].endswith("/responses")]
            self.assertEqual(len(auths), 2)

        self.run_async(go())


class SubscriptionApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(dir=_TMP_ROOT)
        os_env = Path(cls.tmp.name) / "logs"
        _os.environ["MY_ASSISTANT_LOG_DIR"] = str(os_env)
        cls.rt = AssistantRuntime(db_path=Path(cls.tmp.name) / "api.sqlite3", start_channels=False)
        cls.app = create_app(cls.rt)
        cls.client_cm = TestClient(cls.app)
        cls.client = cls.client_cm.__enter__()
        c = cls.client
        if c.get("/api/auth/status").json().get("needs_setup"):
            c.post("/api/auth/setup", json={"password": "Correct-Horse-9"}, headers=ORIGIN)
        r = c.post("/api/auth/login", json={"password": "Correct-Horse-9"}, headers=ORIGIN)
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client_cm.__exit__(None, None, None)
        cls.tmp.cleanup()

    def test_30_providers_list_and_routes(self):
        c = self.client
        provs = c.get("/api/providers").json()["providers"]
        chat = next(p for p in provs if p["id"] == "chatgpt")
        self.assertEqual(chat["auth"], "subscription")
        self.assertFalse(chat["configured"])
        self.assertEqual(chat["signin_label"], "Continue with ChatGPT")
        self.assertIn("usage_url", chat)
        anth = next(p for p in provs if p["id"] == "anthropic")
        self.assertEqual(anth["auth"], "api_key")
        self.assertTrue(any("console.anthropic.com" in s for s in anth["key_guide"]))
        self.assertTrue(any(p["id"] == "kimi_code" for p in provs))
        r = c.post("/api/providers/chatgpt/key", json={"api_key": "sk-x"}, headers=ORIGIN)
        self.assertEqual(r.status_code, 400)
        r = c.post("/api/subscriptions/nope/login", json={}, headers=ORIGIN)
        self.assertEqual(r.status_code, 404)
        self.rt.llm_factory.subscriptions.adapter("chatgpt").redirect_ports = (0,)
        r = c.post("/api/subscriptions/chatgpt/login", json={}, headers=ORIGIN)
        self.assertEqual(r.status_code, 200, r.text)
        lg = r.json()["login"]
        self.assertIn("auth.openai.com/api/accounts/authorize", lg["auth_url"])
        self.assertEqual(lg["flow"], "browser")
        st = c.get(f"/api/subscriptions/login/{lg['login_id']}").json()["login"]
        self.assertEqual(st["status"], "pending")
        r = c.post(f"/api/subscriptions/login/{lg['login_id']}/redirect", json={"redirect": "   "}, headers=ORIGIN)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(c.delete(f"/api/subscriptions/login/{lg['login_id']}", headers=ORIGIN).status_code, 200)
        st = c.get(f"/api/subscriptions/login/{lg['login_id']}").json()["login"]
        self.assertEqual(st["status"], "cancelled")
        r = c.delete("/api/subscriptions/chatgpt", headers=ORIGIN)
        self.assertEqual(r.status_code, 200)
        # A chat bound to the subscription without a sign-in gets a clear error, not a crash
        backend = self.rt.llm_factory.get("chatgpt", "gpt-6.2-sol")

        async def go():
            with self.assertRaises(SubscriptionError) as cm:
                await backend.chat([{"role": "user", "content": "hi"}])
            self.assertIn("Not signed in", str(cm.exception))

        asyncio.run(go())


if __name__ == "__main__":
    unittest.main(verbosity=2)
