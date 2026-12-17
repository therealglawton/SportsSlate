from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from threading import Barrier
import unittest
from unittest.mock import Mock, call, patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import app
from services import build, espn, espn_analytics, game_details, mlb_espn, nfl_weeks, pga_espn, slate, torvik
from services.play_by_play import play_log
from services.basketball_situation import basketball_situation
from services.snapshots import Snapshot, SnapshotCache


class BusySaturdayTests(unittest.TestCase):
    def test_demo_has_a_direct_url_and_uses_the_shared_scoreboard(self):
        with TestClient(app) as client:
            demo = client.get("/dev/busy-saturday")
            public = client.get("/ui")
        self.assertEqual(demo.status_code, 200)
        self.assertEqual(demo.headers["X-Robots-Tag"], "noindex")
        self.assertIn("busy_saturday.js", demo.text)
        self.assertNotIn("busy_saturday.js", public.text)
        for shared in ('id="cardBoard"', '/static/js/ui.js?', '/static/js/game_details.js?', '/static/css/ui.css?'):
            self.assertIn(shared, demo.text)
            self.assertIn(shared, public.text)


def game(event_id, state, start="2025-11-15T19:00:00Z", situation=None):
    competition = {
        "date": start,
        "status": {"type": {"state": state, "shortDetail": "6:30 - Q3"}},
        "competitors": [
            {"homeAway": "away", "score": "0", "team": {"id": "1", "shortDisplayName": "Bills", "abbreviation": "BUF"}},
            {"homeAway": "home", "score": "7", "team": {"id": "2", "shortDisplayName": "Lions", "abbreviation": "DET"}},
        ],
    }
    if situation is not None:
        competition["situation"] = situation
    return {"id": event_id, "competitions": [competition]}


class NflWeekTests(unittest.TestCase):
    def test_week_uses_espn_calendar_and_each_games_eastern_date(self):
        def week(number, label, start, end):
            return {"value": number, "label": label, "startDate": start, "endDate": end}

        calendar = {"season": {"year": 2026}, "leagues": [{"calendar": [
            {"value": "2", "label": "Regular Season", "entries": [
                week("13", "Week 13", "2026-12-02T08:00Z", "2026-12-09T07:59Z"),
            ]},
            {"value": "3", "label": "Postseason", "entries": [
                week("1", "Wild Card", "2027-01-13T08:00Z", "2027-01-20T07:59Z"),
            ]},
        ]}]}
        scoreboard = {"events": [
            game("1", "post", "2026-12-04T01:15Z"),
            game("2", "in", "2026-12-08T01:15Z"),
        ]}
        placeholder = game("3", "pre", "2027-01-16T05:00Z")
        placeholder["competitions"][0]["timeValid"] = False
        with (
            patch.object(nfl_weeks, "snapshots", SnapshotCache()),
            patch.object(nfl_weeks, "_feed", side_effect=[calendar, scoreboard, {"events": [placeholder]}]) as feed,
        ):
            regular = nfl_weeks.get_nfl_week(date(2026, 12, 7))
            same_week = nfl_weeks.get_nfl_week(date(2026, 12, 6))
            postseason = nfl_weeks.get_nfl_week(date(2027, 1, 16))

        self.assertEqual(regular["week"]["label"], "Week 13")
        self.assertEqual(regular["week"]["end"], "2026-12-08")
        self.assertEqual([event["game_date"] for event in regular["games"]], ["2026-12-03", "2026-12-07"])
        self.assertEqual(same_week["games"], regular["games"])
        self.assertEqual(postseason["season"], 2026)
        self.assertEqual(postseason["week"]["label"], "Wild Card")
        self.assertEqual(postseason["games"][0]["game_date"], "2027-01-16")
        self.assertIsNone(postseason["games"][0]["start_utc"])
        self.assertEqual(feed.call_args_list, [call(2026, 2, 1), call(2026, 2, 13), call(2026, 3, 1)])


class CollegeHockeyTests(unittest.TestCase):
    def test_college_hockey_preserves_live_scores_and_final_overtime_details(self):
        live = game("401923166", "in")
        final = game("401923168", "post")
        for event, detail in ((live, "End of 2nd"), (final, "Final/OT")):
            competition = event["competitions"][0]
            competition["status"]["type"]["shortDetail"] = detail
            competition["venue"] = {"fullName": "Schottenstein Center"}
            for team, name, goals in zip(competition["competitors"], ("Michigan State", "Ohio State"), (4, 5)):
                team["team"]["displayName"] = name
                team["score"] = str(goals)
                team["linescores"] = [{"period": period, "value": 1} for period in range(1, 5)]
        scores = Mock(status_code=200)
        scores.json.return_value = {"events": [live, final]}
        summary = Mock()
        summary.json.return_value = {"boxscore": {"teams": [], "players": []}, "plays": []}
        with (
            patch.object(espn, "snapshots", SnapshotCache()),
            patch.object(game_details, "snapshots", SnapshotCache()),
            patch.object(espn.requests, "get", side_effect=[scores, summary]) as get,
        ):
            board = build.build_games_for_date("20251115", "2025-11-15", "mch")
            active, = slate.get_live_slate(["mch"], date(2025, 11, 15))["live"]
            details = game_details.get_game_details("mch", "401923168", date(2025, 11, 15))
        self.assertIn("/hockey/mens-college-hockey/scoreboard", get.call_args_list[0].args[0])
        self.assertEqual((active["sport"], active["detail"], active["home_score"]), ("mch", "End of 2nd", 5))
        self.assertEqual(board["games"][1]["away_score"], 4)
        self.assertEqual(details["game"]["venue"], "Schottenstein Center")
        self.assertEqual(details["game"]["status_detail"], "Final/OT")
        self.assertEqual(details["game"]["period_scores"][-1], {"period": 4, "home": 1, "away": 1})
        self.assertEqual(details["plays"], [])


class TorvikTests(unittest.TestCase):
    def test_season_cache_preserves_pregame_odds_for_completed_games(self):
        row = [None] * 55
        row[:9] = ["game-id", "12/1/26", "", "", "Duke -2.0, 77-75 (58%)", 80.5, 0, 0, "Duke"]
        row[12:15] = [1, 77, "Florida"]
        row[18:21] = [0, 75, 69.5]
        row[23] = 1
        row[46:48] = [4, 11]
        future = row.copy()
        future[1], future[12], future[18], future[23] = "12/5/26", 0.575, 0.425, 0
        response = Mock()
        response.json.return_value = [row, future]
        with (
            patch.object(torvik, "snapshots", SnapshotCache()),
            patch.object(torvik.requests, "get", return_value=response) as get,
        ):
            completed, = torvik.fetch_projections("2026-12-01")
            upcoming, = torvik.fetch_projections("2026-12-05")
        get.assert_called_once_with("https://barttorvik.com/2027_super_sked.json", timeout=5)
        self.assertEqual(completed["HomeWP"], 42)
        self.assertEqual(upcoming["HomeWP"], 42.5)
        self.assertEqual(upcoming["PredTempo"], 69.5)
        self.assertEqual(upcoming["VisitorRank"], 4)

    def test_team_ratings_match_espn_aliases_and_reuse_a_season_snapshot(self):
        response = Mock(content=(
            b"rank,team,oe Rank,de Rank,adjt\n"
            b"3,Connecticut,7,2,68.1\n"
            b"37,Mississippi,49,25,70.8\n"
            b"50,Incomplete,NaN,30,69.7\n"
            b"60,Other,80,1,70.8\n"
        ))
        with (
            patch.object(torvik, "snapshots", SnapshotCache()),
            patch.object(torvik.requests, "get", return_value=response) as get,
        ):
            comparison = torvik.get_team_comparison(date(2026, 12, 2), "UConn", "Ole Miss")
            partial = torvik.get_team_comparison(date(2027, 2, 1), "Incomplete", "UConn")
        get.assert_called_once_with("https://barttorvik.com/2027_team_results.csv", timeout=5)
        self.assertEqual(comparison["away"], {
            "rank": 3, "adj_offense_rank": 7, "adj_defense_rank": 2, "adj_tempo_rank": 3,
        })
        self.assertEqual(comparison["home"]["rank"], 37)
        self.assertEqual(comparison["home"]["adj_tempo_rank"], 1)
        self.assertIsNone(partial["away"])
        self.assertEqual(partial["home"], comparison["away"])


