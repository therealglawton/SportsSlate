# services/espn.py
import re
from datetime import datetime

import requests

from services.feed_text import feed_json
from fastapi import HTTPException
from utils.dates import TZ
from normalize import matchup_key
from services.volleyball import update_match
from services.pregame import is_pregame, read_pregame_odds
from services.snapshots import Snapshot, scoreboard_ttl, snapshots, validate_scoreboard

ESPN_SCOREBOARD_URLS = {
    "wvb": "https://site.api.espn.com/apis/site/v2/sports/volleyball/womens-college-volleyball/scoreboard",
    "cbb": "https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/scoreboard",
    "nba": "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard",
    "nhl": "https://site.api.espn.com/apis/site/v2/sports/hockey/nhl/scoreboard",
    "mch": "https://site.api.espn.com/apis/site/v2/sports/hockey/mens-college-hockey/scoreboard",
    "cfb": "https://site.api.espn.com/apis/site/v2/sports/football/college-football/scoreboard",
    "nfl": "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard",
}
ESPN_TEAMS_URLS = {
    sport: url.removesuffix("/scoreboard") + "/teams"
    for sport, url in ESPN_SCOREBOARD_URLS.items()
}
ESPN_TEAMS_URLS["mlb"] = "https://site.api.espn.com/apis/site/v2/sports/baseball/mlb/teams"
VOLLEYBALL_GROUPS_URL = (
    "https://sports.core.api.espn.com/v2/sports/volleyball/leagues/womens-college-volleyball"
    "/seasons/{season}/types/2/groups/{group_id}/teams"
)
NCAA_VOLLEYBALL_TOURNAMENT = re.compile(
    r"\bNCAA\s+(?:.*?\bVolleyball\s+)?(?:Championship|Tournament)\b",
    re.IGNORECASE,
)

def _scoreboard_url_for_sport(sport: str) -> str:
    return ESPN_SCOREBOARD_URLS.get(sport, ESPN_SCOREBOARD_URLS["cbb"])

def _kickoff(event: dict):
    competition = (event.get("competitions") or [{}])[0]
    return competition.get("startDate") or competition.get("date") or event.get("date")


def _eastern_kickoff_day(event: dict) -> str | None:
    try:
        kickoff = datetime.fromisoformat(_kickoff(event))
    except (TypeError, ValueError):
        return None
    if kickoff.tzinfo is not None:
        kickoff = kickoff.astimezone(TZ)
    return kickoff.strftime("%Y%m%d")


def fetch_scoreboard(date_espn: str, sport: str = "cbb", *, fbs_only: bool = False) -> dict:
    url = _scoreboard_url_for_sport(sport)
    params = {"dates": date_espn, "limit": 500}
    if sport == "cbb":
        # ESPN group 50 is Men\'s D-I basketball; keep this for CBB only.
        params["groups"] = 50
    elif sport == "cfb":
        # Group 80 is FBS. Group 99 also includes FCS, D-II and D-III.
        params["groups"] = 80 if fbs_only else 99
    data = request_scoreboard(url, params)
    # Month queries only supply upcoming games. Fetching every completed
    # tournament rally log here blocks Favorites and Live Now on past matches.
    if sport == "wvb" and len(date_espn) == 8:
        for event in data["events"]:
            comp = (event.get("competitions") or [{}])[0]
            state = ((comp.get("status") or {}).get("type") or {}).get("state")
            if state in ("in", "post") and any(
                NCAA_VOLLEYBALL_TOURNAMENT.search(note.get("headline") or "")
                for note in comp.get("notes") or [] if isinstance(note, dict)
            ):
                update_match(event, _eastern_kickoff_day(event) or date_espn)
    # ESPN can return the entire bowl season for a single requested date.
    if sport == "cfb" and re.fullmatch(r"\d{8}", date_espn):
        events = [event for event in data["events"] if _eastern_kickoff_day(event) == date_espn]
        return {**data, "events": events}
    return data


