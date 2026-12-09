import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from routers.accounts import create_account_app
from services.accounts import AccountStore, token_hash
from services.apple_push import ApplePush
from services.game_alerts import GameAlertWatcher, alert_kinds, alert_message, is_close_late


NOW = datetime(2026, 12, 12, 1, 0, tzinfo=timezone.utc)
DEVICE = "ab" * 32
OTHER_DEVICE = "cd" * 32


def game(**changes) -> dict:
    card = {
        "id": "401", "sport": "nba", "title": "Celtics @ Knicks", "away": "Celtics", "home": "Knicks",
        "away_team_id": "2", "home_team_id": "18", "state": "pre", "start": (NOW + timedelta(minutes=10)).isoformat(),
        "away_score": None, "home_score": None, "period": None, "clock": None, "detail": "8:10 PM", "network": "ESPN",
    }
    return {**card, **changes}


class AlertRuleTests(unittest.TestCase):
    def test_starting_soon_only_within_fifteen_minutes(self):
        self.assertEqual(alert_kinds(game(), NOW), {"start"})
        self.assertEqual(alert_kinds(game(start=(NOW + timedelta(minutes=40)).isoformat()), NOW), set())
        self.assertEqual(alert_kinds(game(start=(NOW - timedelta(minutes=2)).isoformat()), NOW), set())
        self.assertEqual(alert_message("start", game(), NOW), {"title": "Celtics @ Knicks", "body": "Starts in 10 min on ESPN"})

    def test_close_late_means_the_final_minutes_within_the_sport_margin_or_overtime(self):
        live = {"state": "in", "away_score": 100, "home_score": 98}
        self.assertTrue(is_close_late(game(**live, period=4, clock=110.0)))
        self.assertFalse(is_close_late(game(**live, period=4, clock=400.0)))
        self.assertFalse(is_close_late(game(**live, period=3, clock=110.0)))
        self.assertFalse(is_close_late(game(state="in", away_score=110, home_score=98, period=4, clock=60.0)))
        self.assertTrue(is_close_late(game(state="in", away_score=120, home_score=98, period=5, clock=200.0)))
        self.assertTrue(is_close_late(game(sport="mlb", state="in", away_score=3, home_score=2, period=9)))
        self.assertFalse(is_close_late(game(sport="mlb", state="in", away_score=5, home_score=2, period=9)))
        self.assertFalse(is_close_late(game(sport="wvb", state="in", away_score=2, home_score=2, period=5)))
        self.assertEqual(alert_message("close", game(**live, period=4, clock=110.0, detail="1:50 - 4th"), NOW),
                         {"title": "Close game: Celtics @ Knicks", "body": "Celtics 100, Knicks 98 · 1:50 - 4th"})

    def test_finals_are_recent_only(self):
        final = {"state": "post", "away_score": 101, "home_score": 99, "detail": "Final/OT"}
        self.assertEqual(alert_kinds(game(**final, start=(NOW - timedelta(hours=3)).isoformat()), NOW), {"final"})
        self.assertEqual(alert_kinds(game(**final, start=(NOW - timedelta(days=2)).isoformat()), NOW), set())
        self.assertEqual(alert_message("final", game(**final), NOW),
                         {"title": "Final (Final/OT)", "body": "Celtics 101, Knicks 99"})


class WatcherTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.store = AccountStore(f"sqlite:///{Path(directory) / 'accounts.sqlite3'}")
        self.store.start_session("fan", "fan@example.com", None)
        self.store.set_favorite("fan", "nba", "18", "Knicks", True)
        self.store.register_device("fan", DEVICE, "production")
        self.push = AsyncMock(spec=ApplePush)
        self.push.send.return_value = "sent"
        self.cards = []
        self.watcher = GameAlertWatcher(self.store, self.push, load_cards=lambda sports, now: self.cards)

    def run_once(self, now=NOW):
        return asyncio.run(self.watcher.run_once(now))

    def test_nothing_is_sent_until_alerts_are_turned_on(self):
        self.cards = [game()]
        self.assertEqual(self.run_once(), 0)
        self.store.set_alert_settings("fan", {"start": True, "close": False, "final": False})
        self.assertEqual(self.run_once(), 1)
        device, environment, payload = self.push.send.await_args.args
        self.assertEqual((device, environment), (DEVICE, "production"))
        self.assertEqual(payload["aps"]["alert"]["body"], "Starts in 10 min on ESPN")
        # Each alert goes out once.
        self.assertEqual(self.run_once(NOW + timedelta(minutes=1)), 0)

    def test_only_followed_games_and_chosen_alert_kinds(self):
        self.store.set_alert_settings("fan", {"start": False, "close": True, "final": False})
        self.cards = [game(), game(id="402", away_team_id="1", home_team_id="3", state="in", period=4,
                                    clock=30.0, away_score=90, home_score=90)]
        self.assertEqual(self.run_once(), 0)
        self.cards = [game(state="in", period=4, clock=30.0, away_score=90, home_score=89)]
        self.assertEqual(self.run_once(), 1)

    def test_a_final_needs_the_game_to_have_been_seen_live(self):
        self.store.set_alert_settings("fan", {"start": False, "close": False, "final": True})
        final = game(state="post", away_score=99, home_score=101, detail="Final",
                     start=(NOW - timedelta(hours=2)).isoformat())
        self.cards = [final]
        self.assertEqual(self.run_once(), 0)  # Ended before anyone was watching.
        self.cards = [game(id="403", state="in", period=2, clock=300.0, away_score=40, home_score=44)]
        self.assertEqual(self.run_once(), 0)
        self.cards = [{**final, "id": "403"}]
        self.assertEqual(self.run_once(), 1)
        self.assertEqual(self.push.send.await_args.args[2]["aps"]["alert"], {"title": "Final", "body": "Celtics 99, Knicks 101"})

    def test_saved_games_alert_and_dead_tokens_are_forgotten(self):
        self.store.set_favorite("fan", "nba", "18", "Knicks", False)
        self.store.set_favorite_game("fan", "nba", "401", "2026-12-11", "Celtics @ Knicks", True)
        self.store.register_device("fan", OTHER_DEVICE, "development")
        self.store.set_alert_settings("fan", {"start": True, "close": False, "final": False})
        self.push.send.side_effect = lambda device, *_args, **_kw: "gone" if device == OTHER_DEVICE else "sent"
        self.cards = [game()]
        self.assertEqual(self.run_once(), 1)
        self.assertEqual(self.store.get_alert_settings("fan")["devices"], 1)

    def test_deleting_the_account_removes_devices_settings_and_history(self):
        self.store.set_alert_settings("fan", {"start": True, "close": True, "final": True})
        self.cards = [game()]
        self.run_once()
        self.store.delete_account("fan")
        self.assertEqual(self.store.alert_audience(), [])
        self.assertFalse(self.store.alert_claimed("nba", "401", "start", "fan"))


class ApplePushTests(unittest.TestCase):
    def test_signed_request_to_the_right_server_and_dead_tokens(self):
        import httpx
        from joserfc import jwt
        from joserfc.jwk import ECKey

        key = ECKey.generate_key("P-256")
        push = ApplePush("TEAM123456", "KEY1234567", key.as_pem(private=True).decode(), "com.getsportsslate.ios")
        requests = []

        def answer(request):
            requests.append(request)
            if request.url.path.endswith(OTHER_DEVICE):
                return httpx.Response(410, json={"reason": "Unregistered"})
            return httpx.Response(200)

        push._client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
        payload = {"aps": {"alert": {"title": "t", "body": "b"}}}
        self.assertEqual(asyncio.run(push.send(DEVICE, "production", payload, "nba-401-start")), "sent")
        self.assertEqual(asyncio.run(push.send(OTHER_DEVICE, "development", payload)), "gone")
        first, second = requests
        self.assertEqual(str(first.url), f"https://api.push.apple.com/3/device/{DEVICE}")
        self.assertEqual(second.url.host, "api.sandbox.push.apple.com")
        self.assertEqual(first.headers["apns-topic"], "com.getsportsslate.ios")
        self.assertEqual(first.headers["apns-push-type"], "alert")
        self.assertEqual(first.headers["apns-collapse-id"], "nba-401-start")
        token = jwt.decode(first.headers["authorization"].removeprefix("bearer "), key)
        self.assertEqual(token.header["kid"], "KEY1234567")
        self.assertEqual(token.claims["iss"], "TEAM123456")


