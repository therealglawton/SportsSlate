import logging
from datetime import date
from typing import Literal

import requests
from fastapi import HTTPException

from services.build import get_torvik_home_win_chance
from services.espn import ESPN_SCOREBOARD_URLS, espn_game_url, get_scoreboard_snapshot, parse_games, period_scores
from services.espn_analytics import latest_win_probability, matchup_predictor
from services.explore import FeedUnavailable, get_scheduled_event
from services.mlb_espn import get_mlb_game_summary, get_mlb_scoreboard_snapshot, mlb_game_url
from services.pregame import is_pregame, read_pregame_odds
from services.snapshots import snapshots

GameSport = Literal["nfl", "cfb", "cbb", "nba", "nhl", "mch", "mlb", "wvb"]
HOCKEY_SPORTS = {"nhl", "mch"}
logger = logging.getLogger(__name__)
RECENT_PLAY_LIMIT = 6


def _recent_plays(payload: dict, sport: GameSport) -> list[dict]:
    if sport in {"cbb", "nba", *HOCKEY_SPORTS}:
        plays = payload.get("plays") or []
    else:
        drives = payload.get("drives") or {}
        all_drives = [*(drives.get("previous") or []), drives.get("current") or {}]
        plays = [play for drive in all_drives for play in drive.get("plays") or []]

    recent = []
    seen = set()
    for play in reversed(plays):
        text = str(play.get("text") or play.get("shortText") or "").strip()
        lower = text.lower()
        if not text or lower.startswith(("start of", "end of")) or lower in ("start game", "end game", "game start", "game end", "halftime"):
            continue
        period = (play.get("period") or {}).get("number")
        clock = (play.get("clock") or {}).get("displayValue") or ""
        key = play.get("id") or (period, clock, text)
        if key in seen:
            continue
        seen.add(key)
        recent.append({"text": text, "period": period, "clock": clock, "scoring": bool(play.get("scoringPlay"))})
        if len(recent) == RECENT_PLAY_LIMIT:
            break
    return recent


def _fetch_espn_summary(sport: GameSport, event_id: str) -> dict:
    league_url = ESPN_SCOREBOARD_URLS[sport].removesuffix("/scoreboard")
    response = requests.get(f"{league_url}/summary", params={"event": event_id}, timeout=2)
    response.raise_for_status()
    return response.json()


def _summary_status(payload: dict) -> dict:
    header = ((payload.get("header") or {}).get("competitions") or [{}])[0] or {}
    return (header.get("status") or {}).get("type") or {}


def _fetch_game_summary(sport: GameSport, event_id: str, side_by_id: dict) -> dict:
    payload = _fetch_espn_summary(sport, event_id)
    boxscore = payload.get("boxscore")
    if not isinstance(boxscore, dict):
        boxscore = {}
    state = _summary_status(payload).get("state")
    return {
        "plays": _recent_plays(payload, sport),
        "box_score": {"team": _team_stats(boxscore, side_by_id), "players": _player_stats(boxscore, side_by_id, sport)},
        "win_probability": latest_win_probability(payload) if state in ("in", None) else None,
    }


def get_game_summary(sport: GameSport, event_id: str, state: str, side_by_id: dict):
    return snapshots.get(
        ("game-summary", sport, event_id, state),
        lambda: _fetch_game_summary(sport, event_id, side_by_id),
        ttl=5 if state == "in" else 1800,
        max_stale=7200,
    )


TEAM_STAT_LABELS = {
    "netPassingYards": "Passing yards",
    "rushingYards": "Rushing yards",
    "possessionTime": "Time of possession",
    "fieldGoalsMade-fieldGoalsAttempted": "Field goals",
    "threePointFieldGoalsMade-threePointFieldGoalsAttempted": "3-pointers",
    "freeThrowsMade-freeThrowsAttempted": "Free throws",
}
PLAYER_GROUP_LABELS = {
    "passing": "Passing", "rushing": "Rushing", "receiving": "Receiving", "fumbles": "Fumbles",
    "defensive": "Defense", "interceptions": "Interceptions", "kickReturns": "Kick returns",
    "puntReturns": "Punt returns", "kicking": "Kicking", "punting": "Punting",
}
NHL_PLAYER_GROUP_LABELS = {
    "forwards": "Forwards",
    "defenses": "Defensemen",
    "skaters": "Skaters",
    "goalies": "Goalies",
}
NHL_SKATER_COLUMNS = ("G", "A", "S", "+/-", "TOI")
NHL_GOALIE_COLUMNS = ("SV", "SA", "GA", "SV%", "TOI")