def request_scoreboard(url: str, params: dict) -> dict:
    try:
        r = requests.get(url, params=params, timeout=8)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"ESPN request failed: {type(e).__name__}: {e}")

    if r.status_code != 200:
        raise HTTPException(
            status_code=500,
            detail={"source": "espn", "requested_url": r.url, "status_code": r.status_code, "body_preview": r.text[:800]},
        )
    try:
        return validate_scoreboard(feed_json(r))
    except requests.exceptions.JSONDecodeError as exc:
        raise HTTPException(status_code=502, detail="ESPN returned an invalid scoreboard.") from exc


def get_scoreboard_snapshot(date_espn: str, sport: str = "cbb", *, fbs_only: bool = False) -> Snapshot:
    ttl = scoreboard_ttl(date_espn)
    options = {"fbs_only": True} if sport == "cfb" and fbs_only else {}
    key = ("scoreboard", sport, date_espn)
    return snapshots.get(
        (*key, "fbs") if options else key,
        lambda: fetch_scoreboard(date_espn, sport, **options),
        ttl,
        max_stale=max(900, ttl * 4),
    )


def get_team_directory_snapshot(sport: str) -> Snapshot:
    def fetch() -> list[dict]:
        response = requests.get(ESPN_TEAMS_URLS[sport], params={"limit": 1000}, timeout=5)
        response.raise_for_status()
        payload = feed_json(response)
        rows = payload["sports"][0]["leagues"][0]["teams"]
        teams = {}
        for row in rows:
            team = row["team"]
            team_id = str(team.get("id", ""))
            label = team.get("displayName") or team.get("shortDisplayName")
            if not re.fullmatch(r"[0-9]{1,20}", team_id) or not isinstance(label, str) or team.get("isActive") is False:
                continue
            teams[team_id] = {
                "sport": sport, "team_id": team_id, "label": label[:120],
                "aliases": [team.get(key) for key in ("shortDisplayName", "location", "name", "abbreviation")],
                "logo": team.get("logo") or next((logo.get("href") for logo in team.get("logos") or [] if logo.get("href")), ""),
            }
        if not teams:
            raise ValueError("ESPN returned an empty team directory")
        return list(teams.values())

    return snapshots.get(("team-directory", sport), fetch, 86400, max_stale=604800)


def get_volleyball_conference_teams(season: int, group_id: str) -> frozenset[str]:
    def fetch() -> frozenset[str]:
        response = requests.get(
            VOLLEYBALL_GROUPS_URL.format(season=season, group_id=group_id),
            params={"limit": 100},
            timeout=5,
        )
        response.raise_for_status()
        payload = feed_json(response)
        items = payload.get("items") if isinstance(payload, dict) else None
        if not isinstance(items, list) or not items or payload.get("count") != len(items):
            raise ValueError("Incomplete ESPN volleyball conference roster")
        team_ids = {
            match[1] for item in items if isinstance(item, dict)
            if (match := re.search(r"/teams/(\d+)(?:\?|$)", str(item.get("$ref", ""))))
        }
        if len(team_ids) != len(items):
            raise ValueError("Invalid ESPN volleyball conference roster")
        return frozenset(team_ids)

    return snapshots.get(("wvb-conference", season, group_id), fetch, 86400, max_stale=604800).data

def _extract_conference(team: dict) -> dict:
    """
    Best-effort conference extraction from ESPN scoreboard team payload.
    Returns consistent shape even when fields are missing.
    """
    if not isinstance(team, dict):
        return {"id": "", "name": "", "short": ""}

    # Common case: conferenceId is present
    conf_id = team.get("conferenceId")

    # Sometimes there’s a richer conference object (varies by endpoint/payload)
    conf_obj = team.get("conference") or {}
    if not conf_id and isinstance(conf_obj, dict):
        conf_id = conf_obj.get("id") or conf_obj.get("groupId")

    name = ""
    short = ""
    if isinstance(conf_obj, dict):
        # These keys can vary; take best available
        name = conf_obj.get("name") or conf_obj.get("displayName") or conf_obj.get("shortDisplayName") or ""
        short = conf_obj.get("shortName") or conf_obj.get("abbreviation") or ""

    return {
        "id": str(conf_id) if conf_id else "",
        "name": name or "",
        "short": short or "",
    }