class SnapshotTests(unittest.TestCase):
    def test_concurrent_viewers_reuse_one_fetch(self):
        cache = SnapshotCache()
        viewers = Barrier(6)
        upstream = Mock(return_value={"events": []})

        def read():
            viewers.wait(timeout=5)
            return cache.get(("scoreboard", "nfl"), upstream, ttl=2)

        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda _: read(), range(6)))

        upstream.assert_called_once()
        self.assertTrue(all(result is results[0] for result in results))

    def test_failed_refresh_keeps_original_timestamp_and_recovers(self):
        cache = SnapshotCache()
        key = ("scoreboard", "nfl")
        scores = {"events": [game("live", "in")]}
        with patch("services.snapshots.time.time", return_value=100):
            cache.get(key, lambda: scores, ttl=2)

        upstream = Mock(side_effect=HTTPException(502))
        with patch("services.snapshots.time.time", return_value=103), self.assertLogs("services.snapshots"):
            stale = cache.get(key, upstream, ttl=2)
            self.assertEqual(cache.get(key, upstream, ttl=2), stale)
        self.assertEqual(stale, Snapshot(scores, 100, stale=True))
        upstream.assert_called_once()

        with patch("services.snapshots.time.time", return_value=106):
            updated = cache.get(key, lambda: {"events": []}, ttl=2)
        self.assertEqual(updated, Snapshot({"events": []}, 106))


class ScoreboardTests(unittest.TestCase):
    def test_live_football_shares_scores_links_and_situation(self):
        situation = {
            "possession": "1", "downDistanceText": "3rd & Goal at DET 4", "lastPlay": {"text": "Gain of seven."},
        }
        upstream = Mock(return_value={"events": [game("live", "in", situation=situation), game("final", "post")]})
        with patch.object(espn, "snapshots", SnapshotCache()), patch.object(espn, "fetch_scoreboard", upstream):
            for sport in ("nfl", "cfb"):
                with self.subTest(sport=sport):
                    result = build.build_games_for_date("20251115", "2025-11-15", sport)
                    links = espn.urls_by_event_id("20251115", sport)
                    live, final = result["games"]
                    self.assertEqual(live["url"], links["live"])
                    self.assertEqual((live["away_score"], live["home_score"]), (0, 7))
                    self.assertEqual(live["football_live"]["possession"], "away")
                    self.assertEqual(live["football_live"]["down_distance"], "3rd & Goal")
                    self.assertEqual(live["football_live"]["ball_position"], "DET 4")
                    self.assertEqual(live["football_live"]["field_percent"], 96)
                    self.assertEqual(final["status_state"], "post")
                    self.assertNotIn("football_live", final)
        self.assertEqual(upstream.call_args_list, [call("20251115", "nfl"), call("20251115", "cfb")])

    def test_football_maps_ball_spot_with_different_espn_abbreviation(self):
        event = game("123", "in", situation={
            "shortDownDistanceText": "2nd & 6", "possessionText": "BUF 34", "yardLine": 34,
        })
        event["competitions"][0]["competitors"][0]["team"]["abbreviation"] = "TOL"
        event["competitions"][0]["competitors"][1]["team"]["abbreviation"] = "BUFF"
        parsed, = espn.parse_games({"events": [event]}, football=True)
        self.assertEqual(parsed["football_live"]["ball_position"], "BUF 34")
        self.assertEqual(parsed["football_live"]["field_percent"], 66)

    def test_football_scoring_transitions_replace_the_previous_ball_spot(self):
        for play_type, play_text, action, team in [
            ("Passing Touchdown", "Touchdown", "conversion", "home"),
            ("Passing Touchdown", "TOUCHDOWN, kick attempt good", "receive", "away"),
            ("Field Goal Good", "Field goal is good", "receive", "away"),
        ]:
            with self.subTest(play=play_text):
                event = game("123", "in", situation={
                    "downDistanceText": "3rd & 2 at BUF 5",
                    "lastPlay": {"type": {"text": play_type}, "team": {"id": "2"}, "text": play_text},
                })
                event["competitions"][0]["status"].update(period=4, clock=79)
                parsed, = espn.parse_games({"events": [event]}, football=True)
                situation = parsed["football_live"]
                self.assertEqual((situation["next_action"], situation["next_team"]), (action, team))
                self.assertEqual((situation["down_distance"], situation["ball_position"]), ("", ""))

    def test_lower_division_football_uses_the_same_events_for_favorites_and_details(self):
        kickoff = "2026-12-05T18:00Z"
        event = game("401937274", "pre", kickoff)
        competition = event["competitions"][0]
        competition["competitors"][0]["team"].update(id="2810", shortDisplayName="Hardin-Simmons")
        competition["competitors"][1]["team"].update(id="272", shortDisplayName="UW-Platteville")
        competition["status"]["type"] = {"state": "pre", "name": "STATUS_SCHEDULED"}
        competition["notes"] = [{"type": "event", "headline": "Division III Championship - Third Round"}]
        response = Mock(status_code=200)
        response.json.return_value = {"events": [event]}
        selected = date(2026, 12, 5)
        with (
            patch.object(espn, "snapshots", SnapshotCache()),
            patch.object(game_details, "snapshots", SnapshotCache()),
            patch.object(espn.requests, "get", return_value=response) as get,
            patch.object(game_details, "_fetch_espn_summary", return_value={}),
        ):
            favorite_card, = slate.get_day_slate(["cfb"], selected)["games"]
            schedule_card, = build.build_games_for_date("20261205", selected.isoformat(), "cfb")["games"]
            overlay = game_details.get_game_details("cfb", "401937274", selected)
        get.assert_called_once_with(espn.ESPN_SCOREBOARD_URLS["cfb"],
                                    params={"dates": "20261205", "limit": 500, "groups": 99}, timeout=8)
        self.assertEqual(favorite_card["home_team_id"], "272")
        self.assertEqual(favorite_card["start"], kickoff)
        self.assertEqual(favorite_card["match_round"], "Division III Championship - Third Round")
        self.assertEqual(schedule_card["event_id"], favorite_card["id"])
        self.assertEqual(overlay["game"]["event_id"], favorite_card["id"])
        self.assertIsNone(overlay["plays"])
        self.assertIsNone(overlay["box_score"])

    def test_bowl_slate_is_cached_by_eastern_kickoff_day(self):
        events = [game("early", "pre", "2026-12-15T22:30Z"),
                  game("late", "pre", "2026-12-16T02:00Z"),
                  game("next", "pre", "2026-12-16T05:00Z")]
        with (patch.object(espn, "snapshots", SnapshotCache()),
              patch.object(espn, "request_scoreboard", return_value={"events": events})):
            for fbs in (True, False):
                for day, expected in [("20261214", []), ("20261215", ["early", "late"]),
                                      ("20261216", ["next"]), ("20261217", [])]:
                    snapshot = espn.get_scoreboard_snapshot(day, "cfb", fbs_only=fbs)
                    self.assertEqual([e["id"] for e in snapshot.data["events"]], expected)
            self.assertEqual(len(slate.get_day_slate(["cfb"], date(2026, 12, 15))["games"]), 2)

    def test_college_football_fbs_and_all_divisions_use_separate_snapshots(self):
        fbs_game = game("fbs-game", "pre")
        lower_game = game("lower-game", "pre")

        def response_for_group(_url, *, params, timeout):
            response = Mock(status_code=200)
            response.json.return_value = {"events": [fbs_game] if params["groups"] == 80 else [fbs_game, lower_game]}
            return response

        with (
            patch.object(espn, "snapshots", SnapshotCache()),
            patch.object(espn.requests, "get", side_effect=response_for_group) as get,
        ):
            fbs = build.build_games_for_date("20251115", "2025-11-15", "cfb", fbs_only=True)
            all_divisions = build.build_games_for_date("20251115", "2025-11-15", "cfb")
            favorites = slate.get_day_slate(["cfb"], date(2025, 11, 15))
        self.assertEqual([g["event_id"] for g in fbs["games"]], ["fbs-game"])
        self.assertEqual([g["event_id"] for g in all_divisions["games"]], ["fbs-game", "lower-game"])
        self.assertEqual({g["id"] for g in favorites["games"]}, {"fbs-game", "lower-game"})
        self.assertEqual([request.kwargs["params"]["groups"] for request in get.call_args_list], [80, 99])

    def test_kickoffs_keep_future_mode(self):
        snapshot = Snapshot({"events": [game("scheduled", "pre")]}, 123)
        with patch.object(build, "get_scoreboard_snapshot", return_value=snapshot):
            result = build.build_games_for_date("29991115", "2999-11-15", "cfb")
        self.assertEqual(result["mode"], "future")
        self.assertEqual(result["games"][0]["start_utc"], "2025-11-15T19:00:00Z")

    def test_torvik_failure_leaves_real_scores_available(self):
        snapshot = Snapshot({"events": [game("live", "in")]}, 123)
        with (
            patch.object(build, "get_scoreboard_snapshot", return_value=snapshot) as scoreboard,
            patch.object(build, "fetch_projections", side_effect=ValueError("invalid upstream payload")) as torvik,
            self.assertLogs("services.build"),
        ):
            result = build.build_games_for_date("20251115", "2025-11-15", "cbb")
        scoreboard.assert_called_once()
        torvik.assert_called_once()
        self.assertFalse(result["predictions_available"])
        self.assertEqual(result["warning"], "Projections are temporarily unavailable.")
        self.assertEqual(result["games"][0]["home_score"], 7)
        self.assertFalse(result["games"][0]["kp_found"])

    def test_unmatched_torvik_teams_do_not_trigger_a_second_fetch(self):
        snapshot = Snapshot({"events": [game("matched", "in"), game("unmatched", "post")]}, 123)
        snapshot.data["events"][1]["competitions"][0]["competitors"][0]["team"]["shortDisplayName"] = "Packers"
        prediction = {"Visitor": "Lions", "Home": "Bills", "VisitorPred": 80, "HomePred": 77, "HomeWP": 42}
        with (
            patch.object(build, "get_scoreboard_snapshot", return_value=snapshot) as scoreboard,
            patch.object(build, "fetch_projections", return_value=[prediction]) as torvik,
        ):
            result = build.build_games_for_date("20251115", "2025-11-15", "cbb")
        scoreboard.assert_called_once()
        torvik.assert_called_once()
        self.assertTrue(result["predictions_available"])
        self.assertNotIn("warning", result)
        self.assertEqual([row["kp_found"] for row in result["games"]], [True, False])
        self.assertEqual(result["games"][0]["kp_home_wp"], 58)

    def test_mlb_optional_details_are_shared_by_viewers(self):
        scoreboard = {"events": [game("live", "in")]}
        with (
            patch.object(mlb_espn, "snapshots", SnapshotCache()),
            patch.object(mlb_espn, "_fetch_summary_for_event", return_value=None) as summary,
        ):
            first = mlb_espn.get_mlb_games("20250801", scoreboard=scoreboard)
            second = mlb_espn.get_mlb_games("20250801", scoreboard=scoreboard)
        self.assertEqual(first, second)
        self.assertEqual(first[0]["home"]["score"], 7)
        summary.assert_called_once()


