import unittest
from unittest.mock import patch
from urllib.robotparser import RobotFileParser

from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import app
from services import explore, snapshots
from services.profile_limits import ProfileLimits


class ProfileTests(unittest.TestCase):
    def test_crawl_is_limited_before_fetch_and_live_scores_still_work(self):
        guard = ProfileLimits()
        client = TestClient(app)
        with (patch("services.profile_limits.limits", guard),
              patch("routers.explore.get_player", return_value=None) as player,
              patch("routers.explore.get_team", return_value=None) as team,
              patch("app.get_live_slate", return_value={"live": []})):
            for i in range(12):
                self.assertEqual(client.get(f"/players/cbb/{i+1}").status_code, 404)
            response = client.get("/teams/cbb/10")
            self.assertEqual(response.status_code, 429)
            self.assertGreater(int(response.headers["Retry-After"]), 0)
            team.assert_not_called()
            self.assertEqual(player.call_count, 12)
            self.assertEqual(client.get("/api/live").json(), {"live": []})
            other = TestClient(app, client=("192.0.2.2", 1234))
            self.assertEqual(other.get("/teams/cbb/10").status_code, 404)
            self.assertEqual(guard.active, 0)

    def test_refill_and_distributed_limits(self):
        with patch("services.profile_limits.monotonic", return_value=100) as clock:
            guard = ProfileLimits()
            for i in range(4):
                guard.enter(str(i))
            with self.assertRaises(HTTPException):
                guard.enter("other")
            for i in range(4):
                guard.leave()
            for i in range(20):
                guard.enter(str(i))
                guard.leave()
            with self.assertRaises(HTTPException):
                guard.enter("new")
            clock.return_value += 1
            guard.enter("new")
            guard.leave()
            guard = ProfileLimits()
            for _ in range(12):
                guard.enter("one")
                guard.leave()
            with self.assertRaises(HTTPException):
                guard.enter("one")
            clock.return_value += 6
            guard.enter("one")
            guard.leave()

    def test_robots(self):
        response = TestClient(app).get("/robots.txt")
        self.assertTrue(response.headers["content-type"].startswith("text/plain"))
        rules = RobotFileParser()
        rules.parse(response.text.splitlines())
        for path in ("/teams/nfl/1", "/players/cbb/123", "/api/live", "/games"):
            self.assertFalse(rules.can_fetch("bot", path))
        self.assertTrue(rules.can_fetch("bot", "/"))

    def test_separate_budgets_and_private_metrics(self):
        self.assertIsNot(explore.snapshots, snapshots.snapshots)
        self.assertEqual(explore.snapshots.max_bytes + snapshots.snapshots.max_bytes, 64 * 1024**2)
        for pool, key, label in [("explore", ("players", "private"), "players"),
                                 ("player_search", ("private",), "player_search")]:
            cache = snapshots.SnapshotCache(name=pool)
            with self.assertLogs("uvicorn.error") as output:
                cache.get(key, dict, 10)
                cache.get(("teams", "private"), dict, 10)
            self.assertEqual(len(output.output), 1)
            self.assertIn(label, output.output[0])
            self.assertNotIn("private", output.output[0])

    def test_webview_can_render_wait_page_without_bypassing_limit(self):
        guard = ProfileLimits()
        agent = "Mozilla/5.0 (iPhone) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148"
        with (patch("services.profile_limits.limits", guard),
              patch("routers.explore.get_player") as player,
              patch("services.profile_limits.monotonic", return_value=guard.global_bucket[1])):
            for _ in range(12):
                guard.enter("testclient")
                guard.leave()
            client = TestClient(app)
            for ua, status in [(agent, 200), (agent + " Safari/604.1", 429)]:
                response = client.get("/players/cbb/123", headers={"Accept": "text/html", "User-Agent": ua})
                self.assertEqual(response.status_code, status)
                self.assertIn("Try again in a moment", response.text)
                self.assertNotIn("offline", response.text)
                self.assertEqual(response.headers["retry-after"], "6")
                self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertEqual(client.get("/players/cbb/123").status_code, 429)
            player.assert_not_called()
