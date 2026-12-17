"""Use a single NCAA rally log for tournament scores and play-by-play."""
import logging
import re
from datetime import datetime

import requests

from services.snapshots import SnapshotCache

BASE = "https://ncaa-api.henrygd.me"
cache = SnapshotCache(capacity=48)
logger = logging.getLogger(__name__)


def _fetch(path):
    response = requests.get(BASE + path, timeout=2)
    response.raise_for_status()
    return response.json()


def _school(name):
    key = re.sub(r"[^a-z0-9]", "", name.lower())
    if key.endswith("state"):
        return key[:-5] + "st"
    return "pittsburgh" if key == "pitt" else key


def _contest(event, games):
    comp = event["competitions"][0]
    schools = {team["homeAway"]: _school(team["team"]["shortDisplayName"]) for team in comp["competitors"]}
    start = datetime.fromisoformat(comp.get("date") or event["date"]).timestamp()
    matches = []
    for row in games:
        game = row["game"]
        away, home = (_school(game[side]["names"]["short"]) for side in ("away", "home"))
        if not away or not home or away == home or {away, home} != set(schools.values()):
            continue
        if abs(start - int(game["startTimeEpoch"])) <= 7200 and str(game["gameID"]).isdecimal():
            matches.append((str(game["gameID"]), away != schools["away"]))
    return matches[0] if len(matches) == 1 else None


def rally_log(payload, reverse):
    wins = {"away": 0, "home": 0}
    lines = []
    plays = []
    for period in payload["periods"]:
        number = period["periodNumber"]
        if number != len(lines) + 1 or number > 5 or 3 in wins.values():
            raise ValueError("Invalid set sequence")
        away = home = 0
        for group in period["playbyplayStats"]:
            for entry in group["plays"]:
                text = entry["playText"].strip()
                point = entry.get("visitorScore"), entry.get("homeScore")
                play = {"period": number, "text": text, "scoring": None not in point}
                if play["scoring"]:
                    a, h = point[::-1] if reverse else point
                    if not text or any(type(value) is not int or value < 0 for value in point):
                        raise ValueError("Incomplete rally sequence")
                    away, home = a, h
                    play["score_after"] = {"away": away, "home": home}
                if text:
                    plays.append(play)
        # Challenges can reverse a point. Use the last published score in each set.
        if max(away, home) >= (15 if number == 5 else 25) and abs(away - home) >= 2:
            wins["away" if away > home else "home"] += 1
        elif number < len(payload["periods"]):
            raise ValueError("Missing end of set")
        lines.append({"period": number, "away": away, "home": home})
    if not lines or not any(play["scoring"] for play in plays):
        raise ValueError("No rallies yet")
    return wins, lines, plays[::-1]


def update_match(event, day):
    comp = event["competitions"][0]
    status = comp["status"]
    state = status["type"]["state"]
    try:
        schedule = cache.get(("schedule", day), lambda: _fetch(
            f"/scoreboard/volleyball-women/d1/{day[:4]}/{day[4:6]}/{day[6:]}"
        )["games"], ttl=600)
        match = _contest(event, schedule.data)
        if not match:
            return
        contest, reverse = match

        def load():
            payload = _fetch(f"/game/{contest}/play-by-play")
            if str(payload["contestId"]) != contest:
                raise ValueError("Wrong contest")
            result = rally_log(payload, reverse)
            if state == "post" and 3 not in result[0].values():
                raise ValueError("Final rally pending")
            return (*result, payload.get("status") == "final")

        snapshot = cache.get(("rallies", contest, state, reverse), load,
                             ttl=5 if state == "in" else 1800, max_stale=0)
        wins, lines, plays, final = snapshot.data
    except (requests.RequestException, KeyError, TypeError, ValueError, AttributeError, IndexError) as exc:
        logger.debug("Volleyball plays unavailable for %s (%s)", event.get("id"), type(exc).__name__)
        return

    for team in comp["competitors"]:
        side = team["homeAway"]
        team["score"] = str(wins[side])
        team["linescores"] = [{"period": line["period"], "value": line[side]} for line in lines]
    status["period"] = len(lines)
    if final and 3 in wins.values():
        status["type"].update(state="post", name="STATUS_FINAL", shortDetail="Final", completed=True)
    event["volleyball_plays"] = plays
