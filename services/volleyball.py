"""Use a single NCAA rally log for tournament scores and play-by-play."""
import logging
import re
from datetime import datetime

import requests

from services.feed_text import feed_json

from services.snapshots import SnapshotCache

BASE = "https://ncaa-api.henrygd.me"
cache = SnapshotCache(capacity=48)
logger = logging.getLogger(__name__)


def _fetch(path):
    response = requests.get(BASE + path, timeout=2)
    response.raise_for_status()
    return feed_json(response)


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


def _is_lineup(text, clock):
    if re.search(r"\bstarters:", text, re.I):
        return True
    if not re.search(r"\bsubs:", text, re.I):
        return False
    # NCAA appends substitution summaries after the final rally, sometimes
    # even a single name. Those entries have an all-zero timestamp.
    return ";" in text or bool(re.fullmatch(r"0+(?::0+)+(?:\.0+)?", clock))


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
                if text and not _is_lineup(text, str(entry.get("clock") or group.get("clock") or "")):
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
    event["volleyball_match"] = (contest, reverse)


ATTACK = {"kills": "Kills", "attackErrors": "Attack errors", "attackAttempts": "Attempts",
          "hittingPercentage": "Hitting %"}
TOTALS = {**ATTACK, "assists": "Assists", "serviceAces": "Aces", "serviceErrors": "Serve errors",
          "digs": "Digs", "blockSolos": "Solo blocks", "blockAssists": "Block assists"}
PLAYER = {"kills": "K", "assists": "A", "serviceAces": "SA", "digs": "DIG", "attackErrors": "E",
          "attackAttempts": "TA", "hittingPercentage": "PCT", "blockSolos": "BS", "blockAssists": "BA"}
KILL = re.compile(r"Kill by (.+?)(?: \(from (.+?)\))?\.?$", re.I)
ACE = re.compile(r"Service ace (?:by (.+?)|\((.+?)\))\.?$", re.I)


def _comparison(stats, fields):
    return [{"label": label, **{side: values.get(key) for side, values in stats.items()}}
            for key, label in fields.items() if any(values.get(key) not in (None, "") for values in stats.values())]


def _group(name, fields, rows):
    columns = [{"label": label, "description": TOTALS[key]} for key, label in fields.items()]
    return [{"name": name, "columns": columns, "rows": rows}] if rows else []


def _set_players(plays, number, roster):
    counts = {}
    for play in plays:
        if play["period"] != number or not play["scoring"]:
            continue
        kill = KILL.fullmatch(play["text"])
        ace = ACE.fullmatch(play["text"])
        if kill:
            credits = [(kill[1], 0), (kill[2], 1)]
        elif ace:
            credits = [(ace[1] or ace[2], 2)]
        else:
            continue
        for name, column in credits:
            if name in roster and roster[name]:
                counts.setdefault(name, [0, 0, 0])[column] += 1
    fields = {"kills": "K", "assists": "A", "serviceAces": "SA"}
    return {side: _group("Recorded in play-by-play", fields, [
        {"name": name, "values": values} for name, values in counts.items() if roster[name] == side
    ]) for side in ("away", "home")}


def box_score(payload, reverse, plays):
    boxes = {str(box["teamId"]): box for box in payload["teamBoxscore"]}
    totals, players, sets, roster = {}, {}, {}, {}
    for team in payload["teams"]:
        side = "home" if team["isHome"] != reverse else "away"
        box = boxes[str(team["teamId"])]
        totals[side] = box["teamStats"]
        for line in totals[side].get("sets") or []:
            sets.setdefault(int(line["game"]), {})[side] = line
        rows = []
        for player in box.get("playerStats") or []:
            if player.get("participated") is False:
                continue
            name = f'{player["firstName"]} {player["lastName"]}'.strip()
            roster[name] = side if name not in roster else None
            rows.append({"name": name, "values": [player.get(key) or "—" for key in PLAYER]})
        players[side] = _group("Match totals", PLAYER, rows)
    if len(totals) != 2:
        raise ValueError("Missing team")
    periods = {number: {"team": _comparison(sets.get(number, {}), ATTACK),
                        "players": _set_players(plays, number, roster)}
               for number in sorted({play["period"] for play in plays})}
    return {"team": _comparison(totals, TOTALS), "players": players, "sets": periods}


def match_stats(event, state):
    if not event.get("volleyball_match"):
        return None
    contest, reverse = event["volleyball_match"]
    try:
        data = cache.get(("box", contest, state), lambda: _fetch(f"/game/{contest}/boxscore"),
                         ttl=10 if state == "in" else 1800, max_stale=0).data
        if str(data["contestId"]) == contest:
            return box_score(data, reverse, event["volleyball_plays"])
    except (requests.RequestException, KeyError, TypeError, ValueError, AttributeError) as exc:
        logger.debug("Volleyball stats unavailable for %s (%s)", contest, type(exc).__name__)
    return None
