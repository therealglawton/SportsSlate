import csv
import re
from datetime import date
from io import StringIO
from math import isfinite

import requests

from services.feed_text import feed_json, repair_text

from normalize import normalize_team
from services.snapshots import snapshots

SCHEDULE_URL = "https://barttorvik.com/{season}_super_sked.json"
TEAM_RATINGS_URL = "https://barttorvik.com/{season}_team_results.csv"
TEAM_RATING_COLUMNS = {
    "rank": "rank",
    "adj_offense_rank": "oe Rank",
    "adj_defense_rank": "de Rank",
    "adj_tempo": "adjt",
}
PUBLISHED_RANKS = ("rank", "adj_offense_rank", "adj_defense_rank")
PREGAME_LINE = re.compile(
    r"(?P<favorite>.+?)(?: -\d+(?:\.\d+)?, \d+-\d+)? \((?P<percent>\d+(?:\.\d+)?)%\)"
)


def _load_schedule(season: int) -> dict[str, list[dict]]:
    response = requests.get(SCHEDULE_URL.format(season=season), timeout=5)
    response.raise_for_status()
    rows = feed_json(response)
    if not isinstance(rows, list) or not rows:
        raise ValueError("Torvik returned an invalid schedule")

    schedule = {}
    # Torvik's super schedule separates projected points/tempo from actual results.
    for row in rows:
        if not isinstance(row, list) or len(row) < 48:
            continue
        game_id, day, _, _, line, thrill, _, _, team1 = row[:9]
        team1_wp, team1_points, team2 = row[12:15]
        team2_wp, team2_points, tempo = row[18:21]
        if not all(isinstance(value, str) and value for value in (day, team1, team2)):
            continue
        if not all(isinstance(points, (int, float)) and points > 0 for points in (team1_points, team2_points)):
            continue

        completed = row[23] == 1
        if completed:
            # The numeric probabilities can be replaced by the result after the game.
            prediction = PREGAME_LINE.fullmatch(line) if isinstance(line, str) else None
            if prediction is None:
                continue
            favorite = normalize_team(prediction["favorite"])
            probability = float(prediction["percent"])
            if probability > 100:
                continue
            if favorite == normalize_team(team1):
                team2_percent = 100 - probability
            elif favorite == normalize_team(team2):
                team2_percent = probability
            else:
                continue
        elif all(isinstance(value, (int, float)) and 0 <= value <= 1 for value in (team1_wp, team2_wp)):
            team2_percent = team2_wp * 100
        else:
            continue

        # Treat team1/team2 as a pair. The scoreboard matcher resolves the actual venue orientation.
        schedule.setdefault(day, []).append({
            "GameID": game_id,
            "Visitor": team1,
            "Home": team2,
            "VisitorPred": round(team1_points),
            "HomePred": round(team2_points),
            "HomeWP": team2_percent,
            "ThrillScore": thrill if isinstance(thrill, (int, float)) else None,
            "PredTempo": tempo if isinstance(tempo, (int, float)) and tempo > 0 else None,
            "VisitorRank": row[46] or None,
            "HomeRank": row[47] or None,
        })
    if not schedule:
        raise ValueError("Torvik returned no readable projections")
    return schedule


def _season(day: date) -> int:
    return day.year + (day.month >= 10)


def fetch_projections(day: str) -> list[dict]:
    selected = date.fromisoformat(day)
    season = _season(selected)
    schedule = snapshots.get(("torvik-schedule", season), lambda: _load_schedule(season), ttl=300, max_stale=3600)
    key = f"{selected.month}/{selected.day}/{selected.year % 100:02d}"
    return schedule.data.get(key, [])


def _load_team_ratings(season: int) -> dict[str, dict]:
    response = requests.get(TEAM_RATINGS_URL.format(season=season), timeout=5)
    response.raise_for_status()
    rows = csv.DictReader(StringIO(repair_text(response.content.decode("utf-8-sig"))))
    expected = {"team", *TEAM_RATING_COLUMNS.values()}
    if not expected.issubset(rows.fieldnames or []):
        raise ValueError("Torvik returned invalid team ratings")

    teams = []
    for row in rows:
        team = normalize_team(row["team"])
        if not team:
            continue
        try:
            values = {metric: float(row[column]) for metric, column in TEAM_RATING_COLUMNS.items()}
        except (TypeError, ValueError):
            continue
        if not all(isfinite(value) for value in values.values()):
            continue
        if not all(values[key].is_integer() and values[key] >= 1 for key in PUBLISHED_RANKS):
            continue
        teams.append((team, values))

    if not teams:
        raise ValueError("Torvik returned no readable team ratings")

    tempo_ranks = {}
    for rank, tempo in enumerate(sorted((values["adj_tempo"] for _, values in teams), reverse=True), 1):
        tempo_ranks.setdefault(tempo, rank)

    ratings = {}
    ambiguous = set()
    for team, values in teams:
        if team in ambiguous:
            continue
        if team in ratings:
            ambiguous.add(team)
            del ratings[team]
            continue
        ratings[team] = {
            **{key: int(values[key]) for key in PUBLISHED_RANKS},
            "adj_tempo_rank": tempo_ranks[values["adj_tempo"]],
        }
    return ratings


def get_team_comparison(day: date, away: str, home: str) -> dict:
    season = _season(day)
    ratings = snapshots.get(
        ("torvik-team-ratings", season), lambda: _load_team_ratings(season), ttl=900, max_stale=21600,
    )
    away_key, home_key = normalize_team(away), normalize_team(home)
    if away_key == home_key:
        return {"away": None, "home": None, "stale": ratings.stale}
    return {"away": ratings.data.get(away_key), "home": ratings.data.get(home_key), "stale": ratings.stale}
