from __future__ import annotations

import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

import requests

from services.feed_text import feed_json
from fastapi import HTTPException
from services.snapshots import Snapshot, scoreboard_ttl, snapshots, validate_scoreboard

PGA_SCOREBOARD_URL = "https://site.api.espn.com/apis/site/v2/sports/golf/pga/scoreboard"
PGA_COMPETITOR_STATUS_URL = (
    "https://sports.core.api.espn.com/v2/sports/golf/leagues/pga/events/{}/competitions/{}/competitors/{}/status"
)
INACTIVE_PLAYER_LABELS = {"WD", "CUT", "DQ", "DNS"}
REQUEST_HEADERS = {"User-Agent": "sports-slate/1.0"}


def _score_to_int(score: Any) -> Optional[int]:
    if score is None:
        return None

    if isinstance(score, (int, float)):
        return int(score)

    if not isinstance(score, str):
        return None

    text = score.strip().upper()
    if not text:
        return None
    if text == "E":
        return 0

    try:
        return int(float(text))
    except Exception:
        return None


def _score_display(score: Any) -> str:
    if score is None:
        return ""

    if isinstance(score, str):
        text = score.strip()
        if text:
            return text
        return ""

    try:
        n = int(float(score))
    except Exception:
        return str(score)

    if n > 0:
        return f"+{n}"
    if n == 0:
        return "E"
    return str(n)


def _parse_round_tee_time(round_score: dict) -> Optional[str]:
    # ESPN includes competitor-aggregates with advertised tee time strings in statistics entries.
    # Look for a timestamp-like string (e.g., "Thu Apr 02 10:12:00 PDT 2026").
    stats = round_score.get("statistics") or {}
    for category in stats.get("categories") or []:
        for stat in category.get("stats") or []:
            display = stat.get("displayValue")
            if isinstance(display, str) and re.search(r"\b\d{1,2}:\d{2}(?::\d{2})?\s*(?:[AP]M|[A-Z]{2,5})\b", display):
                return display.strip()
    return None


# ESPN supplies a timezone abbreviation alongside each player's tee time.
_TEE_OFFSETS = {
    "UTC": "+0000", "GMT": "+0000", "BST": "+0100",
    "CET": "+0100", "CEST": "+0200", "AST": "-0400",
    "EDT": "-0400", "EST": "-0500", "CDT": "-0500", "CST": "-0600",
    "MDT": "-0600", "MST": "-0700", "PDT": "-0700", "PST": "-0800",
    "HST": "-1000", "JST": "+0900", "KST": "+0900",
    "AEST": "+1000", "AEDT": "+1100", "AWST": "+0800",
}


def get_pga_round_starts(competition: dict) -> list[str]:
    tee_times = {
        tee_time
        for competitor in competition.get("competitors") or []
        for score in competitor.get("linescores") or []
        if (tee_time := _parse_round_tee_time(score))
    }
    starts = set()
    for tee_time in tee_times:
        parts = tee_time.split()
        if len(parts) != 6 or parts[4] not in _TEE_OFFSETS:
            continue
        parts[4] = _TEE_OFFSETS[parts[4]]
        try:
            starts.add(datetime.strptime(" ".join(parts), "%a %b %d %H:%M:%S %z %Y"))
        except ValueError:
            continue
    return [start.isoformat() for start in sorted(starts)]


def _tee_time_sort_key(tee_time: Optional[str]) -> int:
    """Extract hour and minute from tee_time string for sorting.
    Returns minutes since midnight, or large number if unparseable."""
    if not tee_time or not isinstance(tee_time, str):
        return 999999
    
    # Format: "Thu Apr 02 16:36:00 EDT 2026"
    parts = tee_time.strip().split()
    if len(parts) >= 4:
        time_str = parts[3]  # "16:36:00"
        time_parts = time_str.split(":")
        if len(time_parts) >= 2:
            try:
                hour = int(time_parts[0])
                minute = int(time_parts[1])
                return hour * 60 + minute
            except Exception:
                pass
    
    return 999999


def _scorecard_holes(holes: list) -> dict[int, list[int | None]]:
    scores = {}
    for hole in holes:
        if not isinstance(hole, dict):
            continue
        number = hole.get("period")
        strokes = hole.get("value")
        if type(number) is not int or not 1 <= number <= 18:
            continue
        if type(strokes) not in (int, float) or strokes < 1 or strokes % 1:
            continue
        strokes = int(strokes)
        delta = (hole.get("scoreType") or {}).get("displayValue")
        # ESPN reports strokes and the hole's score relative to par.
        relative_score = _score_to_int(delta)
        par = strokes - relative_score if relative_score is not None else None
        scores[number] = [strokes, par if par is not None and 3 <= par <= 6 else None]
    return scores


