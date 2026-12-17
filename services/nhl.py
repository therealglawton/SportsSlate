"""Official NHL live power-play situations."""

from datetime import datetime

import requests

from services.feed_text import feed_json

from services.snapshots import snapshots
from utils.dates import TZ

_NHL_ABBREVIATIONS = {"LA": "LAK", "NJ": "NJD", "SJ": "SJS", "TB": "TBL", "UTAH": "UTA"}


def _fetch_power_plays(day: str) -> dict:
    try:
        response = requests.get(f"https://api-web.nhle.com/v1/score/{day}", timeout=1.5)
        response.raise_for_status()
        payload = feed_json(response)
    except (requests.RequestException, ValueError):
        return {}

    situations = {}
    for game in payload.get("games", []):
        if game.get("gameState") not in ("LIVE", "CRIT") or (game.get("clock") or {}).get("inIntermission"):
            continue
        situation = game.get("situation") or {}
        remaining = situation.get("secondsRemaining")
        if type(remaining) is not int or remaining <= 0:
            continue
        sides = [side for side in ("away", "home")
                 if "PP" in ((situation.get(side + "Team") or {}).get("situationDescriptions") or [])]
        if len(sides) != 1:
            continue
        matchup = tuple((game.get(side + "Team") or {}).get("abbrev") for side in ("away", "home"))
        situations[matchup] = {"side": sides[0], "clock": f"{remaining // 60}:{remaining % 60:02d}"}
    return situations


def add_nhl_power_play(game: dict) -> None:
    if game.get("status_state") != "in" or not game.get("start_utc"):
        return
    try:
        day = datetime.fromisoformat(game["start_utc"]).astimezone(TZ).date().isoformat()
    except ValueError:
        return
    matchup = tuple(_NHL_ABBREVIATIONS.get(code, code) for code in (game.get("away_abbr"), game.get("home_abbr")))
    power_plays = snapshots.get(("nhl-power-plays", day), lambda: _fetch_power_plays(day), ttl=5).data
    if matchup in power_plays:
        game["power_play"] = power_plays[matchup]
