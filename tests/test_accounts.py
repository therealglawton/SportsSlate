from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

from authlib.integrations.starlette_client import StarletteOAuth2App
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

import app as scoreboard
from routers.accounts import create_account_app
from services.accounts import AccountStore


class AccountTests(unittest.TestCase):
    origin = "https://sports-slate.test"
    cookie = "__Host-sports_slate_session"

    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.store = AccountStore(f"sqlite:///{Path(directory) / 'accounts.sqlite3'}")
        self.app = create_account_app(self.origin, "client", "secret", "temporary-secret", self.store)
        self.client = TestClient(self.app, base_url=self.origin)

    def test_verified_login_survives_reload_and_sign_out_revokes_the_token(self):
        with patch.object(StarletteOAuth2App, "authorize_access_token", new_callable=AsyncMock) as exchange:
            exchange.return_value = {"userinfo": {"sub": "google-123", "email": "fan@example.com", "email_verified": True}}
            login = self.client.get("/callback", follow_redirects=False)
        self.assertEqual(login.headers["location"], self.origin + "/ui")
        self.assertIn("HttpOnly", login.headers["set-cookie"])
        self.assertIn("Secure", login.headers["set-cookie"])
        session_token = self.client.cookies[self.cookie]
        with TestClient(self.app, base_url=self.origin, cookies={self.cookie: session_token}) as new_client:
            session = new_client.get("/session")
            self.assertEqual(session.json(), {"user": {"email": "fan@example.com"}})
            self.assertEqual(session.headers["cache-control"], "no-store")
        self.assertEqual(self.client.post("/logout", headers={"Origin": "https://other.test"}).status_code, 403)
        self.assertEqual(self.client.post("/logout", headers={"Origin": self.origin}).status_code, 200)
        with TestClient(self.app, base_url=self.origin, cookies={self.cookie: session_token}) as old_client:
            self.assertEqual(old_client.get("/session").json(), {"user": None})

    def test_missing_oauth_state_cannot_create_a_session(self):
        response = self.client.get("/callback?code=code", follow_redirects=False)
        self.assertEqual(response.headers["location"], self.origin + "/ui?account=failed")
        self.assertNotIn(self.cookie, self.client.cookies)

    def test_database_outage_leaves_guest_scores_available(self):
        mounted = [route for route in scoreboard.app.router.routes if route.path != "/api/account"]
        with patch.object(scoreboard.app.router, "routes", mounted):
            scoreboard.app.mount("/api/account", self.app)
            with (
                TestClient(scoreboard.app, base_url=self.origin) as client,
                patch.object(self.store, "current_account", side_effect=OperationalError(None, None, OSError())),
                patch.object(scoreboard, "get_live_slate", return_value={"live": [{"id": "game"}], "upcoming": []}),
            ):
                self.assertEqual(client.get("/api/account/session").json(), {"user": None})
                client.cookies.set(self.cookie, "existing-session")
                self.assertEqual(client.get("/api/account/session").status_code, 503)
                self.assertIn('id="cardBoard"', client.get("/ui").text)
                self.assertEqual(client.get("/api/live").json()["live"], [{"id": "game"}])
