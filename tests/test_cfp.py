from datetime import date
from unittest import TestCase

from services.cfp import build_bracket


def event(round_name, names):
    return {
        "date": "2026-01-20T00:30Z",
        "status": {"type": {"state": "post"}},
        "competitions": [{
            "notes": [{"headline": "College Football Playoff " + round_name}],
            "competitors": [{"team": {"displayName": name}} for name in names],
        }],
    }


class PlayoffTests(TestCase):
    def test_waits_for_matchups(self):
        games = [event("First Round", ["TBD", "TBD"]), event("National Championship", [])]
        self.assertIsNone(build_bracket(games, date(2025, 12, 1)))

    def test_championship_day_eastern(self):
        games = [event("First Round", ["A", "B"]), event("National Championship", ["A", "C"])]
        self.assertTrue(build_bracket(games, date(2026, 1, 19)))
        self.assertIsNone(build_bracket(games, date(2026, 1, 20)))
        games[-1]["status"]["type"]["state"] = "in"
        self.assertTrue(build_bracket(games, date(2026, 1, 20)))

    def test_scoreboard_uses_cached_visibility_without_fetching(self):
        from unittest.mock import patch
        from app import app, render_scoreboard

        with patch("app.current_bracket") as feed:
            for active in (True, False):
                with patch.object(app.state, "playoff_active", active):
                    html = render_scoreboard().body
                    self.assertIn(b'id="cfpLink"', html)
                    self.assertEqual(b'id="cfpLink" hidden' in html, not active)
            feed.assert_not_called()