def _football_text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""

def _football_situation(situation: dict, teams: dict[str, tuple[str, str]], status: dict) -> dict:
    full_down = _football_text(situation.get("downDistanceText"))
    down_text, _, spot_in_down = full_down.partition(" at ")
    down_distance = _football_text(situation.get("shortDownDistanceText")) or down_text
    down = situation.get("down")
    distance = situation.get("distance")
    if not down_distance and isinstance(down, int) and 1 <= down <= 4 and isinstance(distance, int) and distance > 0:
        down_distance = f"{('1st', '2nd', '3rd', '4th')[down - 1]} & {distance}"
    if not re.match(r"^[1-4](?:st|nd|rd|th)\b", down_distance, re.I):
        down_distance = ""

    ball_position = _football_text(situation.get("possessionText")) or spot_in_down
    last_play = situation.get("lastPlay")
    last_play_text = ""
    if isinstance(last_play, dict):
        last_play_text = _football_text(last_play.get("text")) or _football_text(last_play.get("shortText"))
    else:
        last_play = {}
    play_type = _football_text((last_play.get("type") or {}).get("text")).casefold()
    possession = situation.get("possession")
    if isinstance(possession, dict):
        possession = possession.get("id")
    _, away_abbr = teams.get("away", ("", ""))
    _, home_abbr = teams.get("home", ("", ""))
    possession_side = next(
        (side for side, (team_id, _) in teams.items() if team_id and team_id == str(possession)),
        None,
    )

    # The mini-field runs from the away goal line (0%) to the home goal line (100%).
    field_percent = None
    side_and_yards = re.fullmatch(r"(.+?)\s+([0-9]{1,2})", ball_position)
    if ball_position.casefold() in ("50", "50-yard line", "midfield"):
        ball_position = "50-yard line"
        field_percent = 50
    elif side_and_yards:
        abbreviation, number = side_and_yards.groups()
        yards = int(number)
        if yards <= 50 and abbreviation.casefold() == away_abbr.casefold():
            field_percent = yards
        elif yards <= 50 and abbreviation.casefold() == home_abbr.casefold():
            field_percent = 100 - yards
    if field_percent is None and (side_and_yards or (not ball_position and (down_distance or "timeout" in play_type))):
        # ESPN's numeric yard line measures from the home goal line.
        yard_line = situation.get("yardLine")
        if isinstance(yard_line, int) and 0 < yard_line < 100:
            field_percent = 100 - yard_line
            if not ball_position:
                if yard_line == 50:
                    ball_position = "50-yard line"
                elif yard_line < 50 and home_abbr:
                    ball_position = f"{home_abbr} {yard_line}"
                elif yard_line > 50 and away_abbr:
                    ball_position = f"{away_abbr} {100 - yard_line}"

    result = {
        "possession": possession_side,
        "down_distance": down_distance,
        "ball_position": ball_position,
        "field_percent": field_percent,
        "away_abbr": away_abbr,
        "home_abbr": home_abbr,
        "last_play": last_play_text,
    }
    scoring_team = str((last_play.get("team") or {}).get("id") or "")
    scoring_side = next((side for side, (team_id, _) in teams.items() if team_id == scoring_team), None)
    period = status.get("period")
    clock = status.get("clock")
    if scoring_side is not None and isinstance(period, int) and 1 <= period <= 4:
        touchdown = "touchdown" in play_type or bool(re.search(r"\bTOUCHDOWN,", last_play_text))
        completed_try = bool(re.search(r"\b(?:kick|conversion) attempt (?:good|no good|failed)\b", last_play_text, re.I))
        if touchdown and not completed_try:
            result.update(next_action="conversion", next_team=scoring_side)
        elif (
            touchdown and completed_try
            or any(label in play_type for label in ("extra point", "two-point", "two point", "2-point"))
            or "field goal" in play_type and ("good" in play_type or last_play.get("scoringPlay") is True)
        ) and not (period in (2, 4) and clock == 0):
            result.update(next_action="receive", next_team="home" if scoring_side == "away" else "away")
    if "next_action" in result:
        result.update(possession=None, down_distance="", ball_position="", field_percent=None)
    return result