def _normalize_leaderboard_rows(
    competitors: List[Dict[str, Any]], active_round: int, pending: bool = False, include_scorecards: bool = False,
) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for comp in competitors:
        athlete = comp.get("athlete") or {}
        score_raw = comp.get("score")
        score_num = _score_to_int(score_raw)
        round_strokes = {}
        round_to_par = {}
        round_holes = {}
        round_tee_times = {}
        scorecard = {}
        linescores = comp.get("linescores") or []
        for rs in linescores:
            if not isinstance(rs, dict):
                continue
            round_num = rs.get("period")
            if round_num is None:
                continue
            try:
                round_num = int(round_num)
            except Exception:
                continue

            stroke_value = rs.get("value")
            if stroke_value is not None:
                round_strokes[round_num] = int(stroke_value) if isinstance(stroke_value, (int, float)) and float(stroke_value).is_integer() else stroke_value

            to_par_value = rs.get("displayValue")
            if to_par_value is not None:
                round_to_par[round_num] = str(to_par_value)
            holes = rs.get("linescores")
            if isinstance(holes, list):
                round_holes[round_num] = len(holes)
                if include_scorecards and (scores := _scorecard_holes(holes)):
                    scorecard[round_num] = scores
            round_tee_time = _parse_round_tee_time(rs)
            if round_tee_time:
                round_tee_times[round_num] = round_tee_time

        tee_time = round_tee_times.get(active_round)
        holes_completed = round_holes.get(active_round)
        not_started = pending or holes_completed == 0 or (holes_completed is None and tee_time is not None)
        round_waiting = not_started and not any(round_holes.values())
        row = {
            "order": comp.get("order"),
            "player": {
                "id": athlete.get("id") or comp.get("id"),
                "name": athlete.get("displayName") or athlete.get("fullName") or athlete.get("shortName") or "Unknown",
                "short_name": athlete.get("shortName"),
                "country": ((athlete.get("flag") or {}).get("alt")),
                "country_flag": ((athlete.get("flag") or {}).get("href")),
            },
            "score": {
                "raw": score_raw,
                "display": _score_display(score_raw),
                "to_par": score_num,
            },
            "holes_completed": 0 if not_started else holes_completed,
            "round_holes": round_holes,
            "round_strokes": round_strokes,
            "round_to_par": round_to_par,
            "round_tee_times": round_tee_times,
            "tee_time": tee_time,
            "waiting_to_start": round_waiting,
        }
        row["not_started"] = not_started
        if include_scorecards:
            row["scorecard"] = scorecard
        rows.append(row)

    return rows


def _rank_leaderboard_rows(rows: list[dict]) -> None:
    def sort_key(row):
        name = row["player"].get("name") or ""
        if row.get("player_status"):
            return (2, 0, name)
        if row["waiting_to_start"]:
            return (1, _tee_time_sort_key(row["tee_time"]), name)
        score = row["score"]["to_par"]
        return (0, score if score is not None else float("inf"), name)

    rows.sort(key=sort_key)
    rank = 0
    previous_score = object()
    for index, row in enumerate(rows, start=1):
        if row["waiting_to_start"] or row.get("player_status"):
            row["position"] = None
            continue
        score = row["score"]["to_par"]
        if score != previous_score:
            rank = index
            previous_score = score
        row["position"] = rank


def get_pga_scoreboard_snapshot(date_yyyymmdd: Optional[str] = None, timeout: int = 8) -> Snapshot:
    date_key = date_yyyymmdd or ""

    def fetch():
        params = {"dates": date_key} if date_key else {}
        try:
            response = requests.get(PGA_SCOREBOARD_URL, params=params, timeout=timeout, headers=REQUEST_HEADERS)
            response.raise_for_status()
            return validate_scoreboard(feed_json(response))
        except requests.RequestException as exc:
            raise HTTPException(status_code=502, detail="ESPN golf scores are temporarily unavailable.") from exc

    ttl = scoreboard_ttl(date_key)
    return snapshots.get(("scoreboard", "pga", date_key), fetch, ttl, max_stale=max(900, ttl * 4))


def _active_round(status: dict, competitors: list[dict]) -> int:
    status_type = status.get("type") or {}
    if status_type.get("state") == "pre":
        return 1
    detail = status_type.get("detail") or ""
    match = re.search(r"\bround\s+(\d+)\b", detail, re.IGNORECASE)
    if match:
        return max(1, int(match[1]))
    period = status.get("period")
    if isinstance(period, int) and period > 0:
        return period
    completed_rounds = (
        round_score["period"]
        for competitor in competitors
        for round_score in competitor.get("linescores") or []
        if isinstance(round_score, dict) and isinstance(round_score.get("period"), int) and round_score.get("linescores")
    )
    return max(completed_rounds, default=1)


def get_pga_live_leaders(competition: dict, status: dict) -> list[dict]:
    competitors = competition.get("competitors") or []
    rows = _normalize_leaderboard_rows(competitors, _active_round(status, competitors))
    _rank_leaderboard_rows(rows)
    ranked = [row for row in rows if row["position"] is not None and row["score"]["to_par"] is not None]
    counts = Counter(row["position"] for row in ranked)
    return [
        {
            "position": row["position"],
            "tied": counts[row["position"]] > 1,
            "name": row["player"]["name"],
            "score": row["score"]["display"],
            "holes_completed": row["holes_completed"],
        }
        for row in ranked[:3]
    ]


