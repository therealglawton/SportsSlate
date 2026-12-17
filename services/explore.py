import logging
import re
from datetime import date, datetime
from typing import Literal
from urllib.parse import urlencode, urlsplit

import requests

from services.feed_text import feed_json

from services.espn import ESPN_TEAMS_URLS
from services.snapshots import SnapshotCache
from utils.dates import TZ


ExploreSport = Literal["nfl", "cfb", "nba", "cbb", "mlb", "nhl", "mch", "wvb"]
PlayerSport = Literal[ExploreSport, "pga"]
LEAGUES = {
    "nfl": "NFL", "cfb": "College Football", "nba": "NBA", "cbb": "Men’s College Basketball",
    "mlb": "MLB", "nhl": "NHL", "mch": "Men’s College Hockey", "wvb": "Women’s College Volleyball",
    "pga": "PGA Tour",
}
FOOTBALL_DIVISIONS = {"fbs": "FBS", "fcs": "FCS", "d2": "Division II", "d3": "Division III"}
FOOTBALL_GROUPS = {"fbs": 80, "fcs": 81, "d2": 57, "d3": 58}
STANDINGS_COLUMNS = {
    "nfl": (("wins", "W"), ("losses", "L"), ("ties", "T"), ("winPercent", "PCT"), ("streak", "STRK")),
    "nba": (("wins", "W"), ("losses", "L"), ("winPercent", "PCT"), ("gamesBehind", "GB"), ("streak", "STRK")),
    "mlb": (("wins", "W"), ("losses", "L"), ("winPercent", "PCT"), ("divisionGamesBehind", "GB"), ("streak", "STRK")),
    "nhl": (("wins", "W"), ("losses", "L"), ("otLosses", "OTL"), ("points", "PTS"), ("streak", "STRK")),
}
COLLEGE_COLUMNS = (("conference", "CONF"), ("overall", "OVERALL"), ("streak", "STRK"))
PRO_CONFERENCES = {
    "American League": ("al", "American League"),
    "National League": ("nl", "National League"),
    "American Football Conference": ("afc", "AFC"),
    "National Football Conference": ("nfc", "NFC"),
    "Eastern Conference": ("east", "Eastern Conference"),
    "Western Conference": ("west", "Western Conference"),
}
WILD_CARD_FIRST_SEED = {"mlb": 4, "nfl": 5}
WILD_CARD_SPOTS = 3
logger = logging.getLogger(__name__)


class FeedUnavailable(Exception):
    pass


def numeric_id(value) -> str:
    value = str(value) if type(value) is int else value
    return value if isinstance(value, str) and re.fullmatch(r"[0-9]{1,20}", value) else ""


# Profile scans must not evict live scoreboard data or contend for its refresh locks.
snapshots = SnapshotCache(capacity=32, max_bytes=16 * 1024 * 1024, name="explore")


def _feed(url: str, *, ttl: int, **params) -> dict | None:
    def fetch():
        response = requests.get(url, params=params or None, timeout=5)
        if response.status_code == 404:
            return None
        response.raise_for_status()
        data = feed_json(response)
        if not isinstance(data, dict):
            raise ValueError("ESPN returned an invalid document")
        return data

    try:
        category = "players" if "/athletes/" in url else "teams" if "/teams/" in url else "standings"
        return snapshots.get((category, url, tuple(sorted(params.items()))), fetch, ttl, max_stale=7200).data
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


