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

    def test_shared_tbd_ids_do_not_merge_quarterfinal_paths(self):
        def matchup(round_name, *seeds):
            game = event(round_name, [str(seed) if seed else "TBD" for seed in seeds])
            for team, seed in zip(game["competitions"][0]["competitors"], seeds):
                team.update(id=str(seed or -2), curatedRank={"current": seed or 99})
            return game

        games = [matchup("First Round", seed, 17 - seed) for seed in (6, 5, 7, 8)]
        games.extend(matchup("Quarterfinal", seed, None) for seed in (2, 3, 1, 4))
        games.append(event("National Championship", []))
        bracket = build_bracket(games, date(2025, 12, 19))
        first, quarters = bracket[0][1], bracket[1][1]
        self.assertEqual([(a["teams"][0]["id"], b["teams"][0]["id"])
                          for a, b in zip(first, quarters)],
                         [("8", "1"), ("5", "4"), ("7", "2"), ("6", "3")])
