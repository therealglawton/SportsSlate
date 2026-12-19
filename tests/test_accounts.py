import base64
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlsplit

from authlib.integrations.starlette_client import StarletteOAuth2App
from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

import app as scoreboard
from routers.accounts import create_account_app
from services.accounts import AccountStore, IOS_CODE_LIFETIME, token_hash
from services.apple_sign_in import AppleSignIn, AppleSignInError
from services.snapshots import Snapshot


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
            self.assertEqual(session.json(), {"user": {"email": "fan@example.com", "id": token_hash("google-123"),
                                                      "provider": "google", "providers": ["google"]}})
            self.assertEqual(session.headers["cache-control"], "no-store")
        self.assertEqual(self.client.post("/logout", headers={"Origin": "https://other.test"}).status_code, 403)
        self.assertEqual(self.client.post("/logout", headers={"Origin": self.origin}).status_code, 200)
        with TestClient(self.app, base_url=self.origin, cookies={self.cookie: session_token}) as old_client:
            self.assertEqual(old_client.get("/session").json(), {"user": None})

    def test_missing_oauth_state_cannot_create_a_session(self):
        response = self.client.get("/callback?code=code", follow_redirects=False)
        self.assertEqual(response.headers["location"], self.origin + "/ui?account=failed")
        self.assertNotIn(self.cookie, self.client.cookies)

    def test_ios_sign_in_exchanges_a_single_use_code_for_the_same_accounts_favorites(self):
        verifier = "v" * 43
        state = "s" * 43
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        web_session = self.store.start_session("google-123", "fan@example.com", None)
        self.store.set_favorite("google-123", "cfb", "130", "Michigan", True)
        backend = FastAPI()
        backend.mount("/api/account", self.app)
        web = self.enterContext(TestClient(backend, base_url=self.origin, cookies={self.cookie: web_session}))

        with patch.object(
            StarletteOAuth2App, "authorize_redirect", new_callable=AsyncMock,
            return_value=RedirectResponse("https://accounts.google.test/authorize"),
        ) as login:
            response = web.get("/api/account/ios/login", params={"state": state, "challenge": challenge},
                               follow_redirects=False)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(login.await_args.args[1], self.origin + "/api/account/callback")
        google_state = login.await_args.kwargs["state"]

        with patch.object(StarletteOAuth2App, "authorize_access_token", new_callable=AsyncMock) as google:
            google.return_value = {"userinfo": {"sub": "google-123", "email": "fan@example.com", "email_verified": True}}
            redirect = web.get("/api/account/callback", params={"state": google_state}, follow_redirects=False)
        callback = urlsplit(redirect.headers["location"])
        self.assertEqual((callback.scheme, callback.netloc), ("com.getsportsslate.ios", "auth"))
        params = parse_qs(callback.query)
        self.assertEqual(params["state"], [state])
        self.assertEqual(web.cookies[self.cookie], web_session)

        with TestClient(self.app, base_url=self.origin) as phone:
            code = params["code"][0]
            headers = {"Origin": self.origin}
            self.assertEqual(phone.get("/session").json(), {"user": None})
            attempt = {"code": code, "verifier": verifier}
            self.assertEqual(phone.post("/ios/exchange", json=attempt).status_code, 403)
            self.assertEqual(phone.post("/ios/exchange", headers=headers,
                                        json={**attempt, "verifier": "x" * 43}).status_code, 401)
            redeemed = phone.post("/ios/exchange", headers=headers, json=attempt)
            self.assertEqual(redeemed.status_code, 204)
            self.assertIn("HttpOnly", redeemed.headers["set-cookie"])
            self.assertIn("Secure", redeemed.headers["set-cookie"])
            self.assertNotEqual(phone.cookies[self.cookie], web_session)
            self.assertEqual(phone.get("/favorites").json(),
                             {"favorites": [{"sport": "cfb", "team_id": "130", "label": "Michigan"}]})
            self.assertEqual(phone.post("/ios/exchange", headers=headers, json=attempt).status_code, 401)
            self.assertEqual(phone.post("/logout", headers=headers).status_code, 200)
            self.assertEqual(phone.get("/session").json(), {"user": None})
        self.assertIsNotNone(web.get("/api/account/session").json()["user"])

    def test_ios_exchange_rejects_an_expired_code(self):
        verifier = "v" * 43
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        code = self.store.create_ios_code("google-123", "fan@example.com", challenge)
        with patch("services.accounts.time.time", return_value=time.time() + IOS_CODE_LIFETIME + 1):
            response = self.client.post("/ios/exchange", headers={"Origin": self.origin},
                                        json={"code": code, "verifier": verifier})
        self.assertEqual(response.status_code, 401)
        self.assertNotIn(self.cookie, self.client.cookies)

    def test_deleting_an_account_removes_its_data_and_every_session(self):
        session = self.store.start_session("google-123", "fan@example.com", None)
        other_device = self.store.start_session("google-123", "fan@example.com", None)
        self.store.set_favorite("google-123", "cfb", "130", "Michigan", True)
        self.store.set_favorite_game("google-123", "nba", "401", "2026-12-09", "Celtics at Knicks", True)
        self.store.set_preferences("google-123", {"live_major_only": True})
        self.store.start_session("google-456", "other@example.com", None)
        self.store.set_favorite("google-456", "cfb", "130", "Michigan", True)
        client = self.enterContext(TestClient(self.app, base_url=self.origin, cookies={self.cookie: session}))
        headers = {"Origin": self.origin}

        self.assertEqual(client.post("/delete").status_code, 403)
        mismatch = client.post("/delete", headers={**headers, "X-SportsSlate-Account": token_hash("google-456")})
        self.assertEqual(mismatch.status_code, 409)
        deleted = client.post("/delete", headers={**headers, "X-SportsSlate-Account": token_hash("google-123")})
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(deleted.json(), {"user": None})
        self.assertIn(self.cookie + '=""', deleted.headers["set-cookie"])

        for token in (session, other_device):
            with TestClient(self.app, base_url=self.origin, cookies={self.cookie: token}) as device:
                self.assertEqual(device.get("/session").json(), {"user": None})
        self.assertEqual(self.store.list_favorites("google-123"), [])
        self.assertEqual(self.store.get_preferences("google-123"), {})
        self.assertEqual(len(self.store.list_favorites("google-456")), 1)
        with TestClient(self.app, base_url=self.origin) as guest:
            self.assertEqual(guest.post("/delete", headers=headers).status_code, 401)

    def test_apple_sign_in_creates_a_separate_account_that_deletion_revokes(self):
        apple = AsyncMock(spec=AppleSignIn)
        apple.verify.return_value = {"sub": "001234.abcd", "email": "relay@privaterelay.appleid.com"}
        apple.refresh_token.return_value = "apple-refresh"
        app = create_account_app(self.origin, "client", "secret", "temporary-secret", self.store, apple)
        sign_in = {"identity_token": "a.b.c", "authorization_code": "c0de.1", "nonce": "n" * 43}
        headers = {"Origin": self.origin}

        with TestClient(app, base_url=self.origin) as phone:
            self.assertEqual(phone.post("/apple/native", json=sign_in).status_code, 403)
            response = phone.post("/apple/native", headers=headers, json=sign_in)
            self.assertEqual(response.status_code, 204)
            self.assertIn("HttpOnly", response.headers["set-cookie"])
            apple.verify.assert_awaited_with("a.b.c", "n" * 43)
            user = phone.get("/session").json()["user"]
            self.assertEqual(user, {"email": "relay@privaterelay.appleid.com",
                                    "id": token_hash("apple:001234.abcd"), "provider": "apple",
                                    "providers": ["apple"]})

            # Apple sends the email only the first time; later sign-ins keep the saved one.
            apple.verify.return_value = {"sub": "001234.abcd", "email": None}
            self.assertEqual(phone.post("/apple/native", headers=headers, json=sign_in).status_code, 204)
            self.assertEqual(phone.get("/session").json()["user"]["email"], "relay@privaterelay.appleid.com")

            self.assertEqual(phone.post("/delete", headers=headers).status_code, 200)
            apple.revoke.assert_awaited_once_with("apple-refresh")
            self.assertEqual(phone.get("/session").json(), {"user": None})

        apple.verify.side_effect = AppleSignInError("InvalidClaimError")
        with TestClient(app, base_url=self.origin) as phone:
            self.assertEqual(phone.post("/apple/native", headers=headers, json=sign_in).status_code, 401)
            self.assertNotIn(self.cookie, phone.cookies)
        with TestClient(self.app, base_url=self.origin) as phone:
            self.assertEqual(phone.post("/apple/native", headers=headers, json=sign_in).status_code, 404)

    def test_apple_sign_in_with_a_matching_verified_email_joins_the_google_account(self):
        google = self.store.start_session("google-123", "Fan@Example.com", None)
        self.store.set_favorite("google-123", "nhl", "1", "Devils", True)
        self.store.start_session("google-456", "other@example.com", None)
        apple = AsyncMock(spec=AppleSignIn)
        apple.verify.return_value = {"sub": "001234.abcd", "email": "fan@example.com"}
        apple.refresh_token.return_value = "apple-refresh"
        app = create_account_app(self.origin, "client", "secret", "temporary-secret", self.store, apple)
        sign_in = {"identity_token": "a.b.c", "authorization_code": "c0de.1", "nonce": "n" * 43}
        headers = {"Origin": self.origin}

        with TestClient(app, base_url=self.origin) as phone:
            self.assertEqual(phone.post("/apple/native", headers=headers, json=sign_in).status_code, 204)
            user = phone.get("/session").json()["user"]
            self.assertEqual(user, {"email": "Fan@Example.com", "id": token_hash("google-123"),
                                    "provider": "google", "providers": ["apple", "google"]})
            self.assertEqual(phone.get("/favorites").json()["favorites"][0]["label"], "Devils")
            # Later Apple sign-ins, which carry no email, still reach the same account.
            apple.verify.return_value = {"sub": "001234.abcd", "email": None}
            self.assertEqual(phone.post("/apple/native", headers=headers, json=sign_in).status_code, 204)
            self.assertEqual(phone.get("/session").json()["user"]["id"], token_hash("google-123"))

            # Deleting the shared account removes it for both sign-ins and revokes Apple's token.
            self.assertEqual(phone.post("/delete", headers=headers).status_code, 200)
            apple.revoke.assert_awaited_once_with("apple-refresh")
        with TestClient(self.app, base_url=self.origin, cookies={self.cookie: google}) as browser:
            self.assertEqual(browser.get("/session").json(), {"user": None})
        with TestClient(app, base_url=self.origin) as phone:
            self.assertEqual(phone.post("/apple/native", headers=headers, json=sign_in).status_code, 204)
            self.assertEqual(phone.get("/session").json()["user"]["id"], token_hash("apple:001234.abcd"))
        self.assertEqual(self.store.list_favorites("google-123"), [])

    def test_google_sign_in_joins_an_apple_account_only_when_the_email_was_shared(self):
        self.store.start_session("apple:001", "fan@example.com", None)
        self.store.start_session("apple:002", None, None)
        with patch.object(StarletteOAuth2App, "authorize_access_token", new_callable=AsyncMock) as exchange:
            exchange.return_value = {"userinfo": {"sub": "google-123", "email": "fan@example.com",
                                                  "email_verified": True}}
            self.client.get("/callback", follow_redirects=False)
            self.assertEqual(self.client.get("/session").json()["user"]["id"], token_hash("apple:001"))
            self.client.post("/logout", headers={"Origin": self.origin})
            # The "Apple ID" placeholder saved when Apple hides the email never matches anyone.
            exchange.return_value = {"userinfo": {"sub": "google-789", "email": "Apple ID",
                                                  "email_verified": True}}
            self.client.get("/callback", follow_redirects=False)
            self.assertEqual(self.client.get("/session").json()["user"]["id"], token_hash("google-789"))

    def test_favorites_persist_between_sessions_and_are_scoped_to_the_account_and_sport(self):
        college_team = {"sport": "cfb", "team_id": "130", "label": "Michigan Wolverines", "saved": True}
        league = {"sport": "nhl", "saved": True}
        origin = {"Origin": self.origin}
        self.assertEqual(self.client.get("/favorites").status_code, 401)
        self.assertEqual(self.client.put("/favorites", headers=origin, json=league).status_code, 401)

        first_session = self.store.start_session("first-user", "first@example.com", None)
        self.client.cookies.set(self.cookie, first_session)
        self.assertEqual(self.client.put("/favorites", headers={"Origin": "https://other.test"}, json=league).status_code, 403)
        for favorite in (college_team, college_team, {**college_team, "sport": "cbb"}, league):
            self.assertEqual(self.client.put("/favorites", headers=origin, json=favorite).status_code, 200)

        second_session = self.store.start_session("first-user", "first@example.com", None)
        other_account = self.store.start_session("second-user", "second@example.com", None)
        with (
            TestClient(self.app, base_url=self.origin, cookies={self.cookie: second_session}) as other_browser,
            TestClient(self.app, base_url=self.origin, cookies={self.cookie: other_account}) as different_user,
        ):
            stored = other_browser.get("/favorites")
            self.assertEqual(stored.headers["cache-control"], "no-store")
            self.assertEqual({(item["sport"], item["team_id"]) for item in stored.json()["favorites"]},
                             {("cfb", "130"), ("cbb", "130"), ("nhl", "")})
            self.assertEqual(different_user.get("/favorites").json(), {"favorites": []})
            stale_account = {**origin, "X-SportsSlate-Account": token_hash("first-user")}
            self.assertEqual(different_user.get("/favorites", headers=stale_account).status_code, 409)
            self.assertEqual(different_user.put("/favorites", headers=stale_account, json=league).status_code, 409)
            self.assertEqual(other_browser.put("/favorites", headers=origin, json={
                **college_team, "saved": False,
            }).status_code, 200)
        remaining = self.client.get("/favorites").json()["favorites"]
        self.assertEqual({item["sport"] for item in remaining}, {"cbb", "nhl"})

    def test_game_favorites_are_distinct_from_team_favorites(self):
        token = self.store.start_session("first", "first@example.com", None)
        self.client.cookies.set(self.cookie, token)
        origin = {"Origin": self.origin}
        team = {"sport": "cbb", "team_id": "84", "label": "Indiana", "saved": True}
        game = {"sport": "cbb", "event_id": "84", "date": "2026-12-07",
                "label": "Indiana at Iowa", "saved": True}
        for selection in (team, game, game):
            self.assertEqual(self.client.put("/favorites", headers=origin, json=selection).status_code, 200)
        favorites = self.client.get("/favorites").json()["favorites"]
        self.assertEqual(len(favorites), 2)
        self.assertIn({key: value for key, value in game.items() if key != "saved"}, favorites)
        self.assertEqual(self.client.put("/favorites", headers=origin, json={**game, "saved": False}).status_code, 200)
        self.assertEqual(self.client.get("/favorites").json()["favorites"],
                         [{"sport": "cbb", "team_id": "84", "label": "Indiana"}])

    def test_favorites_scoreboard_takes_explicit_sports_and_needs_no_account(self):
        with (
            TestClient(scoreboard.app, base_url=self.origin) as client,
            patch.object(scoreboard, "get_day_slate", return_value={"games": [{"id": "game"}]}) as slate,
        ):
            response = client.get("/api/scoreboard?date=2026-12-04&sport=nba&sport=nhl")
            self.assertEqual(response.json()["games"], [{"id": "game"}])
            self.assertEqual(slate.call_args.args[0], ["nba", "nhl"])
            self.assertEqual(client.get("/api/scoreboard?date=2026-12-04").status_code, 422)

    def test_preferences_sync_by_account_without_overwriting_unrelated_fields(self):
        origin = {"Origin": self.origin}
        self.assertEqual(self.client.get("/preferences").status_code, 401)
        first_token = self.store.start_session("first", "first@example.com", None)
        self.client.cookies.set(self.cookie, first_token)
        self.assertEqual(self.client.get("/preferences").json(), {"preferences": {}})
        self.assertEqual(self.client.patch("/preferences", json={"live_major_only": True}).status_code, 403)

        legacy = {"visible_sports": ["cfb", "cbb"], "live_major_only": True}
        prefs = self.client.patch("/preferences?initialize=true", headers=origin, json=legacy)
        self.assertEqual(prefs.json(), {"preferences": legacy})
        self.assertEqual(prefs.headers["cache-control"], "no-store")
        second_token = self.store.start_session("first", "first@example.com", None)
        other_token = self.store.start_session("other", "other@example.com", None)
        with (
            TestClient(self.app, base_url=self.origin, cookies={self.cookie: second_token}) as second_browser,
            TestClient(self.app, base_url=self.origin, cookies={self.cookie: other_token}) as other_account,
        ):
            self.assertEqual(second_browser.get("/preferences").json(), {"preferences": legacy})
            football = {"cfb_division": "all", "cfb_conference": "p4:bigten"}
            basketball = {"cbb_min_thrill": 60, "cbb_conference": "conf:7", "game_card_view": "expanded"}
            self.assertEqual(second_browser.patch("/preferences", headers=origin, json=football).status_code, 200)
            self.assertEqual(self.client.patch("/preferences", headers=origin, json={"cbb_conference": "top25"}).status_code, 200)
            self.assertEqual(self.client.patch("/preferences", headers=origin, json=basketball).status_code, 200)
            automatic = {"league_selection_mode": "automatic", "automatic_leagues": ["cbb", "nhl"]}
            self.assertEqual(self.client.patch("/preferences", headers=origin, json=automatic).status_code, 200)
            expected = {**legacy, **football, **basketball, **automatic}
            stale_import = second_browser.patch("/preferences?initialize=true", headers=origin, json={
                "visible_sports": ["nhl"],
                "live_major_only": False,
            })
            self.assertEqual(stale_import.json(), {"preferences": expected})
            self.assertEqual(second_browser.get("/preferences").json(), {"preferences": expected})
            stale_tab = {**origin, "X-SportsSlate-Account": token_hash("first")}
            self.assertEqual(other_account.get("/preferences", headers=stale_tab).status_code, 409)
            self.assertEqual(other_account.patch("/preferences", headers=stale_tab, json=football).status_code, 409)
            self.assertEqual(other_account.get("/preferences").json(), {"preferences": {}})
            for invalid in ({"date": "2026-12-04"}, {"visible_sports": []}, {"cfb_division": "d3"},
                            {"cbb_min_thrill": 41}, {"live_major_only": "true"}, {"game_card_view": "large"},
                            {"automatic_leagues": ["cbb", "cbb"]}, {"league_selection_mode": "other"}):
                self.assertEqual(self.client.patch("/preferences", headers=origin, json=invalid).status_code, 422)

    def test_team_search_distinguishes_school_programs_and_handles_a_feed_outage(self):
        def directory(sport):
            if sport == "nhl":
                raise ValueError("sample upstream outage")
            if sport not in ("cbb", "cfb", "wvb"):
                return Snapshot([], 0)
            return Snapshot([
                {"sport": sport, "team_id": "130", "label": "Michigan Wolverines", "aliases": ["Michigan", "MICH"]},
                {"sport": sport, "team_id": "127", "label": "Michigan State Spartans", "aliases": ["Michigan State", "MSU"]},
            ], 0)

        with (
            TestClient(scoreboard.app, base_url=self.origin) as client,
            patch("services.team_search.get_team_directory_snapshot", side_effect=directory),
        ):
            response = client.get("/api/teams/search", params={"q": "Michigan"})
            self.assertEqual(response.status_code, 200)
            result = response.json()
            self.assertEqual({team["sport"] for team in result["teams"][:3]}, {"cbb", "cfb", "wvb"})
            self.assertEqual({team["team_id"] for team in result["teams"][:3]}, {"130"})
            self.assertEqual(result["unavailable_sports"], ["nhl"])
            basketball = client.get("/api/teams/search", params={"q": "MICH basketball"}).json()
            self.assertEqual({team["sport"] for team in basketball["teams"]}, {"cbb"})
            self.assertEqual(client.get("/api/teams/search", params={"q": "M"}).status_code, 422)

    def test_college_hockey_favorites_and_visible_sports_use_existing_account_records(self):
        self.client.cookies.set(self.cookie, self.store.start_session("hockey-fan", "fan@example.com", None))
        headers = {"Origin": self.origin}
        for item in ({"sport": "mch", "saved": True},
                     {"sport": "mch", "team_id": "127", "label": "Michigan State Spartans", "saved": True}):
            self.assertEqual(self.client.put("/favorites", headers=headers, json=item).status_code, 200)
        self.assertEqual({row["team_id"] for row in self.client.get("/favorites").json()["favorites"]}, {"", "127"})
        self.assertEqual(self.client.patch("/preferences", headers=headers, json={
            "visible_sports": list(scoreboard.SPORTS),
        }).json()["preferences"]["visible_sports"], list(scoreboard.SPORTS))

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
