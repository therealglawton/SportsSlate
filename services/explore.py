import logging
import re
from datetime import date, datetime
from typing import Literal
from urllib.parse import urlencode, urlsplit

import requests

from services.espn import ESPN_TEAMS_URLS
from services.snapshots import snapshots
from utils.dates import TZ


ExploreSport = Literal["nfl", "cfb", "nba", "cbb", "mlb", "nhl", "wvb"]
LEAGUES = {
    "nfl": "NFL", "cfb": "College Football", "nba": "NBA", "cbb": "Men’s College Basketball",
    "mlb": "MLB", "nhl": "NHL", "wvb": "Women’s College Volleyball",
}
FOOTBALL_DIVISIONS = {"fbs": "FBS", "fcs": "FCS", "d2": "Division II", "d3": "Division III"}
FOOTBALL_GROUPS = {"fbs": 80, "fcs": 81, "d2": 57, "d3": 58}
STANDINGS_COLUMNS = {
    "nfl": (("wins", "W"), ("losses", "L"), ("ties", "T"), ("winPercent", "PCT"), ("streak", "STRK")),
    "nba": (("wins", "W"), ("losses", "L"), ("winPercent", "PCT"), ("gamesBehind", "GB"), ("streak", "STRK")),
    "mlb": (("wins", "W"), ("losses", "L"), ("winPercent", "PCT"), ("gamesBehind", "GB"), ("streak", "STRK")),
    "nhl": (("wins", "W"), ("losses", "L"), ("otLosses", "OTL"), ("points", "PTS"), ("streak", "STRK")),
    "wvb": (("wins", "W"), ("losses", "L"), ("winPercent", "PCT")),
}
COLLEGE_COLUMNS = (("conference", "CONF"), ("overall", "OVERALL"), ("streak", "STRK"))
logger = logging.getLogger(__name__)


class FeedUnavailable(Exception):
    pass


def numeric_id(value) -> str:
    value = str(value) if type(value) is int else value
    return value if isinstance(value, str) and re.fullmatch(r"[0-9]{1,20}", value) else ""


def _feed(url: str, *, ttl: int, **params) -> dict | None:
    def fetch():
        response = requests.get(url, params=params or None, timeout=5)
        if response.status_code == 404:
            return None
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError("ESPN returned an invalid document")
        return data

    try:
        return snapshots.get(("explore", url, tuple(sorted(params.items()))), fetch, ttl, max_stale=7200).data
    except (requests.RequestException, ValueError) as exc:
        logger.warning("ESPN Explore feed unavailable at %s (%s)", url, type(exc).__name__)
        raise FeedUnavailable from exc


def _sport_path(sport: ExploreSport) -> str:
    return ESPN_TEAMS_URLS[sport].split("/sports/", 1)[1].removesuffix("/teams")


def _image(value) -> str:
    if not isinstance(value, str):
        return ""
    try:
        parsed = urlsplit(value)
        return value if parsed.scheme == "https" and parsed.netloc in {"a.espncdn.com", "a1.espncdn.com", "a2.espncdn.com", "a3.espncdn.com"} else ""
    except ValueError:
        return ""


def _team(team: dict) -> dict:
    logo = next((item.get("href") for item in team.get("logos") or [] if item.get("href")), "")
    return {
        "id": numeric_id(team.get("id")),
        "name": team.get("displayName") or team.get("shortDisplayName") or team.get("name") or "",
        "short_name": team.get("shortDisplayName") or team.get("abbreviation") or "",
        "logo": _image(team.get("logo") or logo),
        "record": team.get("recordSummary") or "",
        "standing": team.get("standingSummary") or "",
    }


def _listed_player(athlete: dict) -> dict:
    position = athlete.get("position") or {}
    experience = athlete.get("experience") or {}
    return {
        "id": numeric_id(athlete.get("id")),
        "name": athlete.get("displayName") or athlete.get("fullName") or "",
        "position": position.get("displayName") or position.get("name") or position.get("abbreviation") or "",
        "position_short": position.get("abbreviation") or "",
        "jersey": athlete.get("displayJersey") or athlete.get("jersey") or "",
        "height": athlete.get("displayHeight") or "",
        "weight": athlete.get("displayWeight") or "",
        "experience": athlete.get("displayExperience") or experience.get("displayValue") or experience.get("abbreviation") or "",
        "headshot": _image((athlete.get("headshot") or {}).get("href")),
    }


