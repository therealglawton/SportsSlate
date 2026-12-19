from datetime import datetime
from functools import lru_cache
from time import time

import requests

from services.espn import ESPN_SCOREBOARD_URLS
from utils.dates import TZ

ROUNDS = ("First Round", "Quarterfinal", "Semifinal", "National Championship")


def build_bracket(events, today):
    rounds = [[] for _ in ROUNDS]
    for event in events:
        for game in event.get("competitions", []):
            title = " ".join(note.get("headline", "") for note in game.get("notes", []))
            if "college football playoff" not in title.lower():
                continue
            for index, name in enumerate(ROUNDS):
                if name.lower() in title.lower():
                    start = datetime.fromisoformat(event["date"]).astimezone(TZ)
                    status = event["status"]["type"]
                    rounds[index].append(dict(
                        date=start.date(), time=start.strftime("%b %-d · %-I:%M %p ET"),
                        status=status, teams=game["competitors"],
                    ))
                    break

    first, quarters, semis, final = rounds
    if not first or not final or (today > final[0]["date"] and final[0]["status"]["state"] != "in"):
        return None
    if not any(sum(t.get("team", {}).get("displayName", "").upper() not in ("", "TBD")
                   for t in g["teams"]) == 2 for g in first):
        return None

    # Pair 8/9 with 1, 5/12 with 4, 7/10 with 2 and 6/11 with 3.
    # Use actual participants once known, so upsets preserve their paths.
    paths = {}
    for games in rounds:
        for game in games:
            teams = game["teams"]
            slot = next((paths[t["id"]] for t in teams if t.get("id") in paths), None)
            if slot is None:
                rank = min((t.get("curatedRank", {}).get("current", 99) for t in teams), default=99)
                slot = {8: 0, 5: 1, 7: 2, 6: 3, 1: 0, 4: 1, 2: 2, 3: 3}.get(rank, 9)
            game["slot"] = slot
            # ESPN reuses negative IDs for TBD opponents across unrelated games.
            for team in teams:
                if str(team.get("id", "")).isdigit() and int(team["id"]) > 0:
                    paths[team["id"]] = slot
        games.sort(key=lambda g: g["slot"])
    return list(zip(ROUNDS, rounds))


@lru_cache(maxsize=2)
def _schedule(year, minute):
    response = requests.get(ESPN_SCOREBOARD_URLS["cfb"], params={
        "dates": year, "seasontype": 3, "groups": 80, "limit": 200,
    }, timeout=8)
    response.raise_for_status()
    return response.json()["events"]


def current_bracket():
    today = datetime.now(TZ).date()
    if today.month not in (12, 1):
        return None
    year = today.year if today.month == 12 else today.year - 1
    return build_bracket(_schedule(year, int(time() // 60)), today)