def period_scores(competition: dict) -> list[dict]:
    scores = {}
    for competitor in competition.get("competitors") or []:
        side = competitor.get("homeAway")
        if side not in ("away", "home"):
            continue
        for line in competitor.get("linescores") or []:
            if not isinstance(line, dict):
                continue
            period, value = line.get("period"), line.get("value")
            if isinstance(period, int) and isinstance(value, (int, float)):
                scores.setdefault(period, {"period": period})[side] = int(value)
    return [scores[period] for period in sorted(scores)]


def parse_games(
    scoreboard_json: dict, *, football: bool = False, volleyball: bool = False, college_hockey: bool = False,
) -> list[dict]:
    events = scoreboard_json.get("events", []) or []
    games = []

    for ev in events:
        competitions = ev.get("competitions", []) or []
        if not competitions:
            continue
        comp = competitions[0]

        home = away = None
        home_full_name = away_full_name = None
        home_score = away_score = None
        ranks = {}
        abbreviations = {}
        home_conf = {"id": "", "name": "", "short": ""}
        away_conf = {"id": "", "name": "", "short": ""}
        home_team_id = ""
        away_team_id = ""
        home_logo = ""
        away_logo = ""
        football_teams = {}

        for c in comp.get("competitors", []) or []:
            team = (c.get("team") or {})
            name = team.get("shortDisplayName") or team.get("displayName") or team.get("name")
            full_name = team.get("displayName") or name
            logo = team.get("logo") or ""
            if not logo:
                logos = team.get("logos") or []
                if isinstance(logos, list) and logos:
                    first_logo = logos[0] or {}
                    if isinstance(first_logo, dict):
                        logo = first_logo.get("href") or ""

            # team ids are useful later (mapping, logos, etc.)
            tid = team.get("id")
            tid = str(tid) if tid else ""
            side = c.get("homeAway")
            if side in ("home", "away"):
                abbreviation = _football_text(team.get("abbreviation"))
                abbreviations[side] = abbreviation
                if football:
                    football_teams[side] = (tid, abbreviation)

            score_raw = c.get("score")
            if isinstance(score_raw, dict):
                score_raw = score_raw.get("value", score_raw.get("displayValue"))
            try:
                score = int(score_raw) if score_raw not in (None, "", " ") else None
            except Exception:
                score = None

            conf = _extract_conference(team)
            rank = (c.get("curatedRank") or {}).get("current")
            if type(rank) is int and 1 <= rank <= 25:
                ranks[side] = rank

            if side == "home":
                home = name
                home_full_name = full_name
                home_team_id = tid
                home_logo = logo
                home_score = score
                home_conf = conf
            elif side == "away":
                away = name
                away_full_name = full_name
                away_team_id = tid
                away_logo = logo
                away_score = score
                away_conf = conf

        start_utc = _kickoff(ev)
        status = (comp.get("status") or {})
        stype = (status.get("type") or {})
        status_detail = stype.get("shortDetail") or ""

        # Some ESPN APIs set schedule time to midnight on unknown/hard-to-schedule slots.
        # Treat this as indefinite TBA to avoid showing 12:00 AM.
        if isinstance(start_utc, str) and start_utc.endswith("T00:00:00Z") and (not status_detail or status_detail.strip().lower() in ["tba", "scheduled"]):
            start_utc = None

        # network best-effort
        network = ""
        broadcasts = comp.get("broadcasts", [])
        if isinstance(broadcasts, list) and broadcasts:
            names = broadcasts[0].get("names", []) or []
            if names:
                network = names[0] or ""
        if not network:
            network = comp.get("broadcast") or ""
        if not network:
            geo = comp.get("geoBroadcasts", [])
            if isinstance(geo, list) and geo:
                media = (geo[0].get("media") or {})
                network = media.get("shortName") or ""

        is_tba = isinstance(status_detail, str) and status_detail.strip().lower() == "tba"

        if is_tba:
            start_utc = None
        if comp.get("timeValid") is False and stype.get("state") == "pre":
            start_utc = None

        game = {
            "event_id": ev.get("id"),

            "away": away,
            "home": home,
            "away_full_name": away_full_name,
            "home_full_name": home_full_name,
            "away_abbr": abbreviations.get("away", ""),
            "home_abbr": abbreviations.get("home", ""),
            "away_rank": ranks.get("away"),
            "home_rank": ranks.get("home"),
            "away_team_id": away_team_id,
            "home_team_id": home_team_id,
            "away_logo": away_logo,
            "home_logo": home_logo,

            # ✅ conference info added here
            "away_conf": away_conf,   # {id, name, short}
            "home_conf": home_conf,   # {id, name, short}

            "start_utc": start_utc,
            "network": network,
            "key": matchup_key(away, home),

            "status_state": stype.get("state"),          # pre/in/post
            "status_name": stype.get("name"),
            "status_detail": stype.get("shortDetail"),   # Final, 2nd Half - 12:34
            "clock": status.get("clock"),
            "period": status.get("period"),
            "away_score": away_score,
            "home_score": home_score,
        }
        event_notes = [
            note["headline"] for note in comp.get("notes") or []
            if isinstance(note, dict) and note.get("type") == "event" and isinstance(note.get("headline"), str)
            and note["headline"]
        ]
        if volleyball or event_notes:
            game["match_round"] = next(iter(event_notes), "")
        if volleyball:
            if game["status_state"] == "in":
                period = game["period"]
                game["status_detail"] = f"Set {period}" if isinstance(period, int) and period > 0 else "Live"
                game["clock"] = None
            game["period_scores"] = period_scores(comp)
            game["ncaa_tournament"] = any(
                NCAA_VOLLEYBALL_TOURNAMENT.search(note) for note in event_notes
            )
            game["season_year"] = (ev.get("season") or {}).get("year")
        elif is_pregame(stype):
            odds = read_pregame_odds(comp.get("odds") or [], comp.get("competitors") or [])
            if odds:
                game["pregame_odds"] = odds
        venue = (comp.get("venue") or {}).get("fullName") or ""
        if venue or volleyball or college_hockey:
            game["venue"] = venue
        situation = comp.get("situation")
        at_halftime = stype.get("name") == "STATUS_HALFTIME" or _football_text(status_detail).casefold() == "halftime"
        if football and stype.get("state") == "in" and isinstance(situation, dict) and situation and not at_halftime:
            game["football_live"] = _football_situation(situation, football_teams, status)
        games.append(game)

    return games

def espn_game_url(event_id: str | None, sport: str = "cbb") -> str:
    if not event_id:
        return ""
    if sport == "cfb":
        return f"https://www.espn.com/college-football/game?gameId={event_id}"
    if sport == "nfl":
        return f"https://www.espn.com/nfl/game?gameId={event_id}"
    if sport in ("nba", "nhl"):
        return f"https://www.espn.com/{sport}/game?gameId={event_id}"
    if sport == "mch":
        return f"https://www.espn.com/mens-college-hockey/game/_/gameId/{event_id}"
    if sport == "wvb":
        return "https://www.espn.com/womens-college-volleyball/scoreboard"
    return f"https://www.espn.com/mens-college-basketball/game?gameId={event_id}"

def urls_by_event_id(date_espn: str, sport: str = "cbb") -> dict[str, str]:
    data = get_scoreboard_snapshot(date_espn, sport).data
    out: dict[str, str] = {}
    for ev in (data.get("events") or []):
        event_id = ev.get("id")
        if event_id:
            sid = str(event_id)
            out[sid] = espn_game_url(sid, sport)
    return out
