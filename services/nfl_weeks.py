from datetime import date, datetime
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from services.espn import ESPN_SCOREBOARD_URLS, espn_game_url, parse_games, request_scoreboard
from services.snapshots import snapshots
from utils.dates import TZ


# ESPN's calendar boundaries are Pacific midnight, while game dates use the scoreboard's Eastern time.
NFL_CALENDAR_TZ = ZoneInfo("America/Los_Angeles")


def _date_in_zone(value: str, zone: ZoneInfo = TZ) -> date:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(zone).date()


def _feed(season: int, season_type: int, week: int) -> dict:
    return request_scoreboard(ESPN_SCOREBOARD_URLS["nfl"], {
        "dates": season, "seasontype": season_type, "week": week,
    })


def _calendar(season: int) -> list[dict]:
    def fetch() -> list[dict]:
        board = _feed(season, 2, 1)
        if not board.get("season"):
            return []
        league = next(iter(board.get("leagues") or []), {})
        weeks = []
        for phase in league.get("calendar") or []:
            phase_id = str(phase.get("value"))
            if phase_id not in {"1", "2", "3"}:
                continue
            for entry in phase.get("entries") or []:
                try:
                    weeks.append({
                        "type": int(phase_id), "number": int(entry["value"]),
                        "label": entry["label"], "phase": phase["label"],
                        "start": _date_in_zone(entry["startDate"], NFL_CALENDAR_TZ).isoformat(),
                        "end": _date_in_zone(entry["endDate"], NFL_CALENDAR_TZ).isoformat(),
                    })
                except (KeyError, TypeError, ValueError):
                    continue
        if not weeks:
            raise HTTPException(status_code=502, detail="The NFL calendar is temporarily unavailable.")
        return sorted(weeks, key=lambda week: week["start"])

    snapshot = snapshots.get(("nfl-calendar", season), fetch, ttl=3600, max_stale=86400)
    return snapshot.data


def get_nfl_week(anchor: date | None = None) -> dict:
    today = datetime.now(TZ).date().isoformat()
    selected_date = anchor or date.fromisoformat(today)
    # January through June still belong to the season that began the previous year.
    season = selected_date.year - (selected_date.month < 7)
    weeks = _calendar(season)
    if not weeks and selected_date.month >= 7 and selected_date.isoformat() >= today:
        season -= 1
        weeks = _calendar(season)
    if not weeks:
        raise HTTPException(status_code=404, detail="No NFL schedule is available for that season.")

    selected = selected_date.isoformat()
    week = next((entry for entry in reversed(weeks) if entry["start"] <= selected), weeks[0])
    current = week["start"] <= today <= week["end"]
    ttl = 2 if current else 60 if today < week["start"] else 1800
    season_type, number = week["type"], week["number"]
    scoreboard = snapshots.get(
        ("nfl-week", season, season_type, number),
        lambda: _feed(season, season_type, number),
        ttl=ttl, max_stale=max(900, ttl * 4),
    )
    competitions = {
        str(event.get("id")): (event.get("competitions") or [{}])[0]
        for event in scoreboard.data["events"]
    }
    games = parse_games(scoreboard.data, football=True)
    for game in games:
        game["url"] = espn_game_url(game["event_id"], "nfl")
        competition = competitions[str(game["event_id"])]
        scheduled_date = game["start_utc"]
        if not scheduled_date and competition.get("dateValid") is not False:
            scheduled_date = competition.get("startDate") or competition.get("date")
        try:
            game["game_date"] = _date_in_zone(scheduled_date).isoformat() if scheduled_date else ""
        except (TypeError, ValueError):
            game["game_date"] = ""
    return {
        "season": season, "week": week, "weeks": weeks, "current": current,
        "games": games, "snapshot": scoreboard.metadata(),
    }