def _roster_groups(athletes: list | dict) -> list[dict]:
    if isinstance(athletes, dict):
        athletes = [{"position": name, "items": items} for name, items in athletes.items() if isinstance(items, list)]
    groups = []
    ungrouped = []
    for entry in athletes:
        if isinstance(entry.get("items"), list):
            players = [_listed_player(item.get("athlete") or item) for item in entry["items"]]
            if any(player["name"] for player in players):
                name = entry.get("position") or entry.get("name") or "Roster"
                groups.append({"name": name[:1].upper() + name[1:], "players": [p for p in players if p["name"]]})
        else:
            player = _listed_player(entry.get("athlete") or entry)
            if player["name"]:
                ungrouped.append(player)
    if ungrouped:
        groups.append({"name": "Roster", "players": ungrouped})
    return groups


def _score(side: dict) -> str:
    score = side.get("score")
    if isinstance(score, dict):
        score = score.get("displayValue", score.get("value"))
    return str(score) if score is not None else ""


def _event_time(value) -> datetime | None:
    try:
        return datetime.fromisoformat(value).astimezone(TZ) if value else None
    except (TypeError, ValueError):
        return None


def _schedule_start(event: dict, competition: dict) -> datetime | None:
    return _event_time(competition.get("startDate") or competition.get("date") or event.get("date"))


def get_scheduled_event(sport: ExploreSport, team_id: str, event_id: str, game_date: date) -> dict | None:
    data = _feed(f"{ESPN_TEAMS_URLS[sport]}/{team_id}/schedule", ttl=180) or {}
    for event in data.get("events") or []:
        if numeric_id(event.get("id")) != event_id:
            continue
        competition = next(iter(event.get("competitions") or []), {})
        start = _schedule_start(event, competition)
        if start and start.date() == game_date:
            return event
    return None


def _event(sport: ExploreSport, team_id: str, event: dict) -> dict | None:
    event_id = numeric_id(event.get("id"))
    competition = next(iter(event.get("competitions") or []), {})
    sides = competition.get("competitors") or []
    own = next((side for side in sides if numeric_id((side.get("team") or {}).get("id")) == team_id), {})
    opponent = next((side for side in sides if side is not own and (side.get("team") or {}).get("id")), {})
    if not own or not opponent:
        return None
    status = (competition.get("status") or event.get("status") or {}).get("type") or {}
    start = _schedule_start(event, competition)
    complete = status.get("completed") is True and str(status.get("name")).startswith("STATUS_FINAL")
    own_score, opponent_score = _score(own), _score(opponent)
    result = ""
    if complete and own_score and opponent_score:
        outcome = "W" if own.get("winner") is True else "L" if opponent.get("winner") is True else "T" if own_score == opponent_score else ""
        result = " ".join(filter(None, (outcome, f"{own_score}–{opponent_score}")))
    note = next((row.get("headline") for row in competition.get("notes") or [] if row.get("headline")), "")
    return {
        "id": event_id,
        "date": start.strftime("%a, %b %-d") if start else "Date TBD",
        "time": start.strftime("%-I:%M %p ET") if start and competition.get("timeValid") is not False else "",
        "sort": start.timestamp() if start else float("inf"),
        "opponent": _team(opponent["team"]),
        "location": "vs" if competition.get("neutralSite") or own.get("homeAway") == "home" else "at",
        "status": result or status.get("shortDetail") or status.get("description") or "",
        "show_time": status.get("state") == "pre" and status.get("name") == "STATUS_SCHEDULED",
        "past": status.get("state") == "post",
        "note": note,
        "game_url": "/ui?" + urlencode({
            "sport": sport, "game": event_id, "date": start.date().isoformat(), "team": team_id,
        }) if event_id and start else "",
    }


def get_team(sport: ExploreSport, team_id: str, view: str) -> dict | None:
    base = f"{ESPN_TEAMS_URLS[sport]}/{team_id}"
    try:
        data = _feed(f"{base}/{view}", ttl=180 if view == "schedule" else 1200)
    except FeedUnavailable:
        data = None
    identity = (data or {}).get("team") or {}
    if not _team(identity)["name"]:
        identity = (_feed(base, ttl=1800) or {}).get("team") or {}
    team = _team(identity)
    if not team["name"] or team["id"] != team_id:
        return None

    data = data or {}
    season = data.get("season") or {}
    if view == "roster":
        return {"team": team, "season": season.get("displayName"), "groups": _roster_groups(data.get("athletes") or [])}

    events = [row for event in data.get("events") or [] if (row := _event(sport, team_id, event))]
    events.sort(key=lambda event: event["sort"])
    return {
        "team": team, "season": season.get("displayName"),
        "upcoming": [event for event in events if not event["past"]],
        "results": [event for event in reversed(events) if event["past"]],
    }