class PgaTests(unittest.TestCase):
    def test_scorecard_keeps_hole_numbers_and_derives_par_from_the_hole_result(self):
        competitor = {"id": "1", "linescores": [
            {"period": 1, "linescores": [
                {"period": 10, "value": 4.0, "scoreType": {"displayValue": "-1"}},
                {"period": 11, "value": 4, "scoreType": {"displayValue": "E"}},
                {"period": 12, "value": 7, "scoreType": {"displayValue": "OTHER"}},
                {"period": 13, "value": 0},
            ]},
            {"period": 2, "linescores": []},
        ]}
        event = {"competitions": [{"competitors": [competitor]}]}
        with patch.object(pga_espn, "get_pga_scoreboard_snapshot", return_value=Snapshot({"events": [event]}, 123)):
            golfer = pga_espn.get_pga_leaderboard()["leaderboard"][0]
        self.assertEqual(golfer["scorecard"], {1: {10: [4, 5], 11: [4, 4], 12: [7, None]}})

    def test_withdrawn_player_sorts_last_without_counting_toward_rank_or_limit(self):
        event = {
            "id": "74",
            "competitions": [{
                "status": {"period": 2, "type": {"state": "in"}},
                "competitors": [
                    {"id": "1", "athlete": {"displayName": "Withdrawn"}, "score": "-10", "linescores": [
                        {"period": 1, "linescores": [{}] * 18},
                        {"period": 2, "statistics": {"categories": [{"stats": [
                            {"displayValue": "Sat Nov 15 11:22:00 PST 2025"},
                        ]}]}},
                    ]},
                    {"id": "2", "athlete": {"displayName": "Leader"}, "score": "-6"},
                    {"id": "3", "athlete": {"displayName": "Challenger"}, "score": "-3"},
                ],
            }],
        }
        with (
            patch.object(pga_espn, "get_pga_scoreboard_snapshot", return_value=Snapshot({"events": [event]}, 123)),
            patch.object(pga_espn, "_pga_player_status", return_value="WD"),
        ):
            full = pga_espn.get_pga_leaderboard(limit=0)["leaderboard"]
            limited = pga_espn.get_pga_leaderboard(limit=2)["leaderboard"]
            event["competitions"][0]["status"]["period"] = 3
            next_round = pga_espn.get_pga_leaderboard(limit=0)["leaderboard"]
        self.assertEqual([(row["player"]["name"], row["position"]) for row in full],
                         [("Leader", 1), ("Challenger", 2), ("Withdrawn", None)])
        self.assertEqual(full[-1]["player_status"], "WD")
        self.assertEqual(limited, full[:2])
        self.assertIsNone(next_round[-1]["tee_time"])
        self.assertEqual(next_round[-1]["player_status"], "WD")

    def test_thru_uses_active_round_and_waiting_leader_keeps_rank(self):
        event = {
            "id": "74", "name": "A golf tournament",
            "competitions": [{
                "status": {"type": {"state": "in", "detail": "Round 2 - In Progress"}},
                "competitors": [
                    {"athlete": {"displayName": "Leader"}, "score": "-7", "linescores": [
                        {"period": 1, "linescores": [{}] * 18}, {"period": 2, "linescores": []},
                        {"period": 3, "statistics": {"categories": [{"stats": [
                            {"displayValue": "Sun Nov 16 12:30:00 PST 2025"},
                        ]}]}},
                    ]},
                    {"athlete": {"displayName": "Challenger"}, "score": "-5", "linescores": [
                        {"period": 1, "linescores": [{}] * 18}, {"period": 2, "linescores": [{}] * 6},
                    ]},
                ],
            }],
        }
        with patch.object(pga_espn, "get_pga_scoreboard_snapshot", return_value=Snapshot({"events": [event]}, 123)):
            result = pga_espn.get_pga_leaderboard(limit=0)

        self.assertEqual(result["event"]["active_round"], 2)
        leader, challenger = result["leaderboard"]
        self.assertEqual(leader["position"], 1)
        self.assertEqual(leader["holes_completed"], 0)
        self.assertIsNone(leader["tee_time"])
        self.assertEqual(leader["round_tee_times"], {3: "Sun Nov 16 12:30:00 PST 2025"})
        self.assertEqual(challenger["holes_completed"], 6)
        self.assertEqual(challenger["round_holes"], {1: 18, 2: 6})