# ESPN's team response also contains fields intended for individual players.
_BASKETBALL_TEAM_STATS = {
    "Scoring and shooting": (
        ("offensive", ("avgPoints", "fieldGoalPct", "threePointFieldGoalPct", "freeThrowPct")),
    ),
    "Rebounding and ball movement": (
        ("general", ("avgRebounds",)),
        ("offensive", ("avgAssists", "avgTurnovers")),
    ),
    "Defense": (("defensive", ("avgSteals", "avgBlocks")),),
}
_FOOTBALL_TEAM_STATS = {
    "Offense": (
        ("scoring", ("totalPointsPerGame",)),
        ("passing", ("passingYardsPerGame", "completionPct", "passingTouchdowns")),
        ("rushing", ("rushingYardsPerGame", "yardsPerRushAttempt", "rushingTouchdowns")),
    ),
    "Defense and turnovers": (
        ("defensive", ("sacks", "tacklesForLoss")),
        ("defensiveInterceptions", ("interceptions",)),
        ("miscellaneous", ("turnOverDifferential",)),
    ),
    "Special teams": (("kicking", ("fieldGoalsMade", "fieldGoalPct")),),
}
_HOCKEY_TEAM_STATS = {
    "Offense": (("offensive", ("goals", "shotsTotal", "powerPlayGoals", "faceoffPercent")),),
    "Defense and goaltending": (("defensive", ("avgGoalsAgainst", "savePct")),),
}
_TEAM_STATS = {
    "cbb": _BASKETBALL_TEAM_STATS,
    "nba": _BASKETBALL_TEAM_STATS,
    "cfb": _FOOTBALL_TEAM_STATS,
    "nfl": _FOOTBALL_TEAM_STATS,
    "nhl": _HOCKEY_TEAM_STATS,
    "mch": _HOCKEY_TEAM_STATS,
    "mlb": {
        "Batting": (("batting", ("runs", "homeRuns", "avg", "onBasePct", "slugAvg", "OPS", "stolenBases")),),
        "Pitching": (("pitching", ("ERA", "WHIP", "strikeouts", "saves")),),
        "Fielding": (("fielding", ("fieldingPct", "errors")),),
    },
}


def _team_stat_groups(sport: ExploreSport, data: dict) -> list[dict]:
    categories = ((data.get("results") or {}).get("stats") or {}).get("categories") or []
    stats_by_category = {
        category.get("name"): {stat.get("name"): stat for stat in category.get("stats") or []}
        for category in categories
    }
    groups = []
    for name, selections in _TEAM_STATS.get(sport, {}).items():
        items = []
        for category, keys in selections:
            stats = stats_by_category.get(category, {})
            for key in keys:
                stat = stats.get(key, {})
                label = stat.get("displayName") or stat.get("shortDisplayName")
                value = stat.get("displayValue")
                if not label or value in (None, "", "--", "—"):
                    continue
                if sport in ("cbb", "nba") and key.endswith("Pct"):
                    value = f"{str(value).rstrip('%')}%"
                items.append({"label": label, "value": value, "description": stat.get("description")})
        if items:
            groups.append({"name": name, "items": items})
    return groups


def _schedule_stat_groups(sport: ExploreSport, team_id: str, schedule: dict) -> list[dict]:
    scores = {}
    for event in schedule.get("events") or []:
        game = _event(sport, team_id, event)
        if game and game["id"] and game["past"]:
            match = re.fullmatch(r"(?:[WLT] )?(\d+)–(\d+)", game["status"])
            if match:
                scores[game["id"]] = tuple(map(int, match.groups()))
    if not scores:
        return []
    games = len(scores)
    unit = {"wvb": "Sets", "mch": "Goals", "nhl": "Goals", "mlb": "Runs"}.get(sport, "Points")
    per_game = "match" if sport == "wvb" else "game"
    return [{"name": "Completed matches" if sport == "wvb" else "Completed games", "items": [
        {"label": "Matches played" if sport == "wvb" else "Games played", "value": games},
        {"label": f"{unit} for per {per_game}", "value": f"{sum(own for own, _ in scores.values()) / games:.1f}"},
        {"label": f"{unit} against per {per_game}", "value": f"{sum(opp for _, opp in scores.values()) / games:.1f}"},
    ]}]