def _team_stats(boxscore: dict, side_by_id: dict) -> list[dict]:
    stats = {}
    for team in boxscore.get("teams") or []:
        side = side_by_id.get(str((team.get("team") or {}).get("id")))
        if not side:
            continue
        for stat in team.get("statistics") or []:
            name = stat.get("name")
            label = TEAM_STAT_LABELS.get(name) or stat.get("label") or stat.get("displayName")
            value = stat.get("displayValue", stat.get("value"))
            if not isinstance(name, str) or not name or not label or value is None or value == "":
                continue
            text = str(value)
            if name.endswith("Pct") and "%" not in text and text.replace(".", "", 1).isdigit():
                text += "%"
            stats.setdefault(name, {"label": label}).setdefault(side, text)
    return list(stats.values())


def _player_stats(boxscore: dict, side_by_id: dict, sport: GameSport | None = None) -> dict:
    players = {"away": [], "home": []}
    for team in boxscore.get("players") or []:
        side = side_by_id.get(str((team.get("team") or {}).get("id")))
        if not side:
            continue
        groups = team.get("statistics") or []
        if sport in HOCKEY_SPORTS:
            # Process position-specific rows before the aggregate skater group.
            groups = sorted(groups, key=lambda group: group.get("name") == "skaters")
        seen_skaters = set()
        for group in groups:
            group_name = group.get("name")
            nhl_title = NHL_PLAYER_GROUP_LABELS.get(group_name) if sport in HOCKEY_SPORTS else None
            is_nhl_skater = nhl_title in ("Forwards", "Defensemen", "Skaters")
            title = PLAYER_GROUP_LABELS.get(group_name) or group.get("text") or "Box score"
            title = nhl_title or title
            labels = group.get("labels") or []
            if not labels:
                continue
            order = list(range(len(labels)))
            primary = NHL_SKATER_COLUMNS if is_nhl_skater else NHL_GOALIE_COLUMNS if nhl_title == "Goalies" else ()
            if primary:
                first = [labels.index(label) for label in primary if label in labels]
                order = first + [index for index in order if index not in first]
            descriptions = group.get("descriptions") or []
            columns = [
                {"label": labels[index], "description": descriptions[index] if index < len(descriptions) else labels[index]}
                for index in order
            ]
            rows = []
            for entry in group.get("athletes") or []:
                athlete = entry.get("athlete") or {}
                name = athlete.get("displayName") or athlete.get("shortName")
                values = entry.get("stats") or []
                if name and values and not entry.get("didNotPlay"):
                    if is_nhl_skater:
                        player_id = athlete.get("id") or name
                        if player_id in seen_skaters:
                            continue
                        seen_skaters.add(player_id)
                    player = {
                        "name": name,
                        "values": [
                            str(values[index]) if index < len(values) and values[index] not in (None, "") else None
                            for index in order
                        ],
                    }
                    if athlete.get("id"):
                        player["id"] = str(athlete["id"])
                    rows.append(player)
            if rows:
                players[side].append({"name": title, "columns": columns, "rows": rows})
    return players


def _fetch_pregame_details(sport: GameSport, event_id: str, competitors: list[dict]) -> dict:
    payload = _fetch_espn_summary(sport, event_id)
    status = _summary_status(payload)
    if status and not is_pregame(status):
        return {}
    return {
        "pregame_odds": read_pregame_odds(payload.get("pickcenter") or [], competitors),
        "matchup_predictor": matchup_predictor(payload),
    }