class GameDetailsTests(unittest.TestCase):
    day = date(2025, 11, 15)

    def test_live_college_basketball_counts_current_half_fouls_and_team_timeouts(self):
        plays = [
            {"id": "start", "period": {"number": 1}, "clock": {"displayValue": "20:00"}},
            {"id": "tv", "period": {"number": 2}, "type": {"text": "OfficialTVTimeOut"}, "team": {"id": "1"}},
            {"id": "team", "period": {"number": 1}, "type": {"text": "ShortTimeOut"}, "team": {"id": "2"}},
            {"id": "oldFoul", "period": {"number": 1}, "type": {"text": "PersonalFoul"}, "team": {"id": "1"}},
            *({"id": str(i), "period": {"number": 2}, "type": {"text": "PersonalFoul"}, "team": {"id": "1"}}
              for i in range(7)),
        ]
        sides = {"1": "away", "2": "home"}
        result = basketball_situation({"plays": plays}, "cbb", 2, sides)
        self.assertEqual(result, {"period": 2, "away": {"fouls": 7, "timeouts": 3},
                                  "home": {"fouls": 0, "timeouts": 3, "bonus": "Bonus"}})
        self.assertEqual(basketball_situation({"plays": plays[1:]}, "cbb", 2, sides), {})

    def test_tournament_rallies_drive_card_and_details_even_with_reversed_sides(self):
        from services import volleyball
        event = game("123", "in", "2026-12-17T23:30Z")
        comp = event["competitions"][0]
        comp["notes"] = [{"type": "event", "headline": "NCAA Women's Volleyball Championship - Semifinal"}]
        for team, name in zip(comp["competitors"], ["Penn State", "Louisville"]):
            team["team"]["shortDisplayName"] = name
        schedule = {"games": [{"game": {
            "gameID": "42", "startTimeEpoch": "1797550200",
            "away": {"names": {"short": "Louisville"}}, "home": {"names": {"short": "Penn St."}},
        }}]}
        payload = {"contestId": 42, "periods": [
            {"periodNumber": index, "playbyplayStats": [{"plays": [
                {"playText": "Kill", "visitorScore": away, "homeScore": home}
                for away, home in scores
            ]}]}
            for index, scores in enumerate([[(25, 23), (24, 25), (26, 28)], [(2, 4)]], 1)
        ]}
        payload["periods"][1]["playbyplayStats"][0]["plays"][0]["playText"] = "Kill by Sam Lee."
        box = {"contestId": 42, "teams": [{"teamId": 1, "isHome": True}, {"teamId": 2, "isHome": False}],
               "teamBoxscore": [
                   {"teamId": 1, "teamStats": {"kills": "15", "sets": [{"game": "2", "kills": "3"}]},
                    "playerStats": [{"firstName": "Sam", "lastName": "Lee", "kills": "6"}]},
                   {"teamId": 2, "teamStats": {"kills": "12"}},
               ]}
        with (
            patch.object(espn, "request_scoreboard", return_value={"events": [event]}),
            patch.object(volleyball, "cache", SnapshotCache()),
            patch.object(volleyball, "_fetch", side_effect=[schedule, payload, box]),
            patch.object(espn, "snapshots", SnapshotCache()),
        ):
            card, = slate.get_live_slate(["wvb"], date(2026, 12, 17))["live"]
            details = game_details.get_game_details("wvb", "123", date(2026, 12, 17))
        self.assertEqual((card["away_score"], card["home_score"]), (1, 0))
        self.assertEqual(card["period_scores"], details["game"]["period_scores"])
        self.assertEqual(card["period_scores"][-1], {"period": 2, "away": 4, "home": 2})
        self.assertEqual(details["plays"][0]["score_after"], {"away": 4, "home": 2})
        stats = details["box_score"]
        self.assertEqual(stats["team"][0]["away"], "15")
        self.assertEqual(stats["sets"][2]["team"][0]["away"], "3")
        self.assertEqual(stats["sets"][2]["players"]["away"][0]["rows"][0]["values"], [1, 0, 0])

    def test_volleyball_lookahead_skips_rally_logs_for_completed_matches(self):
        final = game("123", "post", "2026-12-11T18:00Z")
        final["competitions"][0]["notes"] = [{"headline": "NCAA Women's Volleyball Championship"}]
        upcoming = game("456", "pre", "2026-12-18T02:00Z")
        with (
            patch.object(espn, "request_scoreboard", return_value={"events": [final, upcoming]}),
            patch.object(espn, "update_match") as enrich,
        ):
            month = espn.fetch_scoreboard("202612", "wvb")
            self.assertIn(upcoming, month["events"])
            enrich.assert_not_called()
            espn.fetch_scoreboard("20261211", "wvb")
            enrich.assert_called_once_with(final, "20261211")

    def test_volleyball_shows_individual_subs_in_rally_order(self):
        from services.volleyball import rally_log
        entries = [
            {"playText": "Indiana starters: A, B, C."},
            {"playText": "Kill by A.", "homeScore": 1, "visitorScore": 0},
            {"playText": "Indiana subs: Audrey Jackson.", "clock": "00:21"},
            {"playText": "Indiana subs: A; B; A.", "clock": "00:22"},
            {"playText": "Service error.", "homeScore": 1, "visitorScore": 1},
            {"playText": "Indiana subs: A.", "clock": "00:00:00"},
        ]
        period = {"periodNumber": 1, "playbyplayStats": [{"plays": entries}]}
        _, _, plays = rally_log({"periods": [period]}, False)
        self.assertEqual([play["text"] for play in plays],
                         ["Service error.", "Indiana subs: Audrey Jackson.", "Kill by A."])
        self.assertFalse(plays[1]["scoring"])

    def test_volleyball_board_and_overlay_share_live_set_scores(self):
        event = game("123", "in")
        competition = event["competitions"][0]
        competition["status"].update(period=2, clock=0, displayClock="0:00")
        competition["status"]["type"]["shortDetail"] = "2nd Set - 0:00"
        competition["notes"] = [{"type": "event", "headline": "Championship First Round"}]
        competition["venue"] = {"fullName": "Home Arena"}
        away, home = competition["competitors"]
        away.update(score="1", linescores=[{"period": 1, "value": 25}, {"period": 2, "value": 0}])
        home.update(score="0", linescores=[{"period": 1, "value": 23}, {"period": 2, "value": 2}])
        snapshot = Snapshot({"events": [event]}, 123)
        with (
            patch.object(slate, "_scoreboard", return_value=snapshot),
            patch.object(game_details, "get_scoreboard_snapshot", return_value=snapshot),
            patch.object(game_details, "_fetch_espn_summary") as summary,
        ):
            card, = slate.get_live_slate(["wvb"], self.day)["live"]
            details = game_details.get_game_details("wvb", "123", self.day)
        self.assertEqual(card["period_scores"], [{"period": 1, "away": 25, "home": 23}, {"period": 2, "away": 0, "home": 2}])
        self.assertEqual(card["detail"], "Set 2")
        self.assertEqual(details["game"]["status_detail"], "Set 2")
        self.assertIsNone(details["game"]["clock"])
        self.assertIsNone(details["game"]["display_clock"])
        self.assertEqual(details["game"]["period_scores"], card["period_scores"])
        self.assertEqual(details["game"]["match_round"], "Championship First Round")
        self.assertEqual(details["game"]["venue"], "Home Arena")
        self.assertEqual((card["away_score"], card["home_score"]), (1, 0))
        self.assertIsNone(details["box_score"])
        summary.assert_not_called()

    def test_nba_shares_the_scoreboard_and_uses_basketball_game_details(self):
        event = game("123", "in")
        competition = event["competitions"][0]
        competition["status"]["type"]["shortDetail"] = "2:15 - OT"
        for entrant, score, team_name in zip(
            competition["competitors"], (98, 100), ("Indiana Pacers", "New York Knicks")
        ):
            entrant["team"]["displayName"] = team_name
            entrant["score"] = str(score)
            entrant["linescores"] = [{"period": i, "value": 20} for i in range(1, 6)]
        scoreboard_response = Mock(status_code=200)
        scoreboard_response.json.return_value = {"events": [event]}
        summary_response = Mock()
        summary_response.json.return_value = {
            "plays": [{"text": "Makes a layup", "period": {"number": 5}, "scoringPlay": True}],
            "winprobability": [{"homeWinPercentage": 0.4}, {"homeWinPercentage": 0.57}],
            "boxscore": {
                "teams": [{"team": {"id": "1"}, "statistics": [
                    {"name": "assists", "label": "Assists", "displayValue": "19"},
                ]}],
                "players": [{"team": {"id": "2"}, "statistics": [{
                    "labels": ["PTS"], "athletes": [{"athlete": {"displayName": "Home Player"}, "stats": ["25"]}],
                }]}],
            },
        }
        with (
            patch.object(espn, "snapshots", SnapshotCache()),
            patch.object(game_details, "snapshots", SnapshotCache()),
            patch.object(espn.requests, "get", side_effect=[scoreboard_response, summary_response]) as request,
            patch.object(build, "fetch_projections") as projections,
        ):
            board = build.build_games_for_date("20251115", self.day.isoformat(), "nba")
            card, = slate.get_live_slate(["nba"], self.day)["live"]
            details = game_details.get_game_details("nba", "123", self.day)
        projections.assert_not_called()
        base = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
        self.assertEqual(request.call_args_list, [
            call(base + "/scoreboard", params={"dates": "20251115", "limit": 500}, timeout=8),
            call(base + "/summary", params={"event": "123"}, timeout=2),
        ])
        self.assertEqual((card["sport"], card["detail"], card["home_score"]), ("nba", "2:15 - OT", 100))
        self.assertEqual(board["games"][0]["away_score"], 98)
        overlay = details["game"]
        self.assertNotIn("football_live", overlay)
        self.assertEqual(overlay["home_full_name"], "New York Knicks")
        self.assertEqual(overlay["url"], "https://www.espn.com/nba/game?gameId=123")
        self.assertEqual([score["period"] for score in overlay["period_scores"]], [1, 2, 3, 4, 5])
        self.assertEqual(details["plays"][0]["period"], 5)
        self.assertEqual(details["win_probability"], {"away": 43, "home": 57, "tie": 0})
        self.assertIsNone(details["matchup_predictor"])
        self.assertEqual(details["box_score"]["team"][0], {"label": "Assists", "away": "19"})
        self.assertEqual(details["box_score"]["players"]["home"][0]["rows"][0]["values"], ["25"])

    def test_basketball_final_retains_half_and_overtime_scores(self):
        event = game("123", "post")
        competitors = event["competitions"][0]["competitors"]
        competitors[0]["linescores"] = [{"period": 3, "value": 12}, {"period": 1, "value": 29}]
        competitors[1]["linescores"] = [{"period": 1, "value": 35}, {"period": 2, "value": 28}, {"period": 3, "value": 10}]
        plays = [{"text": "Makes a three-point jumper.", "period": 3, "clock": "0:02", "scoring": True}]
        with (
            patch.object(game_details, "get_scoreboard_snapshot", return_value=Snapshot({"events": [event]}, 123)),
            patch.object(game_details, "snapshots", SnapshotCache()),
            patch.object(game_details, "_fetch_game_summary", return_value={
                "plays": plays, "box_score": {}, "win_probability": {"home": 100, "away": 0, "tie": 0},
            }),
        ):
            result = game_details.get_game_details("cbb", "123", self.day)
        self.assertEqual(result["game"]["status_state"], "post")
        self.assertEqual(result["game"]["period_scores"], [
            {"period": 1, "away": 29, "home": 35},
            {"period": 2, "home": 28},
            {"period": 3, "away": 12, "home": 10},
        ])
        self.assertEqual(result["plays"], plays)
        self.assertIsNone(result["win_probability"])
        self.assertIn("mens-college-basketball", result["game"]["url"])

    def test_football_keeps_situation_when_optional_plays_fail(self):
        event = game("123", "in", situation={"downDistanceText": "2nd & 7 at DET 16", "possession": "1"})
        with (
            patch.object(game_details, "get_scoreboard_snapshot", return_value=Snapshot({"events": [event]}, 123, stale=True)),
            patch.object(game_details, "snapshots", SnapshotCache()),
            patch.object(game_details, "_fetch_game_summary", side_effect=ValueError("summary unavailable")),
        ):
            result = game_details.get_game_details("cfb", "123", self.day)
        self.assertEqual(result["game"]["football_live"]["ball_position"], "DET 16")
        self.assertIsNone(result["plays"])
        self.assertIsNone(result["box_score"])
        self.assertTrue(result["snapshot"]["stale"])

    def test_play_log_is_newest_first_for_both_feeds(self):
        first = {"id": "1", "text": "Gain of seven", "period": {"number": 2}, "clock": {"displayValue": "5:02"}}
        second = {"id": "2", "text": "Touchdown", "period": {"number": 2}, "scoringPlay": True}
        end = {"text": "End of Game"}
        for sport, payload in (
            ("nfl", {"drives": {"previous": [{"plays": [first]}], "current": {"plays": [first, second, end]}}}),
            ("cbb", {"plays": [first, first, second, end]}),
        ):
            with self.subTest(sport=sport):
                plays, _ = play_log(payload, sport)
                self.assertEqual([play["text"] for play in plays], ["Touchdown", "Gain of seven"])
                self.assertTrue(plays[0]["scoring"])

    def test_football_log_keeps_full_drive_and_pre_snap_context(self):
        plays = [
            {"id": str(number), "text": f"({number}:05) Rush", "period": {"number": 4},
             "clock": {"displayValue": f"{number}:01"},
             "start": {"down": 2, "distance": 6}, "end": {"shortDownDistanceText": "3rd & 1"}}
            for number in reversed(range(1, 9))
        ]
        payload = {"drives": {"previous": [{
            "id": "abc", "team": {"shortDisplayName": "Wake Forest"}, "plays": plays,
            "offensivePlays": 8, "timeElapsed": {"displayValue": "7:04"}, "displayResult": "Touchdown",
        }]}, "scoringPlays": [{"id": "1", "awayScore": 0, "homeScore": 7}]}
        log, drives = play_log(payload, "cfb")
        self.assertEqual(len(log), 8)
        self.assertEqual(log[0], {
            "text": "Rush", "period": 4, "clock": "1:01", "snap_clock": "1:05",
            "down_distance": "2nd & 6", "scoring": True, "play_type": None, "drive_id": "abc",
            "score_after": {"away": 0, "home": 7},
        })
        self.assertEqual(drives["abc"], {
            "team": "Wake Forest", "plays": 8, "possession": "7:04", "result": "Touchdown",
        })

    def test_baseball_log_keeps_inning_half_and_scoring_plays(self):
        log, _ = play_log({"plays": [
            {"text": "Top of the 1st inning", "type": {"type": "start-inning"}},
            {"text": "Home run", "period": {"number": 1, "type": "Top"}, "scoringPlay": True,
             "awayScore": 2, "homeScore": 0},
        ]}, "mlb")
        self.assertEqual(log, [{"text": "Home run", "period": 1, "inning_half": "Top", "clock": "", "scoring": True,
                                "score_after": {"away": 2, "home": 0}}])

    def test_scheduled_games_skip_the_play_feed(self):
        event = game("123", "pre")
        with (
            patch.object(game_details, "get_scoreboard_snapshot", return_value=Snapshot({"events": [event]}, 123)),
            patch.object(game_details, "snapshots", SnapshotCache()),
            patch.object(game_details, "_fetch_espn_summary", return_value={
                "predictor": {"homeTeam": {"gameProjection": "53.7"}, "awayTeam": {"gameProjection": "45.9"}},
            }),
            patch.object(game_details, "_fetch_game_summary") as summary,
        ):
            result = game_details.get_game_details("nfl", "123", self.day)
        self.assertEqual(result["game"]["status_state"], "pre")
        self.assertIsNone(result["plays"])
        self.assertIsNone(result["box_score"])
        self.assertEqual(result["matchup_predictor"], {"away": 45.9, "home": 53.7})
        self.assertIsNone(result["win_probability"])
        summary.assert_not_called()

    def test_win_probability_uses_latest_valid_point_and_preserves_ties(self):
        data = {"winprobability": [
            {"homeWinPercentage": 0.52},
            {"homeWinPercentage": 0.6, "tiePercentage": 0.017},
            {"homeWinPercentage": 1, "tiePercentage": 0.03},
            {"homeWinPercentage": "NaN"},
        ]}
        self.assertEqual(espn_analytics.latest_win_probability(data), {"home": 60, "away": 38.3, "tie": 1.7})
        self.assertEqual(espn_analytics.latest_win_probability({"winprobability": [{"homeWinPercentage": 0}]}), {
            "home": 0, "away": 100, "tie": 0,
        })
        self.assertIsNone(espn_analytics.matchup_predictor({"predictor": {"homeTeam": {"gameProjection": "20.5"}}}))

    def test_mlb_live_probability_reuses_the_existing_summary_cache(self):
        event = game("123", "in")
        competition = event["competitions"][0]
        response = Mock()
        response.json.return_value = {
            "header": {"competitions": [competition]},
            "winprobability": [{"homeWinPercentage": 0.57}, {"homeWinPercentage": 0.7}],
            "plays": [{"text": "Home run", "scoringPlay": True, "period": {"number": 2, "type": "Bottom"}}],
        }
        with (
            patch.object(mlb_espn, "snapshots", SnapshotCache()),
            patch.object(mlb_espn.requests, "get", return_value=response) as request,
            patch.object(game_details, "get_mlb_scoreboard_snapshot", return_value=Snapshot({"events": [event]}, 123)),
        ):
            mlb_espn.get_mlb_game_summary("123", ttl=4)
            result = game_details.get_game_details("mlb", "123", self.day)
        request.assert_called_once()
        self.assertEqual(result["win_probability"], {"home": 70, "away": 30, "tie": 0})
        self.assertEqual(result["plays"][0]["inning_half"], "Bottom")
        self.assertIsNone(result["matchup_predictor"])

    def test_box_score_matches_team_ids_and_keeps_zero_values(self):
        payload = {
            "boxscore": {
                "teams": [
                    {"team": {"id": "2"}, "statistics": [
                        {"name": "fieldGoalPct", "label": "Field Goal %", "displayValue": "45.5"},
                        {"name": "turnovers", "label": "Turnovers", "value": 0},
                    ]},
                    {"team": {"id": "1"}, "statistics": [
                        {"name": "fieldGoalPct", "label": "Field Goal %", "displayValue": "40%"},
                        {"name": "turnovers", "label": "Turnovers", "displayValue": "3"},
                    ]},
                ],
                "players": [
                    {"team": {"id": "2"}, "statistics": [{
                        "labels": ["MIN", "PTS", "AST"], "descriptions": ["Minutes", "Points", "Assists"],
                        "athletes": [
                            {"athlete": {"displayName": "Home Player"}, "stats": ["21", "12", 0]},
                            {"athlete": {"displayName": "Inactive Player"}, "stats": ["0", "0", "0"], "didNotPlay": True},
                        ],
                    }]},
                ],
            },
        }
        response = Mock()
        response.json.return_value = payload
        with patch.object(game_details.requests, "get", return_value=response):
            result = game_details._fetch_game_summary("cbb", "123", {"1": "away", "2": "home"})

        box = result["box_score"]
        self.assertEqual(box["team"], [
            {"label": "Field Goal %", "away": "40%", "home": "45.5%"},
            {"label": "Turnovers", "away": "3", "home": "0"},
        ])
        self.assertEqual(box["players"]["away"], [])
        self.assertEqual(box["players"]["home"][0]["rows"], [{"name": "Home Player", "values": ["21", "12", "0"]}])
        self.assertEqual(box["players"]["home"][0]["columns"][2], {"label": "AST", "description": "Assists"})

    def test_football_box_score_keeps_distinct_player_categories(self):
        groups = [
            {"name": "passing", "labels": ["C/ATT"], "athletes": [{"athlete": {"displayName": "Passer"}, "stats": ["11/14"]}]},
            {"name": "rushing", "labels": ["CAR"], "athletes": [{"athlete": {"displayName": "Runner"}, "stats": [7]}]},
        ]
        box = {"players": [{"team": {"id": "21"}, "statistics": groups}]}
        players = game_details._player_stats(box, {"21": "away"})["away"]
        self.assertEqual([group["name"] for group in players], ["Passing", "Rushing"])
        self.assertEqual(players[1]["rows"][0], {"name": "Runner", "values": ["7"]})