def get_team(sport: ExploreSport, team_id: str, view: str) -> dict | None:
    base = f"{ESPN_TEAMS_URLS[sport]}/{team_id}"
    resource = "statistics" if view == "stats" else view
    params = {"seasontype": 2} if sport == "mlb" and view == "stats" else {}
    try:
        data = _feed(f"{base}/{resource}", ttl=180 if view == "schedule" else 1200, **params)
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
    if view == "stats":
        groups = _team_stat_groups(sport, data)
        if groups:
            season = data.get("requestedSeason") or season
            return {"team": team, "season": season.get("displayName"), "season_type": season.get("name"),
                    "stat_groups": groups}
        try:
            schedule = _feed(f"{base}/schedule", ttl=180) or {}
        except FeedUnavailable:
            schedule = {}
        return {"team": team, "season": (schedule.get("season") or {}).get("displayName"),
                "stat_groups": _schedule_stat_groups(sport, team_id, schedule), "schedule_stats": True}

    events = [row for event in data.get("events") or [] if (row := _event(sport, team_id, event))]
    events.sort(key=lambda event: event["sort"])
    return {
        "team": team, "season": season.get("displayName"),
        "upcoming": [event for event in events if not event["past"]],
        "results": [event for event in reversed(events) if event["past"]],
    }


def get_player(sport: PlayerSport, player_id: str, team_id: str = "") -> dict | None:
    path = "golf/pga" if sport == "pga" else _sport_path(sport)
    if sport == "mch":
        url = f"https://sports.core.api.espn.com/v2/sports/hockey/leagues/mens-college-hockey/athletes/{player_id}"
    else:
        url = f"https://site.web.api.espn.com/apis/common/v3/sports/{path}/athletes/{player_id}"
    try:
        payload = _feed(url, ttl=900) or {}
        athlete = payload if sport == "mch" else payload.get("athlete") or {}
    except FeedUnavailable as exc:
        athlete = {}
        unavailable = exc
    else:
        unavailable = None
    team = _team(athlete.get("team") or {})
    if sport == "mch" and not team["id"] and numeric_id(athlete.get("id")) == player_id:
        team_ref = (athlete.get("team") or {}).get("$ref") or ""
        match = re.search(r"/teams/([0-9]{1,20})(?:\?|$)", team_ref)
        if match:
            try:
                team = _team((_feed(f"{ESPN_TEAMS_URLS[sport]}/{match[1]}", ttl=1800) or {}).get("team") or {})
            except FeedUnavailable:
                pass
            if not team["id"]:
                team["id"] = match[1]
    if sport != "pga" and not team["id"] and team_id:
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
    if sport == "pga":
        flag = athlete.get("flag") or {}
        return {
            **profile,
            "team": team,
            "country": athlete.get("citizenship") or flag.get("alt"),
            "flag": _image(flag.get("href")),
            "turned_pro": athlete.get("turnedPro"),
            "hand": (athlete.get("hand") or {}).get("displayValue"),
            "stats": [],
            "stats_title": "",
        }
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


def get_golfer_activity(player_id: str) -> tuple[str, list[dict], list[dict]]:
    url = f"https://site.web.api.espn.com/apis/common/v3/sports/golf/pga/athletes/{player_id}/overview"
    overview = _feed(url, ttl=600) or {}
    summary = overview.get("statistics") or {}
    splits = summary.get("splits") or []
    tour = next((split for split in splits if split.get("displayName") == "PGA Tour"), {})
    labels = summary.get("displayNames") or summary.get("labels") or []
    stats = [{"label": label, "value": value} for label, value in zip(labels, tour.get("stats") or [])
             if label and value not in (None, "", "--")]

    rows = {}
    for group in overview.get("recentTournaments") or []:
        if group.get("slug") != "pga":
            continue
        for event in group.get("eventsStats") or []:
            event_id = numeric_id(event.get("id"))
            played_on = _event_time(event.get("endDate") or event.get("date"))
            competition = (event.get("competitions") or [{}])[0]
            entry = (competition.get("competitors") or [{}])[0]
            status = entry.get("status") or {}
            if not event_id or not played_on or (status.get("type") or {}).get("state") != "post":
                continue
            score = entry.get("score") or {}
            payout = next((stat.get("displayValue") for stat in entry.get("stats") or []
                           if stat.get("name") == "amount"), None)
            position = (status.get("position") or {}).get("displayName")
            if status.get("displayValue") in {"CUT", "WD", "DQ", "DNS"}:
                position = status["displayValue"]
            rows[event_id] = {
                "date": played_on, "name": event.get("shortName") or event.get("name"),
                "position": position, "to_par": score.get("displayValue"), "strokes": score.get("value"),
                "payout": payout if payout not in ("--", "-") else None,
            }
    return summary.get("displayName") or "Season stats", stats, sorted(
        rows.values(), key=lambda row: row["date"], reverse=True,
    )[:10]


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


