import re
from datetime import date

import requests

from normalize import normalize_team
from services.snapshots import snapshots

SCHEDULE_URL = "https://barttorvik.com/{season}_super_sked.json"
PREGAME_LINE = re.compile(
    r"(?P<favorite>.+?)(?: -\d+(?:\.\d+)?, \d+-\d+)? \((?P<percent>\d+(?:\.\d+)?)%\)"
)


def _load_schedule(season: int) -> dict[str, list[dict]]:
    response = requests.get(SCHEDULE_URL.format(season=season), timeout=5)
    response.raise_for_status()
    rows = response.json()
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


def fetch_projections(day: str) -> list[dict]:
    selected = date.fromisoformat(day)
    season = selected.year + (selected.month >= 10)
    schedule = snapshots.get(("torvik-schedule", season), lambda: _load_schedule(season), ttl=300, max_stale=3600)
    key = f"{selected.month}/{selected.day}/{selected.year % 100:02d}"
    return schedule.data.get(key, [])
