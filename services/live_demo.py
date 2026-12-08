"""Fictional live games for testing Live Now (`/api/live?demo=true`, opened with `?demoLive=1`).

Everything is computed from the clock, so every request sees the same games: scores move
every few seconds and games start and finish every minute or two. Temporary: remove when
Live Now testing is done.
"""
import math
import random
from datetime import datetime, timedelta, timezone

CYCLE_SECONDS = 1800
TICK_SECONDS = 3

# sport, away, home, away abbreviation, home abbreviation, start (seconds into the cycle),
# length (seconds), home edge (0.5 is even), network
GAMES = [
    ("nba", "Harbor City Hawks", "Ridgeview Rockets", "HCH", "RVR", 0, 960, 0.50, "ESPN"),
    ("nba", "Lakeshore Lynx", "Summit Peaks", "LSL", "SUM", 120, 900, 0.62, "TNT"),
    ("nba", "Copper Valley Coyotes", "Bayside Bolts", "CVC", "BAY", 300, 1020, 0.48, ""),
    ("nba", "Northgate Knights", "Pinecrest Pilots", "NGK", "PCP", 540, 960, 0.70, "NBA TV"),
    ("cbb", "Westbrook State", "Eastfield", "WBS", "EFU", 60, 1080, 0.52, "ESPN2"),
    ("cbb", "Maple Hill", "Stonebridge", "MPH", "STB", 240, 1020, 0.55, "FS1"),
    ("cbb", "Granite Falls", "Silver Lake", "GRF", "SLK", 420, 960, 0.38, ""),
    ("cbb", "Oak Ridge Tech", "Brookhaven", "ORT", "BKH", 660, 1080, 0.50, "ESPNU"),
    ("cbb", "Riverbend", "Cedar Point", "RVB", "CDP", 900, 1020, 0.66, "CBSSN"),
    ("nhl", "Frostport Wolves", "Ironwood Bears", "FPW", "IWB", 180, 1080, 0.50, "ESPN+"),
    ("nhl", "Glacier Bay Orcas", "Redstone Rams", "GBO", "RSR", 480, 1020, 0.56, ""),
    ("nhl", "Highland Herons", "Kingsport Kings", "HLH", "KSK", 780, 1080, 0.47, "TNT"),
    ("nfl", "Capital City Captains", "Desert Springs Scorpions", "CAP", "DSS", 90, 1500, 0.53, "FOX"),
    ("nfl", "Blue Harbor Mariners", "Prairie Thunder", "BHM", "PRT", 600, 1500, 0.60, "CBS"),
    ("nba", "Sunset Shores", "Mountain View Miners", "SSS", "MVM", 1200, 960, 0.51, "ESPN"),
    ("cbb", "Fairview", "Hollow Creek", "FVW", "HCK", 1320, 1080, 0.45, ""),
]
PERIODS = {"nba": 4, "cbb": 2, "nhl": 3, "nfl": 4}
PERIOD_SECONDS = {"nba": 720, "cbb": 1200, "nhl": 1200, "nfl": 900}
# Chance of a score in one tick, and the points it is worth.
SCORING = {
    "nba": (0.32, (2, 2, 2, 3, 3, 1)),
    "cbb": (0.19, (2, 2, 2, 3, 1)),
    "nhl": (0.016, (1,)),
    "nfl": (0.018, (7, 7, 3, 3, 6)),
}
PROBABILITY_SCALE = {"nba": 6, "cbb": 5, "nhl": 1, "nfl": 7}


def _period_label(sport: str, period: int) -> str:
    if sport == "cbb":
        return ("1st", "2nd")[period - 1] if period <= 2 else "OT"
    if sport == "nhl":
        return ("1st", "2nd", "3rd")[period - 1] if period <= 3 else "OT"
    return f"Q{period}" if period <= 4 else "OT"


def get_demo_live_slate(sports: list[str], now: datetime | None = None) -> dict:
    # Imported here so this module can be deleted without touching slate.py's imports.
    from services.slate import LOOKAHEAD_DAYS, _sort_live

    now = now or datetime.now(timezone.utc)
    seconds = now.timestamp()
    position = seconds % CYCLE_SECONDS
    cycle = int(seconds // CYCLE_SECONDS)
    cards, probabilities = [], {}
    for index, (sport, away, home, away_abbr, home_abbr, start, length, edge, network) in enumerate(GAMES):
        if sport not in sports:
            continue
        elapsed = (position - start) % CYCLE_SECONDS
        if elapsed >= length:
            continue
        game_cycle = cycle - (1 if position < start else 0)
        rng = random.Random(f"{index}:{game_cycle}")
        chance, points = SCORING[sport]
        away_score = home_score = 0
        for _ in range(int(elapsed // TICK_SECONDS)):
            if rng.random() < chance:
                scored = rng.choice(points)
                if rng.random() < edge:
                    home_score += scored
                else:
                    away_score += scored

        progress = elapsed / length
        periods = PERIODS[sport]
        period = min(int(progress * periods) + 1, periods)
        period_progress = progress * periods - (period - 1)
        clock = max(1, round(PERIOD_SECONDS[sport] * (1 - period_progress)))
        # Tied in the last stretch: play overtime so the urgent promotion can be seen.
        if period == periods and away_score == home_score and progress > 0.97:
            period, clock = periods + 1, max(1, round(PERIOD_SECONDS[sport] * (1 - progress) * 30))
        detail = f"{clock // 60}:{clock % 60:02d} - {_period_label(sport, period)}"

        event_id = f"demo{index}"
        card = {
            "id": event_id, "sport": sport, "title": f"{away} @ {home}",
            "away": away, "home": home, "away_full_name": away, "home_full_name": home,
            "away_abbr": away_abbr, "home_abbr": home_abbr, "away_logo": None, "home_logo": None,
            "away_rank": None, "home_rank": None, "url": "", "state": "in",
            "status_name": "STATUS_IN_PROGRESS", "detail": detail,
            "start": (now - timedelta(seconds=elapsed)).isoformat(),
            "date": now.date().isoformat(),
            "away_score": away_score, "home_score": home_score, "period": period, "clock": clock,
            "away_team_id": "", "home_team_id": "", "away_conference_id": "", "home_conference_id": "",
            "network": network,
        }
        if sport == "nfl":
            possession = "home" if int(elapsed // 45) % 2 else "away"
            yard = 20 + int(elapsed // TICK_SECONDS) * 7 % 60
            spot_team = away_abbr if (possession == "away") == (yard < 50) else home_abbr
            card["football_live"] = {
                "possession": possession,
                "ball_position": f"{spot_team} {yard if yard <= 50 else 100 - yard}",
                "down_distance": f"{1 + int(elapsed // TICK_SECONDS) % 4} & {1 + int(elapsed) % 10}",
            }
        cards.append(card)

        weight = (home_score - away_score) / PROBABILITY_SCALE[sport] * (0.5 + 1.5 * progress)
        home_chance = round(100 / (1 + math.exp(-weight)), 1)
        probabilities[(sport, event_id)] = {"home": home_chance, "away": round(100 - home_chance, 1), "tie": 0}

    return {
        "live": _sort_live(cards, probabilities=probabilities), "upcoming": [], "results": [],
        "lookahead_days": LOOKAHEAD_DAYS, "stale_sports": [], "unavailable_sports": [],
    }
