import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import app
from services import directory_search, explore, game_details
from services.snapshots import Snapshot


PLATTEVILLE = {"id": "272", "displayName": "Wisconsin Platteville Pioneers", "recordSummary": "10-1"}
HARDIN_SIMMONS = {"id": "2187", "displayName": "Hardin-Simmons Cowboys"}


class ExploreTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_search_suggestions_point_to_team_and_player_pages(self):
        data = {
            "teams": [{"sport": "mlb", "team_id": "1", "label": "Baltimore Orioles"}],
            "players": [{"sport": "mlb", "player_id": "2", "label": "Sample Player", "team": "Baltimore Orioles"}],
            "unavailable_sports": [], "players_unavailable": False, "has_more": False,
        }
        with patch("routers.explore.search_directory", return_value=data):
            suggestions = self.client.get("/api/directory/search?q=balt")
            results = self.client.get("/explore?q=balt")
        self.assertEqual(suggestions.json()["teams"][0]["url"], "/teams/mlb/1")
        self.assertEqual(suggestions.json()["players"][0]["url"], "/players/mlb/2")
        self.assertIn('/players/mlb/2', results.text)
        self.assertIn('/teams/mlb/1', results.text)
        for path in ("/ui", "/explore"):
            html = self.client.get(path).text
            self.assertIn('id="directoryQuery"', html)
            self.assertIn("/static/js/directory_search.js?v=", html)

    def test_player_search_uses_numeric_athlete_ids_and_matches_partial_names(self):
        player = {
            "id": "a-guid", "uid": "s:40~l:46~a:1966", "defaultLeagueSlug": "nba",
            "displayName": "LeBron James", "subtitle": "Philadelphia 76ers",
        }
        with patch.object(directory_search.requests, "get") as get:
            get.return_value.json.return_value = {"results": [
                {"type": "article", "contents": [player]},
                {"type": "player", "contents": [
                    player, player, {**player, "defaultLeagueSlug": "unsupported"},
                    {**player, "displayName": "Unrelated Player"},
                ]},
            ]}
            matches = directory_search._fetch_players("lebr ja")
        self.assertEqual(matches, [{"sport": "nba", "player_id": "1966", "label": "LeBron James",
                                    "team": "Philadelphia 76ers"}])

    def test_lower_division_schedule_keeps_postseason_and_opponent_link(self):
        event = {
            "id": "401937274", "date": "2026-12-05T18:00:00Z", "competitions": [{
                "competitors": [{"homeAway": "away", "team": HARDIN_SIMMONS}, {"homeAway": "home", "team": PLATTEVILLE}],
                "notes": [{"headline": "NCAA Division III Football Championship - Third Round"}],
                "status": {"type": {"state": "pre", "name": "STATUS_SCHEDULED"}},
            }],
        }
        with patch.object(explore, "_feed", return_value={"team": PLATTEVILLE, "events": [event]}):
            response = self.client.get("/teams/cfb/272")
        self.assertEqual(response.status_code, 200)
        self.assertIn("1:00 PM ET", response.text)
        self.assertIn("Third Round", response.text)
        self.assertIn('/teams/cfb/2187', response.text)
        self.assertIn("/ui?sport=cfb&amp;game=401937274&amp;date=2026-12-05&amp;team=272", response.text)

    def test_schedule_game_falls_back_to_the_team_feed_when_absent_from_the_scoreboard(self):
        event = {
            "id": "401937274", "date": "2026-12-05T18:00:00Z", "competitions": [{
                "competitors": [
                    {"homeAway": "away", "team": HARDIN_SIMMONS, "score": {"value": 7}},
                    {"homeAway": "home", "team": PLATTEVILLE, "score": {"value": 14}},
                ],
                "status": {"type": {"state": "post", "name": "STATUS_FINAL"}},
            }],
        }
        with (
            patch.object(game_details, "get_scoreboard_snapshot", return_value=Snapshot({"events": []}, 0)),
            patch.object(game_details, "get_game_summary", return_value=Snapshot({"plays": []}, 0)),
            patch.object(explore, "_feed", return_value={"team": PLATTEVILLE, "events": [event]}),
        ):
            result = self.client.get("/api/game-details/cfb/401937274?date=2026-12-05&team=272")
            wrong_date = self.client.get("/api/game-details/cfb/401937274?date=2026-12-04&team=272")
        self.assertEqual(result.status_code, 200)
        game = result.json()["game"]
        self.assertEqual((game["status_state"], game["away_score"], game["home_score"]), ("post", 7, 14))
        self.assertEqual(wrong_date.status_code, 404)

    def test_roster_links_to_a_player_when_only_the_roster_has_a_profile(self):
        athlete = {"id": "123", "displayName": "Test Player", "jersey": "8", "position": {"name": "Quarterback"}}
        payload = {"team": PLATTEVILLE, "athletes": [{"position": "offense", "items": [athlete]}]}

        def feed(url, **options):
            return payload if url.endswith("/roster") else None

        with patch.object(explore, "_feed", side_effect=feed):
            roster = self.client.get("/teams/cfb/272?tab=roster")
            player = self.client.get("/players/cfb/123?team=272")
            missing = self.client.get("/players/cfb/123?team=2187")
        self.assertIn('/players/cfb/123?team=272', roster.text)
        self.assertEqual(player.status_code, 200)
        self.assertIn("Quarterback", player.text)
        self.assertIn("Wisconsin Platteville Pioneers", player.text)
        self.assertEqual(missing.status_code, 404)

    def test_standings_use_overall_and_conference_stats_and_preserve_zero(self):
        entry = {
            "team": PLATTEVILLE,
            "stats": [
                {"name": "wins", "type": "wins", "displayValue": "10"},
                {"name": "overall", "type": "total", "displayValue": "10-1"},
                {"name": "vs. Conf.", "type": "vsconf", "displayValue": "7-0"},
                {"name": "wins", "type": "homerecord_wins", "displayValue": "5"},
                {"name": "streak", "type": "streak", "displayValue": "W2"},
                {"name": "losses", "type": "losses", "value": 0},
            ],
        }
        data = {"children": [{"id": "31", "name": "WIAC", "standings": {"entries": [entry]}}]}
        with patch.object(explore, "_feed", return_value=data) as feed:
            response = self.client.get("/standings?sport=cfb&division=d3")
            self.assertEqual(response.status_code, 200)
            self.assertIn("7-0", response.text)
            self.assertIn("10-1", response.text)
            self.assertIn("W2", response.text)
            self.assertEqual(feed.call_args.kwargs["group"], 58)
            pro = explore.get_standings("nfl", "fbs")
        self.assertEqual(pro["groups"][0]["rows"][0]["values"][:2], ["10", 0])

    def test_game_log_matches_stat_names_and_links_the_opponent(self):
        athlete = {"id": "123", "displayName": "Test Player", "team": {"id": "17", "displayName": "Lakers"},
                   "statsSummary": {"statistics": [{"name": "points", "shortDisplayName": "PTS", "displayValue": "12"}]}}
        game_log = {
            "labels": ["MIN", "PTS"], "names": ["minutes", "points"],
            "events": {"42": {"gameDate": "2026-12-04T23:00:00Z", "atVs": "vs", "gameResult": "W", "score": "100-96",
                               "opponent": {"id": "2", "displayName": "Boston Celtics"}}},
            "seasonTypes": [{"categories": [{"events": [{"eventId": "42", "stats": ["35", "14"]}]}]}],
        }
        with patch.object(explore, "_feed", side_effect=[{"athlete": athlete}, game_log]):
            response = self.client.get("/players/nba/123?tab=games")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Recent games", response.text)
        self.assertIn('/teams/nba/2', response.text)
        self.assertIn("<td>14</td>", response.text)
        self.assertNotIn("<td>35</td>", response.text)
