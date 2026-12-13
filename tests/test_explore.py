import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import app
from services import directory_search, explore, game_details, rankings
from services.profile_limits import ProfileLimits
from services.snapshots import Snapshot, SnapshotCache


PLATTEVILLE = {"id": "272", "displayName": "Wisconsin Platteville Pioneers", "recordSummary": "10-1"}
HARDIN_SIMMONS = {"id": "2187", "displayName": "Hardin-Simmons Cowboys"}


class ExploreTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("services.profile_limits.limits", ProfileLimits()))
        self.client = TestClient(app)

    def test_team_stats_uses_requested_season_and_keeps_zero_values(self):
        data = {
            "team": {"id": "10", "displayName": "Yankees"},
            "season": {"displayName": "2026", "name": "Off Season"},
            "requestedSeason": {"displayName": "2026", "name": "Regular Season"},
            "results": {"stats": {"categories": [{"name": "batting", "displayName": "Batting", "stats": [
                {"name": "runs", "displayName": "Runs", "displayValue": "0"},
                {"name": "homeRuns", "displayName": "Home Runs", "displayValue": "--"},
            ]}]}},
        }
        with patch.object(explore, "_feed", return_value=data) as feed:
            response = self.client.get("/teams/mlb/10?tab=stats")
        self.assertEqual(response.status_code, 200)
        self.assertIn("/teams/10/statistics", feed.call_args.args[0])
        self.assertEqual(feed.call_args.kwargs["seasontype"], 2)
        self.assertIn('aria-current="page">Stats', response.text)
        self.assertIn("Regular Season", response.text)
        self.assertIn("<dd>0</dd>", response.text)
        self.assertNotIn("Home Runs", response.text)

    def test_basketball_team_stats_show_only_key_metrics(self):
        def stat(name, label, value):
            return {"name": name, "displayName": label, "displayValue": value}

        data = {
            "team": {"id": "2378", "displayName": "UMBC Retrievers"},
            "results": {"stats": {"categories": [
                {"name": "general", "stats": [
                    stat("avgRebounds", "Rebounds Per Game", "36.4"),
                    stat("gamesStarted", "Games Started", "0"),
                    stat("avgMinutes", "Minutes Per Game", "200.0"),
                    stat("totalRebounds", "Rebounds", "437"),
                    stat("rebounds", "Rebounds", "437"),
                ]},
                {"name": "offensive", "stats": [
                    stat("avgPoints", "Points Per Game", "67.8"),
                    stat("freeThrowPct", "Free Throw Percentage", "74.3"),
                ]},
            ]}},
        }
        with patch.object(explore, "_feed", return_value=data):
            response = self.client.get("/teams/cbb/2378?tab=stats")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Rebounds Per Game", response.text)
        self.assertIn("<dd>67.8</dd>", response.text)
        self.assertIn("<dd>74.3%</dd>", response.text)
        for omitted in ("Games Started", "Minutes Per Game", "437"):
            self.assertNotIn(omitted, response.text)

    def test_rankings_page_shows_the_selected_college_poll_and_team_links(self):
        team = {"id": "61", "location": "Georgia", "name": "Bulldogs",
                "logo": "https://a.espncdn.com/i/teamlogos/ncaa/500/61.png"}
        data = {"rankings": [
            {"type": "ap", "ranks": [{"current": 2, "team": team}]},
            {"type": "cfp", "date": "2026-12-06T08:00Z", "ranks": [
                {"current": 1, "previous": 3, "recordSummary": "12-1", "team": team},
            ]},
        ]}
        with patch.object(rankings, "_feed", return_value=data):
            response = self.client.get("/rankings?sport=cfb")
            explicit_ap = self.client.get("/rankings?sport=cfb&poll=ap")
        with patch.object(rankings, "_feed", return_value={"rankings": data["rankings"][:1]}):
            fallback = self.client.get("/rankings?sport=cfb")
        self.assertIn('<h2 id="rankingEdition">CFP Rankings</h2>', response.text)
        self.assertIn('<option value="cfp" selected>', response.text)
        self.assertIn('<h2 id="rankingEdition">AP Top 25</h2>', explicit_ap.text)
        self.assertIn('<option value="ap" selected>', fallback.text)
        self.assertIn('<h2 id="rankingEdition">AP Top 25</h2>', fallback.text)
        self.assertIn("Dec 6, 2026", response.text)
        self.assertIn("Georgia Bulldogs", response.text)
        self.assertIn("12-1", response.text)
        self.assertIn('data-detail-parent="rankings" href="/teams/cfb/61"', response.text)
        self.assertIn('href="/standings?sport=cfb">Standings', response.text)

    def test_espn_power_rankings_require_a_complete_order_and_ignore_editorial_links(self):
        teams = [
            {"team_id": "24", "label": "San Diego Padres", "aliases": ["Padres"]},
            {"team_id": "19", "label": "Los Angeles Dodgers", "aliases": ["Dodgers"]},
        ]
        article = (
            "<h2>Editor's Picks</h2>"
            "<h2><strong>1.</strong> <a href='/mlb/team/padres'>San Diego Padres</a></h2>"
            "<h3>2. <a href='/mlb/team/dodgers'>Los Angeles Dodgers</a> (10-2)</h3>"
        )
        rows = rankings._article_rows(article, teams, expected=2)
        self.assertEqual([(row["rank"], row["team"]["id"], row["record"]) for row in rows],
                         [(1, "24", ""), (2, "19", "10-2")])
        with self.assertRaises(ValueError):
            rankings._article_rows(article, teams, expected=3)

    def test_espn_power_rankings_choose_the_new_article_and_refresh_within_five_minutes(self):
        teams = [{"team_id": "1", "label": "Detroit Lions"}, {"team_id": "2", "label": "Chicago Bears"}]
        for sport in rankings.PRO_LEAGUES:
            base = f"https://www.espn.com/{sport}/story/_/id"
            old = f"{base}/50645384/older-rankings"
            new = f"{base}/50715453/newer-rankings"
            search = {"results": [{"contents": [
                {"displayName": f"{sport.upper()} Power Rankings", "link": {"web": old}, "published": "2026-12-08T17:49:03Z"},
                {"displayName": f"{sport.upper()} Power Rankings", "link": {"web": new}, "published": "2026-12-08T17:05:42Z"},
            ]}]}
            with (
                self.subTest(sport=sport),
                patch.object(rankings, "snapshots", wraps=SnapshotCache()) as snapshots,
                patch.object(rankings, "PRO_LEAGUES", {sport: 2}),
                patch.object(rankings, "get_team_directory_snapshot", return_value=Snapshot(teams, 123)),
                patch.object(rankings.requests, "get") as get,
            ):
                get.return_value.json.return_value = search
                get.return_value.text = '<h2>1. Detroit Lions</h2><h2>2. Chicago Bears</h2>"datePublished":"2026-12-08"'
                data = rankings.get_power_rankings(sport)
                self.assertEqual(data["source"], new)
                self.assertEqual(data["date"], "Dec 8, 2026")
                self.assertEqual(get.call_args_list[1].args[0], new)
                self.assertEqual(snapshots.get.call_args.kwargs["ttl"], 300)

    def test_espn_college_polls_refresh_within_five_minutes(self):
        with patch.object(rankings, "_feed", return_value={}) as feed:
            for sport, polls in rankings.COLLEGE_POLLS.items():
                with self.subTest(sport=sport):
                    rankings.get_college_poll(sport, next(iter(polls)))
                    self.assertEqual(feed.call_args.kwargs["ttl"], 300)

    def test_college_hockey_player_uses_espn_core_and_college_hockey_has_no_standings(self):
        athlete = {
            "id": "5275453", "displayName": "Chris Able", "position": {"displayName": "Defense"},
            "team": {"$ref": "http://sports.core.api.espn.com/v2/sports/hockey/leagues/mens-college-hockey/seasons/2027/teams/194?lang=en"},
        }
        team = {"id": "194", "displayName": "Ohio State Buckeyes"}
        with (
            patch.object(explore, "_feed", side_effect=[athlete, {"team": team}]) as feed,
            patch("routers.explore.get_standings") as standings,
        ):
            player = self.client.get("/players/mch/5275453")
            disabled = self.client.get("/standings?sport=mch", follow_redirects=False)
        self.assertEqual(player.status_code, 200)
        self.assertIn("/teams/mch/194?tab=roster", player.text)
        self.assertIn("Chris Able", player.text)
        self.assertIn("/leagues/mens-college-hockey/athletes/5275453", feed.call_args_list[0].args[0])
        self.assertEqual(disabled.headers["location"], "/standings")
        standings.assert_not_called()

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

    def test_pga_directory_surfaces_golfers_in_suggestions_and_full_search(self):
        other_players = [{"sport": "cfb", "player_id": str(i), "label": "Justin Thomas", "team": "College team"}
                         for i in range(1, 7)]
        teams = {"teams": [], "unavailable_sports": [], "has_more": False}

        def directory_page(_url, *, params, timeout):
            items = [{"id": "4848", "displayName": "Justin Thomas"}] if params["page"] == 2 else []
            response = unittest.mock.Mock()
            response.json.return_value = {"pageCount": 2, "items": items}
            return response

        with (
            patch.object(directory_search, "golfer_cache", SnapshotCache()),
            patch.object(directory_search, "search_teams", return_value=teams),
            patch.object(directory_search, "_search_players", return_value=(other_players, False)),
            patch.object(directory_search.requests, "get", side_effect=directory_page) as upstream,
        ):
            suggestions = self.client.get("/api/directory/search?q=Justin+Thomas")
            results = self.client.get("/explore?q=Justin+Thomas")
        self.assertEqual(suggestions.json()["players"][0], {
            "label": "Justin Thomas", "detail": "PGA Tour", "url": "/players/pga/4848",
        })
        self.assertIn('href="/players/pga/4848"', results.text)
        self.assertEqual(upstream.call_count, 2)

    def test_golfer_profile_shows_season_stats_results_and_leaderboard_return(self):
        golfer = {"id": "3470", "displayName": "Rory McIlroy", "citizenship": "Northern Ireland", "turnedPro": 2007}
        tournament = {
            "id": "42", "shortName": "Masters Tournament", "date": "2026-04-12T12:00:00Z",
            "competitions": [{"competitors": [{"score": {"displayValue": "-12", "value": 276}, "stats": [
                {"name": "amount", "displayValue": "$4,500,000"},
                {"name": "officialAmount", "displayValue": "$0"},
            ], "status": {
                "type": {"state": "post"}, "position": {"displayName": "1"},
            }}]}],
        }
        overview = {
            "statistics": {"displayName": "2026 Season Overview", "displayNames": ["Wins"], "splits": [
                {"displayName": "Majors", "stats": ["1"]}, {"displayName": "PGA Tour", "stats": ["2"]},
            ]},
            "recentTournaments": [{"slug": "pga", "eventsStats": [tournament]}],
        }
        context = "from_leaderboard=1&date=2026-04-12"
        with patch.object(explore, "_feed", side_effect=[{"athlete": golfer}, overview] * 2) as feed:
            profile = self.client.get(f"/players/pga/3470?{context}")
            results = self.client.get(f"/players/pga/3470?tab=games&{context}")
        self.assertIn("/sports/golf/pga/athletes/3470", feed.call_args_list[0].args[0])
        self.assertIn("Northern Ireland", profile.text)
        self.assertIn("<dt>Wins</dt><dd>2</dd>", profile.text)
        self.assertIn("tab=games&amp;from_leaderboard=1&amp;date=2026-04-12", profile.text)
        self.assertIn("Masters Tournament", results.text)
        self.assertIn("<td>-12</td><td>276</td><td>$4,500,000</td>", results.text)
        self.assertIn('href="/ui?sport=pga&amp;date=2026-04-12"', results.text)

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
        athlete = {"id": "123", "displayName": "Test Player", "displayJersey": "#0", "position": {"name": "Quarterback"}}
        payload = {"team": PLATTEVILLE, "athletes": [{"position": "offense", "items": [athlete]}]}

        def feed(url, **options):
            return payload if url.endswith("/roster") else None

        with patch.object(explore, "_feed", side_effect=feed):
            roster = self.client.get("/teams/cfb/272?tab=roster")
            player = self.client.get("/players/cfb/123?team=272")
            missing = self.client.get("/players/cfb/123?team=2187")
        self.assertIn('/players/cfb/123?team=272', roster.text)
        self.assertEqual(player.status_code, 200)
        self.assertIn("Quarterback · #0", player.text)
        self.assertNotIn("##0", player.text)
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

    def test_standings_ignore_other_league_filters_and_skip_the_volleyball_feed(self):
        data = {
            "groups": [
                {"id": "1", "name": "East", "rows": []},
                {"id": "2", "name": "West", "rows": []},
            ],
            "columns": ["W", "L"],
            "season": "2026–27",
        }
        with patch("routers.explore.get_standings", return_value=data) as standings:
            removed = self.client.get("/standings?sport=wvb", follow_redirects=False)
            self.assertEqual(removed.status_code, 307)
            self.assertEqual(removed.headers["location"], "/standings")
            standings.assert_not_called()
            stale = self.client.get("/standings?sport=nba&division=d3&group=cfb%2Fd3%2F145")
            standings.assert_called_once_with("nba", "fbs")
            selected = self.client.get("/standings?sport=nba&group=nba%2Ffbs%2F2")
        self.assertNotIn('value="wvb"', stale.text)
        self.assertNotIn('name="division"', stale.text)
        self.assertIn('data-standings-group="nba/fbs/1">', stale.text)
        self.assertIn('data-standings-group="nba/fbs/2">', stale.text)
        self.assertIn('data-standings-group="nba/fbs/1" hidden>', selected.text)
        self.assertIn('data-standings-group="nba/fbs/2">', selected.text)

    def test_mlb_division_tables_rank_by_win_percentage_and_keep_the_league_filter(self):
        def record(team, wins, losses, gap):
            return {"team": team, "stats": [
                {"name": "wins", "displayValue": str(wins)},
                {"name": "losses", "displayValue": str(losses)},
                {"name": "gamesBehind", "displayValue": "99"},
                {"name": "divisionGamesBehind", "displayValue": gap},
            ]}

        standings = {"season": {"year": 2027}, "children": [
            {"id": "7", "name": "American League", "children": [{"id": "1", "name": "American League East",
                "standings": {"season": 2026, "entries": [record(PLATTEVILLE, 9, 9, "3.5"), record(HARDIN_SIMMONS, 9, 2, "-")]}}]},
            {"id": "8", "name": "National League", "children": [{"id": "4", "name": "National League East",
                "standings": {"entries": [record(PLATTEVILLE, 8, 3, "-")]}}]},
        ]}
        with patch.object(explore, "_feed", return_value=standings) as feed:
            data = explore.get_standings("mlb", "fbs")
            response = self.client.get("/standings?sport=mlb&group=mlb%2Ffbs%2F7")
            independent = self.client.get("/standings?sport=mlb&mlb_division=east")
            combined = self.client.get("/standings?sport=mlb&league=nl&mlb_division=east")
        self.assertEqual(feed.call_args.kwargs["level"], 3)
        self.assertEqual(data["season"], 2026)
        self.assertEqual(data["groups"][0]["name"], "American League East")
        self.assertEqual(data["groups"][0]["rows"][0]["team"]["id"], HARDIN_SIMMONS["id"])
        leader = data["groups"][0]["rows"][0]
        self.assertEqual(leader["sort_values"][2], 9 / 11)
        self.assertEqual(leader["sort_values"][3], 0)
        self.assertEqual(response.status_code, 200)
        self.assertIn('name="league" aria-label="MLB league"', response.text)
        self.assertIn('name="mlb_division" aria-label="MLB division"', response.text)
        al_east = 'data-standing-conference="al" data-standing-division="east"'
        nl_east = 'data-standing-conference="nl" data-standing-division="east"'
        self.assertIn(al_east + ">", response.text)
        self.assertIn(nl_east + " hidden>", response.text)
        self.assertIn(al_east + ">", independent.text)
        self.assertIn(nl_east + ">", independent.text)
        self.assertIn(al_east + " hidden>", combined.text)
        self.assertIn(nl_east + ">", combined.text)
        self.assertNotIn("Data from ESPN", combined.text)

    def test_pro_conferences_limit_divisions_and_clear_an_incompatible_pair(self):
        entries = [{"team": PLATTEVILLE, "stats": []}]
        feed = {"children": [
            {"id": "5", "name": "Eastern Conference", "children": [
                {"id": "1", "name": "Atlantic", "standings": {"entries": entries}},
                {"id": "2", "name": "Central", "standings": {"entries": entries}},
            ]},
            {"id": "6", "name": "Western Conference", "children": [
                {"id": "4", "name": "Pacific", "standings": {"entries": entries}},
            ]},
        ]}
        with patch.object(explore, "_feed", return_value=feed) as mocked:
            stale = self.client.get("/standings?sport=nba&conference=west&pro_division=atlantic")
            valid = self.client.get("/standings?sport=nba&conference=east&pro_division=central")
            legacy = self.client.get("/standings?sport=nba&group=nba%2Ffbs%2F6")
        self.assertEqual(mocked.call_args.kwargs["level"], 3)
        east = 'data-standing-conference="east" data-standing-division="atlantic"'
        central = 'data-standing-conference="east" data-standing-division="central"'
        west = 'data-standing-conference="west" data-standing-division="pacific"'
        self.assertIn(east + " hidden>", stale.text)
        self.assertIn(west + ">", stale.text)
        self.assertIn(west + ">", legacy.text)
        self.assertIn(east + " hidden>", valid.text)
        self.assertIn(central + ">", valid.text)

    def test_wild_card_standings_use_published_seeds_and_mark_the_cutoff(self):
        def entry(seed, wins, losses):
            return {"team": {"id": str(seed), "displayName": f"Team {seed}"}, "stats": [
                {"name": "playoffSeed", "displayValue": str(seed)},
                {"name": "wins", "displayValue": str(wins)},
                {"name": "losses", "displayValue": str(losses)},
                {"name": "ties", "displayValue": "0"},
            ]}

        # Team 5 and Team 6 have the same record, but the feed gives Team 5 the higher seed.
        teams = [entry(6, 80, 82), entry(1, 98, 64), entry(7, 77, 85), entry(4, 85, 77), entry(5, 80, 82)]
        baseball = {"children": [{"id": "7", "name": "American League", "children": [
            {"id": "1", "name": "American League East", "standings": {"entries": teams}},
        ]}]}
        football = {"children": [{"id": "8", "name": "American Football Conference", "children": [
            {"id": "4", "name": "AFC East", "standings": {"entries": teams}},
        ]}]}
        with patch.object(explore, "_feed", side_effect=[baseball, football]):
            mlb = explore.get_standings("mlb", "fbs", wild_card=True)
            nfl = self.client.get("/standings?sport=nfl&view=wild-card&conference=afc")
        rows = mlb["groups"][0]["rows"]
        self.assertEqual([row["team"]["id"] for row in rows], ["4", "5", "6", "7"])
        self.assertEqual([(row["seed"], row["division"]) for row in mlb["groups"][0]["leaders"]],
                         [(1, "American League East")])
        self.assertEqual([row["values"][-1] for row in rows], ["+5", "-", "-", "3"])
        self.assertEqual([row["in_wild_card"] for row in rows], [True, True, True, False])
        self.assertEqual(nfl.status_code, 200)
        self.assertIn("AFC standings", nfl.text)
        self.assertIn("AFC division leaders", nfl.text)
        self.assertIn("/static/js/detail_navigation.js?v=", nfl.text)
        leaders_html, race_html = nfl.text.split("Wild Card race", 1)
        self.assertIn('data-detail-parent="standings" href="/teams/nfl/4"', leaders_html)
        self.assertNotIn('/teams/nfl/4"', race_html)
        self.assertIn('data-detail-parent="standings" href="/teams/nfl/5"', race_html)
        self.assertNotIn('name="pro_division"', nfl.text)
        self.assertEqual(nfl.text.count('class="wild-card-position"'), 3)
        self.assertIn('aria-sort="ascending"', nfl.text)

    def test_roster_links_carry_back_context_through_player_tabs(self):
        player = {"id": "123", "displayName": "Test Player"}
        roster = {"team": PLATTEVILLE, "athletes": [player]}
        profile = {"athlete": {**player, "team": PLATTEVILLE}}
        with patch.object(explore, "_feed", side_effect=[roster, profile]):
            team = self.client.get("/teams/cfb/272?tab=roster")
            detail = self.client.get("/players/cfb/123?team=272&from_roster=1")
        self.assertIn('href="/players/cfb/123?team=272&amp;from_roster=1" data-detail-parent="roster"', team.text)
        self.assertIn("Back to Roster", detail.text)
        self.assertIn('href="/teams/cfb/272?tab=roster"', detail.text)
        self.assertIn("tab=games&amp;team=272&amp;from_roster=1", detail.text)

    def test_team_tabs_keep_the_link_back_to_the_selected_game(self):
        context = "date=2026-12-05&game=401937274&team=272"
        roster = {"team": PLATTEVILLE, "athletes": []}
        with patch.object(explore, "_feed", return_value=roster):
            response = self.client.get(f"/teams/cfb/272?tab=roster&{context}")
        escaped = context.replace("&", "&amp;")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Back to game", response.text)
        self.assertIn(f'href="/ui?sport=cfb&amp;{escaped}"', response.text)
        self.assertIn(f'href="/teams/cfb/272?{escaped}"', response.text)

    def test_player_tabs_keep_the_link_back_to_the_same_game_stats(self):
        player = {"id": "123", "displayName": "Test Player", "team": PLATTEVILLE}
        context = "team=272&game=401937274&date=2026-12-05&stats=away"
        with patch.object(explore, "_feed", return_value={"athlete": player}):
            overview = self.client.get(f"/players/cfb/123?{context}")
            log = self.client.get(f"/players/cfb/123?tab=games&{context}")
        escaped = context.replace("&", "&amp;")
        for response in (overview, log):
            self.assertEqual(response.status_code, 200)
            self.assertIn("Back to game stats", response.text)
            self.assertIn(f'href="/ui?sport=cfb&amp;{escaped}"', response.text)
        self.assertIn(f'href="/players/cfb/123?tab=games&amp;{escaped}"', overview.text)
        self.assertIn(f'href="/players/cfb/123?{escaped}"', log.text)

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
