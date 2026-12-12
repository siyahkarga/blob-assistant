"""
Blob Assistant — Security regression tests (origin/host guard, auth on every route, headers, path handling).

Run:  PYTHONPATH=. python tests/test_security.py
"""

from __future__ import annotations

import os as _os
import tempfile as _tempfile

# Never read the real user's private personas in tests
_os.environ.setdefault("MY_ASSISTANT_USER_PERSONAS_DIR", _tempfile.mkdtemp(prefix="ma_test_personas_"))

import os
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from capabilities import load_all_capabilities
from config.settings import settings as _test_settings

_test_settings._data.setdefault("security", {})["allowed_hosts"] = ["testserver"]

from core.daemon import AssistantRuntime, create_app  # noqa: E402
from core.security import host_allowed, is_proxied, same_origin  # noqa: E402

_TMP_ROOT = _os.environ.get("MY_ASSISTANT_TEST_TMP") or None

GOOD_ORIGIN = "http://testserver"
EVIL_ORIGIN = "https://evil.example"


class SecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        load_all_capabilities()
        cls.tmp = tempfile.TemporaryDirectory(dir=_TMP_ROOT)
        os.environ["MY_ASSISTANT_LOG_DIR"] = str(Path(cls.tmp.name) / "logs")
        cls.rt = AssistantRuntime(db_path=Path(cls.tmp.name) / "sec.sqlite3", start_channels=False)
        cls.app = create_app(cls.rt)
        cls.client_cm = TestClient(cls.app)
        cls.client = cls.client_cm.__enter__()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client_cm.__exit__(None, None, None)
        cls.tmp.cleanup()

    # ── helpers ──────────────────────────────────────────────────────────
    def _login(self) -> None:
        c = self.client
        st = c.get("/api/auth/status").json()
        if st.get("needs_setup"):
            c.post("/api/auth/setup", json={"password": "Correct-Horse-9"}, headers={"Origin": GOOD_ORIGIN})
        r = c.post("/api/auth/login", json={"password": "Correct-Horse-9"}, headers={"Origin": GOOD_ORIGIN})
        self.assertEqual(r.status_code, 200, r.text)

    # ── origin / host guard ─────────────────────────────────────────────
    def test_01_helpers(self):
        self.assertTrue(same_origin("http://127.0.0.1:8090", "127.0.0.1:8090"))
        self.assertTrue(same_origin("http://localhost", "localhost"))
        self.assertFalse(same_origin("https://evil.example", "127.0.0.1:8090"))
        self.assertFalse(same_origin("http://127.0.0.1:9999", "127.0.0.1:8090"))
        self.assertFalse(same_origin("null", "127.0.0.1:8090"))
        self.assertTrue(host_allowed("127.0.0.1:8090"))
        self.assertTrue(host_allowed("[::1]:8090"))
        self.assertTrue(host_allowed("mybox.tail1234.ts.net"))
        self.assertFalse(host_allowed("evil.example:8090"))  # DNS rebinding
        self.assertTrue(is_proxied({"x-forwarded-for": "100.64.0.2"}))
        self.assertTrue(is_proxied({"tailscale-user-login": "a@b.c"}))
        self.assertFalse(is_proxied({"host": "127.0.0.1:8090"}))

    def test_02_websocket_from_foreign_origin_is_rejected(self):
        for path in ("/ws", "/ws/browser", "/ws/terminal"):
            with self.assertRaises(WebSocketDisconnect):
                with self.client.websocket_connect(path, headers={"Origin": EVIL_ORIGIN}) as ws:
                    ws.receive_text()
            with self.assertRaises(WebSocketDisconnect):
                with self.client.websocket_connect(path) as ws:  # no Origin at all
                    ws.receive_text()

    def test_03_cross_site_post_and_rebinding_are_rejected(self):
        r = self.client.post("/api/system/power", json={"enabled": False}, headers={"Origin": EVIL_ORIGIN})
        self.assertEqual(r.status_code, 403)
        r = self.client.post(
            "/api/system/power", data={"enabled": "false"}, headers={"Sec-Fetch-Site": "cross-site"}
        )
        self.assertEqual(r.status_code, 403)
        r = self.client.get("/api/auth/status", headers={"Host": "evil.example:8090"})
        self.assertEqual(r.status_code, 403)

    def test_04_security_headers(self):
        r = self.client.get("/api/auth/status")
        self.assertEqual(r.headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(r.headers.get("x-frame-options"), "SAMEORIGIN")
        self.assertEqual(r.headers.get("referrer-policy"), "no-referrer")

    def test_05_every_api_route_requires_auth(self):
        """Without a session, every /api route except the auth/public ones must answer 401/403/404/405/422."""
        public = {
            "/api/auth/status", "/api/auth/setup", "/api/auth/login", "/api/auth/logout", "/api/auth/local-enter",
            "/api/auth/pin", "/api/auth/unlock-pin",
        }
        anon = TestClient(self.app)
        leaks: list[str] = []
        for route in self.app.routes:
            path = getattr(route, "path", "")
            methods = getattr(route, "methods", None) or set()
            if not path.startswith("/api/") or path in public or path.startswith("/api/webhooks/"):
                continue
            url = path
            for seg in [s for s in path.split("/") if s.startswith("{")]:
                url = url.replace(seg, "x")
            for m in sorted(methods - {"HEAD", "OPTIONS"}):
                resp = anon.request(m, url, headers={"Origin": GOOD_ORIGIN}, json={})
                if resp.status_code < 400 or resp.status_code >= 500:
                    leaks.append(f"{m} {path} → {resp.status_code}")
        self.assertEqual(leaks, [], "routes reachable without login:\n" + "\n".join(leaks))

    def test_06_media_preview_path_traversal(self):
        self._login()
        for bad in ("/etc/passwd", "../../../../etc/passwd", str(Path.home() / ".ssh" / "id_rsa")):
            r = self.client.get("/api/media/preview", params={"path": bad})
            self.assertIn(r.status_code, (400, 403, 404), f"{bad} → {r.status_code}")

    def test_07_login_bruteforce_is_throttled(self):
        anon = TestClient(self.app)
        codes = [
            anon.post("/api/auth/login", json={"password": f"wrong-{i}"}, headers={"Origin": GOOD_ORIGIN}).status_code
            for i in range(12)
        ]
        self.assertIn(429, codes, f"no throttling after 12 wrong passwords: {codes}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