def get_player(sport: ExploreSport, player_id: str, team_id: str = "") -> dict | None:
    path = _sport_path(sport)
    url = f"https://site.web.api.espn.com/apis/common/v3/sports/{path}/athletes/{player_id}"
    try:
        athlete = (_feed(url, ttl=900) or {}).get("athlete") or {}
    except FeedUnavailable as exc:
        athlete = {}
        unavailable = exc
    else:
        unavailable = None
    team = _team(athlete.get("team") or {})
    if not team["id"] and team_id:
        try:
            roster = get_team(sport, team_id, "roster")
        except FeedUnavailable:
            roster = None
        if roster:
            entry = next((
                player for group in roster["groups"] for player in group["players"] if player["id"] == player_id
            ), None)
            if entry:
                team = roster["team"]
                if not _listed_player(athlete)["name"]:
                    return {**entry, "team": team, "stats": [], "stats_title": ""}
    if numeric_id(athlete.get("id")) != player_id:
        if unavailable:
            raise unavailable
        return None
    profile = _listed_player(athlete)
    if not profile["name"]:
        return None
    stats = athlete.get("statsSummary") or {}
    return {
        **profile, "team": team, "stats_title": stats.get("displayName") or "Season stats",
        "stats": [
            {"name": stat.get("name"), "label": stat.get("shortDisplayName") or stat.get("displayName"),
             "value": stat["displayValue"]}
            for stat in stats.get("statistics") or []
            if stat.get("displayValue") is not None and (stat.get("shortDisplayName") or stat.get("displayName"))
        ],
    }


def get_player_log(sport: ExploreSport, player: dict) -> tuple[list[str], list[dict]]:
    path = _sport_path(sport)
    url = f"https://site.web.api.espn.com/apis/common/v3/sports/{path}/athletes/{player['id']}/gamelog"
    payload = _feed(url, ttl=600) or {}
    labels = payload.get("labels") or []
    names = payload.get("names") or []
    highlights = {stat["name"] for stat in player["stats"]}
    columns = [index for index, name in enumerate(names[:len(labels)]) if name in highlights]
    columns = columns[:6] or list(range(min(len(labels), 6)))
    if not columns:
        return [], []
    events = payload.get("events")
    if not isinstance(events, dict):
        return [], []

    rows = {}
    for season in payload.get("seasonTypes") or []:
        for category in season.get("categories") or []:
            for line in category.get("events") or []:
                event_id = numeric_id(line.get("eventId"))
                event = events.get(event_id) or {}
                date = _event_time(event.get("gameDate"))
                values = line.get("stats") or []
                if not event_id or not date or not values:
                    continue
                rows.setdefault(event_id, {
                    "date": date,
                    "opponent": _team(event.get("opponent") or {}),
                    "location": event.get("atVs") or "",
                    "result": " ".join(filter(None, (event.get("gameResult"), event.get("score")))),
                    "values": [values[index] if index < len(values) and values[index] is not None else "—"
                               for index in columns],
                })
    recent = sorted(rows.values(), key=lambda row: row["date"], reverse=True)[:10]
    return [labels[index] for index in columns], recent


def get_standings(sport: ExploreSport, division: str) -> dict:
    group_key = FOOTBALL_GROUPS[division] if sport == "cfb" else 50 if sport == "cbb" else None
    query = {"group": group_key} if group_key else {}
    url = f"https://site.api.espn.com/apis/v2/sports/{_sport_path(sport)}/standings"
    payload = _feed(url, ttl=300, **query) or {}
    columns = STANDINGS_COLUMNS.get(sport, COLLEGE_COLUMNS)
    groups = []

    def visit(node):
        entries = (node.get("standings") or {}).get("entries") or []
        rows = []
        for entry in entries:
            team = _team(entry.get("team") or {})
            if not team["id"] or not team["name"]:
                continue
            stats = {}
            for stat in entry.get("stats") or []:
                name = stat.get("name") or ""
                stat_type = stat.get("type") or name.lower()
                value = stat.get("displayValue", stat.get("value"))
                if stat_type == "vsconf":
                    stats["conference"] = value
                elif stat_type in {name.lower(), "total"}:
                    stats.setdefault(name, value)
            if not stats.get("overall") and stats.get("wins") is not None and stats.get("losses") is not None:
                stats["overall"] = f"{stats['wins']}–{stats['losses']}"
            rows.append({"team": team, "values": [stats.get(key) for key, _ in columns]})
        if rows:
            groups.append({"id": str(node.get("id") or len(groups)), "name": node.get("name") or LEAGUES[sport], "rows": rows})
        for child in node.get("children") or []:
            visit(child)

    visit(payload)
    season = payload.get("season") or {}
    return {"groups": groups, "columns": [label for _, label in columns],
            "season": season.get("displayName") or season.get("year")}