class PregameOddsTests(unittest.TestCase):
    day = date(2025, 11, 15)
    book = {
        "details": "DET -171",
        "provider": {"displayName": "Example book"},
        "moneyline": {"home": {"close": {"odds": "-171"}}, "away": {"close": {"odds": "+145"}}},
        "pointSpread": {
            "home": {"close": {"line": "-1.5", "odds": "+120"}, "open": {"line": "-2.5"}},
            "away": {"close": {"line": "+1.5", "odds": "-145"}},
        },
        "total": {"over": {"close": {"line": "o8", "odds": "-110"}}, "under": {"close": {"line": "u8", "odds": "EVEN"}}},
    }

    def test_line_and_game_details_use_the_same_book_before_start(self):
        event = game("123", "pre")
        event["competitions"][0]["odds"] = [self.book]
        snapshot = Snapshot({"events": [event]}, 123)
        with (
            patch.object(build, "get_scoreboard_snapshot", return_value=snapshot),
            patch.object(slate, "_scoreboard", return_value=snapshot),
            patch.object(game_details, "get_scoreboard_snapshot", return_value=snapshot),
            patch.object(game_details, "snapshots", SnapshotCache()),
            patch.object(game_details, "_fetch_pregame_details", return_value={
                "matchup_predictor": {"away": 46, "home": 54},
            }) as pregame,
        ):
            card, = build.build_games_for_date("20251115", self.day.isoformat(), "nba")["games"]
            slate_card, = slate.get_live_slate(
                ["nba"], self.day, now=datetime(2025, 11, 15, 17, tzinfo=timezone.utc)
            )["upcoming"]
            details = game_details.get_game_details("nba", "123", self.day)
        pregame.assert_called_once()
        odds = card["pregame_odds"]
        self.assertEqual(slate_card["pregame_odds"], odds)
        self.assertEqual(details["game"]["pregame_odds"], odds)
        self.assertEqual(details["matchup_predictor"], {"away": 46, "home": 54})
        self.assertEqual(odds["spread_label"], "DET -1.5")
        self.assertEqual(odds["away"], {"moneyline": 145, "spread": 1.5, "spread_price": -145})
        self.assertEqual(odds["home"]["moneyline"], -171)
        self.assertEqual((odds["total"], odds["over_price"], odds["under_price"]), (8, -110, 100))

    def test_mlb_reuses_summary_odds_when_the_scoreboard_has_no_line(self):
        event = game("123", "pre")
        competition = event["competitions"][0]
        snapshot = Snapshot({"events": [event]}, 123)
        response = Mock()
        response.json.return_value = {
            "header": {"competitions": [competition]},
            "pickcenter": [self.book],
            "predictor": {"awayTeam": {"gameProjection": "38.2"}, "homeTeam": {"gameProjection": "61.8"}},
        }
        with (
            patch.object(mlb_espn, "snapshots", SnapshotCache()),
            patch.object(mlb_espn.requests, "get", return_value=response) as request,
            patch.object(game_details, "get_mlb_scoreboard_snapshot", return_value=snapshot),
            patch.object(slate, "_scoreboard", return_value=snapshot),
        ):
            card, = mlb_espn.get_mlb_games("20251115", scoreboard=snapshot.data)
            details = game_details.get_game_details("mlb", "123", self.day)
            slate_card, = slate.get_live_slate(
                ["mlb"], self.day, now=datetime(2025, 11, 15, 17, tzinfo=timezone.utc)
            )["upcoming"]
        request.assert_called_once()
        self.assertEqual(details["game"]["pregame_odds"], card["pregame_odds"])
        self.assertEqual(slate_card["pregame_odds"], card["pregame_odds"])
        self.assertEqual(details["game"]["pregame_odds"]["spread_label"], "DET -1.5")
        self.assertIn("/mlb/game/", details["game"]["url"])
        self.assertEqual(details["matchup_predictor"], {"away": 38.2, "home": 61.8})

    def test_live_final_and_postponed_games_discard_odds(self):
        for state, name in (("in", "STATUS_IN_PROGRESS"), ("post", "STATUS_FINAL"), ("pre", "STATUS_POSTPONED")):
            with self.subTest(state=state, name=name):
                event = game("123", state)
                competition = event["competitions"][0]
                competition["status"]["type"]["name"] = name
                competition["odds"] = [self.book]
                raw = {"events": [event]}
                parsed, = espn.parse_games(raw)
                mlb_card, = mlb_espn.get_mlb_games("20251115", scoreboard=raw, use_summary_fallback=False)
                self.assertNotIn("pregame_odds", parsed)
                self.assertNotIn("pregame_odds", mlb_card)