class AlertEndpointTests(unittest.TestCase):
    origin = "https://sports-slate.test"
    cookie = "__Host-sports_slate_session"

    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.store = AccountStore(f"sqlite:///{Path(directory) / 'accounts.sqlite3'}")
        self.push = AsyncMock(spec=ApplePush)

    def client(self, push=True) -> TestClient:
        app = create_account_app(self.origin, "client", "secret", "temporary-secret", self.store,
                                 push=self.push if push else None)
        client = TestClient(app, base_url=self.origin)
        client.cookies.set(self.cookie, self.store.start_session("fan", "fan@example.com", None))
        return client

    def test_settings_devices_and_sign_out(self):
        client = self.client()
        account = {"X-SportsSlate-Account": token_hash("fan")}
        origin = {"Origin": self.origin}
        self.assertEqual(client.get("/alerts", headers=account).json(),
                         {"start": False, "close": False, "final": False, "devices": 0, "available": True})
        settings = {"start": True, "close": False, "final": True}
        self.assertEqual(client.put("/alerts", headers=account, json=settings).status_code, 403)
        saved = client.put("/alerts", headers={**origin, **account}, json=settings).json()
        self.assertEqual(saved, {**settings, "devices": 0, "available": True})
        self.assertEqual(client.put("/alerts", headers={**origin, **account}, json={"start": "yes"}).status_code, 422)

        self.assertEqual(client.post("/push/devices", headers=origin, json={"token": "not-hex"}).status_code, 422)
        self.assertEqual(client.post("/push/devices", headers=origin, json={"token": DEVICE}).status_code, 204)
        self.assertEqual(client.get("/alerts", headers=account).json()["devices"], 1)
        self.assertEqual(self.store.alert_audience(), [])  # No favorites yet.

        self.assertEqual(client.post("/logout", headers=origin, json={"device_token": DEVICE}).status_code, 200)
        self.assertEqual(self.store.get_alert_settings("fan")["devices"], 0)
        with TestClient(client.app, base_url=self.origin) as guest:
            self.assertEqual(guest.post("/push/devices", headers=origin, json={"token": DEVICE}).status_code, 401)

    def test_test_alert_goes_to_the_accounts_iphones_and_is_rate_limited(self):
        client = self.client()
        headers = {"Origin": self.origin, "X-SportsSlate-Account": token_hash("fan")}
        self.push.send.return_value = "sent"
        self.assertEqual(client.post("/alerts/test", headers={"X-SportsSlate-Account": token_hash("fan")}).status_code, 403)
        client.post("/push/devices", headers={"Origin": self.origin}, json={"token": DEVICE})
        self.assertEqual(client.post("/alerts/test", headers=headers).json(), {"devices": 1, "sent": 1})
        self.assertEqual(self.push.send.await_args.args[:2], (DEVICE, "production"))
        self.assertEqual(client.post("/alerts/test", headers=headers).status_code, 429)

    def test_plain_sign_out_still_works_and_alerts_report_when_push_is_off(self):
        client = self.client(push=False)
        self.assertFalse(client.get("/alerts", headers={"X-SportsSlate-Account": token_hash("fan")}).json()["available"])
        self.assertEqual(client.post("/logout", headers={"Origin": self.origin}).status_code, 200)


if __name__ == "__main__":
    unittest.main()