def get_game_details(sport: GameSport, event_id: str, game_date: date, *, team_id: str = "") -> dict:
    date_key = game_date.strftime("%Y%m%d")
    scoreboard_error = None
    try:
        scoreboard = get_mlb_scoreboard_snapshot(date_key) if sport == "mlb" else get_scoreboard_snapshot(date_key, sport)
    except (HTTPException, requests.RequestException) as exc:
        if not team_id:
            raise
        scoreboard_error = exc
        scoreboard = None
    raw = next((event for event in scoreboard.data["events"] if str(event.get("id")) == event_id), None) if scoreboard else None
    snapshot = scoreboard.metadata() if raw else None
    if not raw and team_id:
        try:
            raw = get_scheduled_event(sport, team_id, event_id, game_date)
        except FeedUnavailable as exc:
            raise HTTPException(status_code=502, detail="The team schedule is temporarily unavailable.") from exc
    if not raw and scoreboard_error:
        raise scoreboard_error
    games = parse_games(
        {"events": [raw]}, football=sport in ("nfl", "cfb"), volleyball=sport == "wvb", college_hockey=sport == "mch",
    ) if raw else []
    if not games:
        raise HTTPException(status_code=404, detail="That game is unavailable on the selected date.")

    game = games[0]
    competition = raw["competitions"][0]
    status_type = (competition.get("status") or {}).get("type") or {}
    game["url"] = mlb_game_url(event_id) if sport == "mlb" else espn_game_url(event_id, sport)
    game_period_scores = game["period_scores"] if sport == "wvb" else period_scores(competition)
    if sport == "cbb" and game["status_state"] == "in" and game["period"] == 1:
        # All points scored so far belong to H1, even if ESPN's line score lags.
        first_half = game_period_scores[0] if game_period_scores and game_period_scores[0]["period"] == 1 else {"period": 1}
        for side in ("away", "home"):
            score = game[f"{side}_score"]
            if score is not None:
                first_half[side] = score
        if len(first_half) > 1 and (not game_period_scores or game_period_scores[0] is not first_half):
            game_period_scores.insert(0, first_half)
    game["period_scores"] = game_period_scores
    competitors = competition.get("competitors") or []
    for competitor in competitors:
        side = competitor.get("homeAway")
        if side in ("away", "home"):
            game[f"{side}_abbr"] = (competitor.get("team") or {}).get("abbreviation")

    state = game["status_state"]
    response = {
        "game": game, "plays": None, "box_score": None, "matchup_predictor": None, "win_probability": None,
        "summary_stale": False, "snapshot": snapshot,
    }
    if sport == "wvb":
        return response
    if sport == "cbb" and is_pregame(status_type):
        game["kp_home_wp"] = get_torvik_home_win_chance(game, game_date.isoformat())
    if is_pregame(status_type) and not (snapshot or {}).get("stale"):
        try:
            if sport == "mlb":
                details = get_mlb_game_summary(event_id, ttl=60) or {}
            else:
                pregame = snapshots.get(
                    ("game-pregame", sport, event_id),
                    lambda: _fetch_pregame_details(sport, event_id, competitors),
                    ttl=60,
                )
                details = pregame.data
                response["summary_stale"] = pregame.stale
            response["matchup_predictor"] = details.get("matchup_predictor")
            if "pregame_odds" not in game and details.get("pregame_odds"):
                game["pregame_odds"] = details["pregame_odds"]
        except (requests.RequestException, TypeError, ValueError, AttributeError) as exc:
            logger.debug("Pregame details unavailable for %s %s (%s)", sport, event_id, type(exc).__name__)
    elif sport == "mlb" and state == "in":
        response["win_probability"] = (get_mlb_game_summary(event_id, ttl=4) or {}).get("win_probability")
    elif sport != "mlb" and state in ("in", "post"):
        side_by_id = {game[f"{side}_team_id"]: side for side in ("away", "home") if game[f"{side}_team_id"]}
        try:
            summary = get_game_summary(sport, event_id, state, side_by_id)
            response.update(summary.data, summary_stale=summary.stale)
            if state != "in":
                response["win_probability"] = None
        except (requests.RequestException, TypeError, ValueError, AttributeError) as exc:
            logger.debug("Box score unavailable for %s %s (%s)", sport, event_id, type(exc).__name__)

    return response