def _record_percentage(record) -> float | None:
    match = re.fullmatch(r"(\d+)[–-](\d+)(?:[–-](\d+))?", str(record))
    if not match:
        return None
    wins, losses, ties = (int(value or 0) for value in match.groups())
    games = wins + losses + ties
    return (wins + ties / 2) / games if games else 0


def _standing_number(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _standing_sort_value(key: str, stats: dict):
    value = stats.get(key)
    if key in ("conference", "overall"):
        return _record_percentage(value)
    if key == "streak":
        streak = re.fullmatch(r"([WLT])(\d+)", str(value).upper())
        if streak:
            return int(streak[2]) * {"W": 1, "L": -1, "T": 0}[streak[1]]
        return None
    if key in ("gamesBehind", "divisionGamesBehind") and value in ("-", "—"):
        return 0
    if key == "winPercent" and stats.get("wins") is not None and stats.get("losses") is not None:
        wins, losses, ties = (_standing_number(stats.get(name)) for name in ("wins", "losses", "ties"))
        if wins is not None and losses is not None:
            ties = ties or 0
            games = wins + losses + ties
            return (wins + ties / 2) / games if games else 0
    return _standing_number(value)


def _standing_rank(sport: ExploreSport, stats: dict, primary: str) -> tuple:
    def descending(key):
        value = _standing_sort_value(key, stats)
        return float("inf") if value is None else -value

    rank = descending(primary)
    if sport == "nhl":
        games_played = _standing_number(stats.get("gamesPlayed"))
        return (rank, games_played if games_played is not None else float("inf"),
                descending("regWins"), descending("rotWins"), descending("wins"))
    if primary == "conference":
        return rank, descending("overall")
    return (rank,)


def _wild_card_tables(sport: ExploreSport, groups: list[dict]) -> tuple[list[dict], list[str]]:
    first_seed = WILD_CARD_FIRST_SEED[sport]
    cutoff_seed = first_seed + WILD_CARD_SPOTS - 1
    by_conference = {}
    for group in groups:
        conference = group.get("conference")
        if not conference:
            continue
        table = by_conference.setdefault(conference["key"], {
            "id": conference["id"], "name": conference["label"], "conference": conference, "teams": {},
        })
        for row in group["rows"]:
            if row["seed"] is not None:
                table["teams"].setdefault(row["seed"], []).append({**row, "division": group["name"]})

    tables = []
    for table in by_conference.values():
        teams = table.pop("teams")
        if any(len(rows) != 1 for rows in teams.values()) or not all(
            seed in teams for seed in range(first_seed, cutoff_seed + 1)
        ):
            continue
        rows = []
        cutoff_wins, cutoff_losses = teams[cutoff_seed][0]["sort_values"][:2]
        leaders = []
        for seed, (row,) in sorted(teams.items()):
            if seed < first_seed:
                leader_columns = 3 if sport == "mlb" else 4
                leaders.append({
                    "team": row["team"], "division": row["division"], "seed": seed,
                    "values": row["values"][:leader_columns],
                })
                continue
            wild_card_rank = seed - first_seed + 1
            if sport == "mlb":
                # Baseball's wild-card gap is measured from the last qualifying team.
                wins, losses = row["sort_values"][:2]
                gap = None
                gap_label = None
                if None not in (cutoff_wins, cutoff_losses, wins, losses):
                    gap = (cutoff_wins - wins + losses - cutoff_losses) / 2
                    gap_label = f"+{-gap:g}" if gap < 0 else f"{gap:g}" if gap > 0 else "-"
                values, sort_values = row["values"][:3], row["sort_values"][:3]
                values.append(gap_label)
                sort_values.append(gap)
            else:
                values, sort_values = row["values"][:4], row["sort_values"][:4]
            rows.append({
                "team": row["team"], "values": [wild_card_rank, *values], "sort_values": [wild_card_rank, *sort_values],
                "in_wild_card": seed <= cutoff_seed,
            })
        tables.append({**table, "leaders": leaders, "rows": rows})
    columns = ["WC", "W", "L", "PCT", "WC GB"] if sport == "mlb" else ["WC", "W", "L", "T", "PCT"]
    return tables, columns


def get_standings(sport: ExploreSport, division: str, *, wild_card: bool = False) -> dict:
    group_key = FOOTBALL_GROUPS[division] if sport == "cfb" else 50 if sport == "cbb" else None
    query = {"group": group_key} if group_key else {}
    if sport in STANDINGS_COLUMNS:
        query["level"] = 3
    url = f"https://site.api.espn.com/apis/v2/sports/{_sport_path(sport)}/standings"
    payload = _feed(url, ttl=300, **query) or {}
    columns = STANDINGS_COLUMNS.get(sport, COLLEGE_COLUMNS)
    primary = "points" if sport == "nhl" else "winPercent" if sport in STANDINGS_COLUMNS else "conference"
    groups = []
    table_seasons = set()

    def visit(node, conference=None):
        standings = node.get("standings") or {}
        entries = standings.get("entries") or []
        rows = []
        group_id = str(node.get("id") or len(groups))
        group_name = node.get("name") or LEAGUES[sport]
        if sport in STANDINGS_COLUMNS and group_name in PRO_CONFERENCES and node.get("children"):
            key, label = PRO_CONFERENCES[group_name]
            conference = {"id": group_id, "key": key, "label": label}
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
            if sport == "mlb" and "divisionGamesBehind" not in stats:
                stats["divisionGamesBehind"] = stats.get("gamesBehind")
            row = {
                "team": team, "values": [stats.get(key) for key, _ in columns],
                "sort_values": [_standing_sort_value(key, stats) for key, _ in columns],
                "rank": _standing_rank(sport, stats, primary),
            }
            if wild_card:
                seed = _standing_number(stats.get("playoffSeed"))
                row["seed"] = int(seed) if seed is not None and seed > 0 and seed.is_integer() else None
            rows.append(row)
        if rows:
            rows.sort(key=lambda row: row.pop("rank"))
            if standings.get("season"):
                table_seasons.add(standings["season"])
            group = {"id": group_id, "name": group_name, "rows": rows}
            if conference:
                division_name = group_name.removeprefix(conference["label"] + " ").removesuffix(" Division")
                group.update(conference=conference, division_name=division_name,
                             division_key=division_name.lower().replace(" ", "-"))
                if sport == "nba":
                    leader_wins, leader_losses = rows[0]["sort_values"][:2]
                    for row in rows:
                        wins, losses = row["sort_values"][:2]
                        if None not in (leader_wins, leader_losses, wins, losses):
                            gap = (leader_wins - wins + losses - leader_losses) / 2
                            row["values"][3] = f"{gap:g}" if gap else "-"
                            row["sort_values"][3] = gap
            groups.append(group)
        for child in node.get("children") or []:
            visit(child, conference)

    visit(payload)
    season = payload.get("season") or {}
    if len(table_seasons) == 1:
        year = next(iter(table_seasons))
        if year != season.get("year"):
            season = next((item for item in payload.get("seasons") or [] if item.get("year") == year), {"year": year})
    season_label = season.get("displayName") or season.get("year")
    if wild_card:
        groups, labels = _wild_card_tables(sport, groups)
        return {"groups": groups, "columns": labels, "primary_column": 1,
                "primary_direction": "ascending", "season": season_label}
    return {"groups": groups, "columns": [label for _, label in columns],
            "primary_column": next(index for index, (key, _) in enumerate(columns, 1) if key == primary),
            "primary_direction": "descending", "season": season_label}