class LiveSlateTests(unittest.TestCase):
    selected_date = date(2025, 11, 15)
    now = datetime(2025, 11, 15, 17, tzinfo=timezone.utc)

    def test_pga_live_cards_show_three_scored_golfers_with_ties(self):
        tournament = {
            "id": "74",
            "name": "A golf tournament",
            "competitions": [{
                "status": {"type": {"state": "in", "detail": "Round 1 - In Progress"}},
                "competitors": [
                    {"athlete": {"displayName": name}, "score": score, "linescores": [
                        {"period": 1, "linescores": [{"period": 1, "value": 4}] if started else []},
                    ]}
                    for name, score, started in (
                        ("Drew", "+1", True), ("Charlie", "+1", True), ("Blair", "E", True),
                        ("Alex", "-2", True), ("Waiting", "E", False), ("Unscored", None, True),
                    )
                ],
            }],
        }
        with patch.object(slate, "_scoreboard", return_value=Snapshot({"events": [tournament]}, 123)):
            data = slate.get_live_slate(["pga"], self.selected_date, now=self.now)
        card, = data["live"]
        self.assertEqual(card["pga_leaders"], [
            {"position": 1, "tied": False, "name": "Alex", "score": "-2", "holes_completed": 1},
            {"position": 2, "tied": False, "name": "Blair", "score": "E", "holes_completed": 1},
            {"position": 3, "tied": True, "name": "Charlie", "score": "+1", "holes_completed": 1},
        ])

    def test_major_conferences_filter_applies_only_to_college_matchups(self):
        def matchup(event_id, conferences, state="in"):
            event = game(event_id, state)
            for team, conference in zip(event["competitions"][0]["competitors"], conferences):
                team["team"]["conferenceId"] = conference
            return event

        events = {
            "cbb": [matchup("1", ("4", "23")), matchup("2", ("3", "4")), matchup("8", ("3", "22"))],
            "cfb": [matchup("3", ("1", "8")), matchup("4", ("4", "18"))],
            "nhl": [matchup("5", ("", ""))],
        }
        for event_id, opponent_conference in (("6", "1"), ("7", "18")):
            event = matchup(event_id, ("18", opponent_conference))
            event["competitions"][0]["competitors"][0]["team"]["id"] = "87"
            events["cfb"].append(event)
        with (
            patch.object(slate, "_scoreboard", side_effect=lambda sport, _: Snapshot({"events": events[sport]}, 123)),
            patch.object(slate, "_rank_probabilities", return_value={}),
        ):
            filtered = slate.get_live_slate(list(events), self.selected_date, now=self.now, major_only=True)
            unfiltered = slate.get_live_slate(list(events), self.selected_date, now=self.now)
        self.assertEqual({card["id"] for card in filtered["live"]}, {"1", "2", "3", "4", "5", "6", "7"})
        self.assertEqual(len(unfiltered["live"]), 8)

    def test_volleyball_major_filter_checks_either_school_and_keeps_ncaa_tournament(self):
        def matchup(event_id, state, teams, notes=()):
            event = game(event_id, state)
            event["season"] = {"type": 2, "year": 2025}
            competition = event["competitions"][0]
            for competitor, team_id in zip(competition["competitors"], teams):
                competitor["team"]["id"] = team_id
            competition["notes"] = [{"type": "event", "headline": note} for note in notes]
            return event

        for state, section in (("in", "live"), ("pre", "upcoming")):
            with self.subTest(section=section):
                snapshot = Snapshot({"events": [
                    matchup("major-away", state, ("11", "12")),
                    matchup("major-home", state, ("13", "11")),
                    matchup("small", state, ("12", "13")),
                    matchup("conference-tournament", state, ("12", "13"), (
                        "MEAC Women's Volleyball Championship - Quarterfinal",
                    )),
                    matchup("ncaa", state, ("12", "13"), (
                        "Neutral Site", "NCAA Women's Volleyball Championship - First Round",
                    )),
                    matchup("ncaa-unassigned", state, ("", ""), ("NCAA Women's Volleyball Championship",)),
                ]}, 123)
                with (
                    patch.object(slate, "_scoreboard", return_value=snapshot),
                    patch.object(slate, "get_volleyball_conference_teams", side_effect=lambda season, group:
                                 {"11"} if (season, group) == (2025, "52") else set()) as rosters,
                ):
                    unfiltered = slate.get_live_slate(["wvb"], self.selected_date, now=self.now)
                    rosters.assert_not_called()
                    filtered = slate.get_live_slate(["wvb"], self.selected_date, now=self.now, major_only=True)
                self.assertEqual(len(unfiltered[section]), 6)
                self.assertEqual({card["id"] for card in filtered[section]}, {
                    "major-away", "major-home", "ncaa", "ncaa-unassigned",
                })
                rosters.assert_has_calls([call(2025, group) for group in ("49", "51", "52", "54", "71")], any_order=True)
                self.assertEqual(rosters.call_count, 5)

    def test_live_sort_prioritizes_late_games_then_probability_and_score_margin(self):
        def live_event(event_id, period, scores):
            event = game(event_id, "in")
            competition = event["competitions"][0]
            competition["status"]["period"] = period
            for team, score in zip(competition["competitors"], scores):
                team["score"] = str(score)
            return event

        events = {
            "nba": [live_event("101", 2, (50, 50)), live_event("102", 3, (70, 61)),
                    live_event("103", 4, (90, 88))],
            "nhl": [live_event("201", 3, (4, 1)), live_event("202", 3, (2, 2))],
        }
        probabilities = {
            "102": {"home": 75, "away": 25},
            "103": {"home": 49, "away": 51},
        }
        with (
            patch.object(slate, "_scoreboard", side_effect=lambda sport, _: Snapshot({"events": events[sport]}, 123)),
            patch.object(slate, "_rank_probabilities", return_value={
                ("nba", event_id): probability for event_id, probability in probabilities.items()
            }),
        ):
            data = slate.get_live_slate(["nhl", "nba"], self.selected_date, now=self.now)
        self.assertEqual([card["id"] for card in data["live"]], ["103", "102", "202", "201", "101"])

    def test_live_view_only_requests_selected_sports(self):
        result = Snapshot({"events": [game("live", "in")]}, 123)
        with patch.object(slate, "_scoreboard", return_value=result) as provider:
            data = slate.get_live_slate(["nfl"], self.selected_date, now=self.now)
        provider.assert_called_once_with("nfl", "20251115")
        self.assertEqual(data["live"][0]["sport"], "nfl")
        self.assertEqual(data["upcoming"], [])

    def test_live_rank_uses_completed_probabilities_without_waiting_for_pending_work(self):
        card = {"sport": "nba", "id": "123"}
        key = ("nba", "123")
        probability = {"home": 51, "away": 49}
        with (
            patch.object(slate, "probability_cache", {}),
            patch.object(slate, "probability_pending", set()),
            patch.object(slate.probability_pool, "submit") as submit,
            patch.object(slate, "_live_probability", return_value=probability),
        ):
            self.assertEqual(slate._rank_probabilities([card]), {})
            self.assertEqual(slate._rank_probabilities([card]), {})
            submit.assert_called_once_with(slate._refresh_probability, key, card)
            slate._refresh_probability(key, card)
            self.assertEqual(slate._rank_probabilities([card]), {key: probability})

    def test_live_rank_keeps_last_probability_when_a_refresh_fails(self):
        card = {"sport": "nba", "id": "123"}
        key = ("nba", "123")
        probability = {"home": 51, "away": 49}
        with (
            patch.object(slate, "probability_cache", {}),
            patch.object(slate, "probability_pending", set()),
            patch.object(slate.probability_pool, "submit"),
            patch.object(slate, "monotonic", side_effect=[0, 0, 10, 10, 20, 400, 400]),
            patch.object(slate, "_live_probability", side_effect=[probability, None]),
        ):
            slate._rank_probabilities([card])
            slate._refresh_probability(key, card)
            slate._rank_probabilities([card])
            slate._refresh_probability(key, card)
            self.assertEqual(slate._rank_probabilities([card]), {key: probability})
            # Too old to rank on once the probability has not refreshed for five minutes.
            self.assertEqual(slate._rank_probabilities([card]), {})

    def test_live_sort_groups_games_so_small_probability_swings_do_not_reorder(self):
        def card(event_id, start):
            return {"id": event_id, "sport": "nba", "period": 3, "clock": 300,
                    "home_score": 60, "away_score": 58, "start": start}

        cards = [card("early", "2025-11-15T19:00:00Z"), card("late", "2025-11-15T19:30:00Z"),
                 card("blowout", "2025-11-15T18:00:00Z")]
        for late_gap in (4, 16):
            probabilities = {
                ("nba", "early"): {"home": 59, "away": 41},
                ("nba", "late"): {"home": 50 + late_gap / 2, "away": 50 - late_gap / 2},
                ("nba", "blowout"): {"home": 90, "away": 10},
            }
            with patch.object(slate, "_rank_probabilities", return_value=probabilities):
                ranked = slate._sort_live([dict(entry) for entry in cards])
            self.assertEqual([entry["id"] for entry in ranked], ["early", "late", "blowout"])

    def test_live_sort_marks_overtime_and_close_finishes_urgent(self):
        cards = [
            {"id": "overtime", "sport": "nba", "period": 5, "clock": 180, "home_score": 0, "away_score": 0},
            {"id": "close", "sport": "nhl", "period": 3, "clock": 60, "home_score": 1, "away_score": 0},
            {"id": "normal", "sport": "nba", "period": 2, "clock": 60, "home_score": 0, "away_score": 0},
        ]
        with patch.object(slate, "_rank_probabilities", return_value={}):
            ranked = slate._sort_live(cards)
        self.assertEqual({entry["id"]: entry["urgent"] for entry in ranked},
                         {"overtime": True, "close": True, "normal": False})

    def test_live_sort_prioritizes_overtime_and_close_games_in_final_two_minutes(self):
        def card(event_id, sport, period, clock, margin):
            return {
                "id": event_id, "sport": sport, "period": period, "clock": clock,
                "home_score": margin, "away_score": 0,
            }

        cards = [
            card("blowout", "nba", 4, 30, 20),
            card("early-clock", "nba", 3, 10, 0),
            card("two-minutes", "nba", 4, 120, 0),
            card("close", "nhl", 3, 119, 1),
            card("overtime", "nba", 5, 180, 0),
        ]
        with patch.object(slate, "_rank_probabilities", return_value={}):
            ranked = slate._sort_live(cards)
        self.assertEqual([entry["id"] for entry in ranked], [
            "overtime", "close", "early-clock", "two-minutes", "blowout",
        ])

    def test_cards_provide_full_names_and_logos_when_available(self):
        event = game("live", "in")
        teams = [competitor["team"] for competitor in event["competitions"][0]["competitors"]]
        teams[0].update(displayName="Buffalo Bills", logo="https://a.espncdn.com/i/teamlogos/nfl/500/buf.png")
        teams[1]["logos"] = [{"href": "https://a.espncdn.com/i/teamlogos/nfl/500/det.png"}]
        result = Snapshot({"events": [event]}, 123)
        with patch.object(slate, "_scoreboard", return_value=result):
            card, = slate.get_live_slate(["nfl"], self.selected_date, now=self.now)["live"]
            favorite_card, = slate.get_favorites_slate([("nfl", "2")], now=self.now)["live"]
        self.assertEqual(card["title"], "Bills @ Lions")
        self.assertEqual(card["away_full_name"], "Buffalo Bills")
        self.assertEqual(card["home_full_name"], "Lions")
        for payload in (card, favorite_card):
            self.assertEqual(payload["away_logo"], teams[0]["logo"])
            self.assertEqual(payload["home_logo"], teams[1]["logos"][0]["href"])

    def test_no_live_games_uses_next_start_times_and_survives_partial_outage(self):
        def scoreboard(sport, date_key):
            if sport == "pga":
                raise HTTPException(502)
            if date_key == "202511":
                return Snapshot({"events": [
                    game("tomorrow", "pre", "2025-11-16T17:30:00Z"),
                    game("outside-the-window", "pre", "2025-11-29T17:30:00Z"),
                ]}, 123)
            postponed = game("postponed", "pre")
            postponed["competitions"][0]["status"]["type"]["name"] = "STATUS_POSTPONED"
            return Snapshot({"events": [game("today", "pre"), postponed]}, 123)

        with patch.object(slate, "_scoreboard", side_effect=scoreboard), self.assertLogs("services.slate"):
            data = slate.get_live_slate(["pga", "nfl"], self.selected_date, now=self.now)
        self.assertEqual(data["live"], [])
        self.assertEqual([game["id"] for game in data["upcoming"]], ["today", "tomorrow"])
        self.assertEqual(data["unavailable_sports"], ["pga"])

    def test_favorites_find_the_next_matching_game_and_keep_recent_results(self):
        now = datetime(2025, 11, 15, 16, tzinfo=timezone.utc)
        yesterday = game("yesterday", "post", "2025-11-15T01:15:00Z")
        today = game("today", "post", "2025-11-15T15:00:00Z")
        upcoming = game("upcoming", "pre", "2025-11-17T01:15:00Z")
        unmatched = game("unmatched", "pre", "2025-11-15T18:00:00Z")
        unmatched["competitions"][0]["competitors"][1]["team"]["id"] = "17"
        old = game("too-old", "post", "2025-11-13T18:00:00Z")
        nfl = {
            "20251114": [yesterday, old],
            "20251115": [today, yesterday, unmatched],
            "202511": [unmatched, upcoming, upcoming],
        }

        def scoreboard(sport, date_key):
            events = nfl.get(date_key, []) if sport == "nfl" else (
                [game("hockey-live", "in")] if date_key == "20251115" else []
            )
            return Snapshot({"events": events}, 123)

        with patch.object(slate, "_scoreboard", side_effect=scoreboard):
            data = slate.get_favorites_slate([("nfl", "2"), ("nhl", "")], now=now)
        self.assertEqual([event["id"] for event in data["live"]], ["hockey-live"])
        self.assertEqual([event["id"] for event in data["upcoming"]], ["upcoming"])
        self.assertEqual([event["id"] for event in data["results"]], ["today", "yesterday"])

    def test_saved_game_finals_include_only_today_and_yesterday(self):
        now = datetime(2025, 11, 15, 16, tzinfo=timezone.utc)
        events = {
            "20251113": [game("old", "post", "2025-11-14T02:00:00Z")],
            "20251114": [game("yesterday", "post", "2025-11-15T02:00:00Z")],
            "20251115": [game("today", "post", "2025-11-15T15:00:00Z"), game("live", "in"), game("unsaved", "post")],
            "20251116": [game("upcoming", "pre", "2025-11-16T19:00:00Z")],
            "20251117": [game("future-final", "post", "2025-11-17T19:00:00Z")],
        }
        saved = [("cbb", event["id"], datetime.strptime(day, "%Y%m%d").date())
                 for day, games in events.items() for event in games if event["id"] != "unsaved"]
        with patch.object(slate, "_scoreboard", side_effect=lambda _, day: Snapshot({"events": events[day]}, 123)):
            data = slate.get_favorites_slate([], saved_games=saved, now=now)
        self.assertEqual([item["id"] for item in data["results"]], ["today", "yesterday"])
        self.assertEqual([item["id"] for item in data["live"]], ["live"])
        self.assertEqual([item["id"] for item in data["upcoming"]], ["upcoming"])

    def test_favorites_overlap_recent_and_future_feeds(self):
        started = Barrier(3)
        def scoreboard(sport, date_key):
            started.wait(timeout=3)
            return Snapshot({"events": []}, 123)

        with patch.object(slate, "_scoreboard", side_effect=scoreboard):
            slate.get_favorites_slate([("nba", "2")], now=datetime(2025, 11, 15, 16, tzinfo=timezone.utc))

    def test_favorites_keep_all_remaining_games_today_and_look_ahead(self):
        now = datetime(2025, 11, 15, 16, tzinfo=timezone.utc)
        today = [game(str(index), "pre") for index in range(8)]
        tomorrow = game("tomorrow", "pre", "2025-11-16T19:00:00Z")
        final_day = game("final-day", "pre", "2025-11-22T19:00:00Z")

        def scoreboard(_sport, date_key):
            events = {"20251115": today, "20251116": [tomorrow], "20251122": [final_day]}
            return Snapshot({"events": events.get(date_key, [])}, 123)

        with patch.object(slate, "_scoreboard", side_effect=scoreboard):
            data = slate.get_favorites_slate([("cbb", "")], now=now)
        self.assertEqual([event["id"] for event in data["upcoming"]],
                         [str(index) for index in range(8)] + ["tomorrow", "final-day"])

    def test_favorites_windows_load_disjoint_dates_and_preserve_saved_games(self):
        now = datetime(2025, 11, 15, 16, tzinfo=timezone.utc)
        today = game("today", "pre")
        future = game("future", "pre", "2025-11-16T19:00:00Z")
        saved_games = [
            ("nba", "expired", date(2025, 11, 13)), ("nba", "final", date(2025, 11, 14)),
            ("nba", "saved-later", date(2025, 11, 25)),
        ]
        fixtures = {
            ("nhl", "20251115"): [today], ("nhl", "202511"): [today, future],
            ("nba", "20251114"): [game("final", "post", "2025-11-14T21:00:00Z")],
            ("nba", "20251125"): [game("saved-later", "pre", "2025-11-25T21:00:00Z")],
        }

        def scoreboard(sport, date_key):
            return Snapshot({"events": fixtures.get((sport, date_key), [])}, 123)

        with patch.object(slate, "_scoreboard", side_effect=scoreboard) as provider:
            recent = slate.get_favorites_slate([("nhl", "2")], now=now, saved_games=saved_games, window="recent")
            self.assertCountEqual(provider.call_args_list, [call("nhl", "20251114"), call("nba", "20251114"), call("nhl", "20251115")])
            provider.reset_mock()
            later = slate.get_favorites_slate([("nhl", "2")], now=now, saved_games=saved_games, window="later")
            self.assertCountEqual(provider.call_args_list, [call("nhl", "202511"), call("nba", "20251125")])

        self.assertEqual([card["id"] for card in recent["upcoming"]], ["today"])
        self.assertEqual([card["id"] for card in recent["results"]], ["final"])
        self.assertEqual([card["id"] for card in later["upcoming"]], ["future", "saved-later"])
        self.assertEqual(later["results"], [])

    def test_college_basketball_and_football_use_daily_lookahead_queries(self):
        def scoreboard(_sport, date_key):
            if date_key == "20251116":
                events = [game(str(i), "pre", f"2025-11-16T17:{i:02d}:00Z") for i in range(8)]
            else:
                events = []
            return Snapshot({"events": events}, 123)

        for sport in ("cbb", "cfb"):
            with self.subTest(sport=sport), patch.object(slate, "_scoreboard", side_effect=scoreboard) as provider:
                data = slate.get_live_slate([sport], self.selected_date, now=self.now)
                self.assertEqual(provider.call_args_list, [call(sport, "20251115"), call(sport, "20251116")])
                self.assertEqual(len(data["upcoming"]), 6)


if __name__ == "__main__":
    unittest.main()
