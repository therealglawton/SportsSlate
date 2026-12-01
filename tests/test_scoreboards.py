from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from threading import Barrier
import unittest
from unittest.mock import Mock, call, patch

from fastapi import HTTPException

from services import build, espn, mlb_espn, pga_espn, slate
from services.snapshots import Snapshot, SnapshotCache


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

    def test_kickoffs_keep_future_mode(self):
        snapshot = Snapshot({"events": [game("scheduled", "pre")]}, 123)
        with patch.object(build, "get_scoreboard_snapshot", return_value=snapshot):
            result = build.build_games_for_date("29991115", "2999-11-15", "cfb")
        self.assertEqual(result["mode"], "future")
        self.assertEqual(result["games"][0]["start_utc"], "2025-11-15T19:00:00Z")

    def test_kenpom_failure_leaves_real_scores_available(self):
        snapshot = Snapshot({"events": [game("live", "in")]}, 123)
        with (
            patch.object(build, "get_scoreboard_snapshot", return_value=snapshot) as scoreboard,
            patch.object(build, "snapshots", SnapshotCache()),
            patch.object(build, "fetch_fanmatch", side_effect=HTTPException(502)) as kenpom,
            self.assertLogs("services.build"),
        ):
            result = build.build_games_for_date("20251115", "2025-11-15", "cbb")
        scoreboard.assert_called_once()
        kenpom.assert_called_once()
        self.assertFalse(result["predictions_available"])
        self.assertEqual(result["games"][0]["home_score"], 7)
        self.assertFalse(result["games"][0]["kp_found"])

    def test_unmatched_kenpom_teams_do_not_trigger_a_second_fetch(self):
        snapshot = Snapshot({"events": [game("matched", "in"), game("unmatched", "post")]}, 123)
        snapshot.data["events"][1]["competitions"][0]["competitors"][0]["team"]["shortDisplayName"] = "Packers"
        prediction = {"Visitor": "Lions", "Home": "Bills", "VisitorPred": 80, "HomePred": 77, "HomeWP": 42}
        with (
            patch.object(build, "get_scoreboard_snapshot", return_value=snapshot) as scoreboard,
            patch.object(build, "snapshots", SnapshotCache()),
            patch.object(build, "fetch_fanmatch", return_value=[prediction]) as kenpom,
        ):
            result = build.build_games_for_date("20251115", "2025-11-15", "cbb")
        scoreboard.assert_called_once()
        kenpom.assert_called_once()
        self.assertTrue(result["predictions_available"])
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
    def test_thru_uses_active_round_and_waiting_leader_keeps_rank(self):
        event = {
            "id": "74", "name": "A golf tournament",
            "competitions": [{
                "status": {"type": {"state": "in", "detail": "Round 2 - In Progress"}},
                "competitors": [
                    {"athlete": {"displayName": "Leader"}, "score": "-7", "linescores": [
                        {"period": 1, "linescores": [{}] * 18}, {"period": 2, "linescores": []},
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
        self.assertEqual(challenger["holes_completed"], 6)
        self.assertEqual(challenger["round_holes"], {1: 18, 2: 6})


class LiveSlateTests(unittest.TestCase):
    selected_date = date(2025, 11, 15)
    now = datetime(2025, 11, 15, 17, tzinfo=timezone.utc)

    def test_live_view_only_requests_selected_sports(self):
        result = Snapshot({"events": [game("live", "in")]}, 123)
        with patch.object(slate, "_scoreboard", return_value=result) as provider:
            data = slate.get_live_slate(["nfl"], self.selected_date, now=self.now)
        provider.assert_called_once_with("nfl", "20251115")
        self.assertEqual(data["live"][0]["sport"], "nfl")
        self.assertEqual(data["upcoming"], [])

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

    def test_basketball_uses_daily_queries_and_stops_when_enough_games_are_found(self):
        def scoreboard(_sport, date_key):
            if date_key == "20251116":
                events = [game(str(i), "pre", f"2025-11-16T17:{i:02d}:00Z") for i in range(8)]
            else:
                events = []
            return Snapshot({"events": events}, 123)

        with patch.object(slate, "_scoreboard", side_effect=scoreboard) as provider:
            data = slate.get_live_slate(["cbb"], self.selected_date, now=self.now)
        self.assertEqual(provider.call_args_list, [call("cbb", "20251115"), call("cbb", "20251116")])
        self.assertEqual(len(data["upcoming"]), 6)


if __name__ == "__main__":
    unittest.main()