def _pga_player_status(event_id: str, competition_id: str, player_id: str) -> str | None:
    def fetch() -> str | None:
        url = PGA_COMPETITOR_STATUS_URL.format(event_id, competition_id, player_id)
        response = requests.get(url, timeout=2, headers=REQUEST_HEADERS)
        response.raise_for_status()
        status = feed_json(response)
        return next((label for label in (status.get("displayValue"), (status.get("type") or {}).get("shortDetail"))
                     if label in INACTIVE_PLAYER_LABELS), None)

    try:
        return snapshots.get(("pga-player-status", event_id, competition_id, player_id), fetch, ttl=120).data
    except (requests.RequestException, ValueError, TypeError, AttributeError):
        return None


def _apply_pga_player_statuses(
    rows: list[dict], event: dict, competition: dict, active_round: int, tournament_tz: str,
) -> None:
    event_id = str(event.get("id") or "")
    competition_id = str(competition.get("id") or event_id)
    if not (event_id.isdigit() and competition_id.isdigit()):
        return
    venue_zone = {"PST": "America/Los_Angeles", "HST": "Pacific/Honolulu"}.get(tournament_tz, "America/New_York")
    venue_now = datetime.now(ZoneInfo(venue_zone)).replace(tzinfo=None)
    round_in_progress = any(row["round_holes"].get(active_round) for row in rows)
    candidates = []
    for row in rows:
        player_id = str(row["player"]["id"] or "")
        if not player_id.isdigit() or row["round_holes"].get(active_round):
            continue
        if not row["tee_time"]:
            last_played_round = max((round_no for round_no, holes in row["round_holes"].items() if holes), default=0)
            if 0 < last_played_round < active_round and (round_in_progress or last_played_round < active_round - 1):
                candidates.append((row, player_id))
            continue
        if not row["not_started"]:
            continue
        try:
            # The scoreboard time is venue-local even when its abbreviation differs.
            parts = row["tee_time"].split()
            local_tee = datetime.strptime(" ".join(parts[:4] + parts[-1:]), "%a %b %d %H:%M:%S %Y")
        except ValueError:
            continue
        if local_tee <= venue_now:
            candidates.append((row, player_id))
    if candidates:
        with ThreadPoolExecutor(max_workers=8) as pool:
            statuses = pool.map(lambda candidate: _pga_player_status(event_id, competition_id, candidate[1]), candidates)
            for (row, _), label in zip(candidates, statuses):
                if label:
                    row["player_status"] = label


def get_pga_leaderboard(date_yyyymmdd: Optional[str] = None, limit: int = 50, timeout: int = 8) -> Dict[str, Any]:
    scoreboard = get_pga_scoreboard_snapshot(date_yyyymmdd, timeout)
    events = scoreboard.data.get("events") or []
    if not events:
        return {
            "date": date_yyyymmdd,
            "event": None,
            "count": 0,
            "leaderboard": [],
            "source": PGA_SCOREBOARD_URL,
            "snapshot": scoreboard.metadata(),
        }

    event = events[0]
    competition = (event.get("competitions") or [{}])[0]
    competition_status = competition.get("status") or event.get("status") or {}
    status = competition_status.get("type") or {}

    competitors = competition.get("competitors") or []
    active_round = _active_round(competition_status, competitors)
    leaderboard = _normalize_leaderboard_rows(
        competitors, active_round, pending=status.get("state") == "pre", include_scorecards=True,
    )
    total_count = len(leaderboard)

    # Detect tournament timezone from event name or default to EDT (most PGA tournaments are in EDT)
    event_name = (event.get("name") or "").upper()
    tournament_tz = "EDT"  # Default to EDT
    # Hardcode common tournament locations
    if "HAWAII" in event_name or "KAPALUA" in event_name:
        tournament_tz = "HST"
    elif "LOS ANGELES" in event_name or "CALIFORNIA" in event_name:
        tournament_tz = "PST"
    if status.get("state") in ("in", "post"):
        _apply_pga_player_statuses(leaderboard, event, competition, active_round, tournament_tz)
    _rank_leaderboard_rows(leaderboard)
    if limit > 0:
        leaderboard = leaderboard[:limit]

    return {
        "date": date_yyyymmdd,
        "event": {
            "id": event.get("id"),
            "name": event.get("name"),
            "short_name": event.get("shortName"),
            "start_date": competition.get("date") or event.get("date"),
            "end_date": competition.get("endDate") or event.get("endDate"),
            "active_round": active_round,
            "status": {
                "state": status.get("state"),
                "description": status.get("description"),
                "detail": status.get("detail"),
                "completed": status.get("completed"),
            },
            "tournament_timezone": tournament_tz,
        },
        "count": len(leaderboard),
        "total_count": total_count,
        "leaderboard": leaderboard,
        "snapshot": scoreboard.metadata(),
        "source": PGA_SCOREBOARD_URL,
    }
