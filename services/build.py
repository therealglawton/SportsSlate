# services/build.py
import json
import logging
from functools import lru_cache
from pathlib import Path

import requests

from normalize import matchup_key, normalize_team
from utils.dates import kp_date, is_future_yyyymmdd_eastern
from services.espn import espn_game_url, get_scoreboard_snapshot, parse_games
from services.torvik import fetch_projections

logger = logging.getLogger(__name__)


def _kp_by_key(kp_rows: list[dict]) -> dict[str, dict]:
    out = {}
    for g in kp_rows:
        key = matchup_key(g.get("Visitor"), g.get("Home"))
        out[key] = g
    return out


def _teamset_key(team_a: str | None, team_b: str | None) -> tuple[str, str]:
    a = normalize_team(team_a)
    b = normalize_team(team_b)
    return tuple(sorted((a, b)))


def _kp_by_teamset(kp_rows: list[dict]) -> dict[tuple[str, str], list[dict]]:
    out: dict[tuple[str, str], list[dict]] = {}
    for g in kp_rows:
        key = _teamset_key(g.get("Visitor"), g.get("Home"))
        out.setdefault(key, []).append(g)
    return out


def _find_kp_match_for_espn_game(e: dict, kp_by_key: dict[str, dict], kp_by_teamset: dict[tuple[str, str], list[dict]]) -> tuple[dict | None, bool]:
    # Primary exact key match (away @ home orientation aligned)
    kp = kp_by_key.get(e.get("key"))
    if kp:
        return kp, False

    # Fallback for occasional ESPN/projection home-away inversion on neutral-site style listings.
    pair_key = _teamset_key(e.get("away"), e.get("home"))
    candidates = kp_by_teamset.get(pair_key) or []
    if len(candidates) != 1:
        return None, False

    candidate = candidates[0]
    espn_away = normalize_team(e.get("away"))
    espn_home = normalize_team(e.get("home"))
    kp_away = normalize_team(candidate.get("Visitor"))
    kp_home = normalize_team(candidate.get("Home"))

    flipped = (espn_away == kp_home and espn_home == kp_away)
    return candidate, flipped


# ----------------------------
# Conference map + enrichment
# ----------------------------
@lru_cache(maxsize=1)
def _load_conf_map() -> dict[str, dict]:
    """
    Loads static/conf_map.json once per process.

    Expected shape:
      {
        "50": {"name": "Big South Conference", "short": "Big South"},
        "1":  {"name": "America East Conference", "short": "Am. East"},
        ...
      }
    """
    root = Path(__file__).resolve().parents[1]  # project root (parent of /services)
    path = root / "static" / "conf_map.json"
    try:
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        # fail-soft: never break /games if the map is missing/bad
        return {}


def _conf_from_espn_game(e: dict, side: str) -> dict:
    """
    side: "away" or "home"
    Returns consistent {id, name, short} using ESPN parse output + conf_map.json fallback.
    """
    conf_map = _load_conf_map()

    raw = (e.get(f"{side}_conf") or {}) if isinstance(e, dict) else {}
    if not isinstance(raw, dict):
        raw = {}

    conf_id = raw.get("id") or raw.get("groupId") or raw.get("conferenceId") or ""
    conf_id = str(conf_id) if conf_id else ""

    name = raw.get("name") or ""
    short = raw.get("short") or ""

    # Fill missing name/short from conf_map.json
    if conf_id:
        mapped = conf_map.get(conf_id) or {}
        if isinstance(mapped, dict):
            if not name:
                name = mapped.get("name") or ""
            if not short:
                short = mapped.get("short") or ""

    return {"id": conf_id, "name": name, "short": short}


def _attach_conf_fields(out_game: dict, e: dict) -> dict:
    """
    Attaches ONLY the nested conference objects (non-redundant).
    """
    out_game["away_conf"] = _conf_from_espn_game(e, "away")
    out_game["home_conf"] = _conf_from_espn_game(e, "home")
    return out_game


def get_torvik_home_win_chance(game: dict, day: str) -> float | None:
    try:
        projections = fetch_projections(day)
    except (requests.RequestException, ValueError) as exc:
        logger.debug("Torvik projections unavailable for %s (%s)", day, type(exc).__name__)
        return None
    projection, flipped = _find_kp_match_for_espn_game(game, _kp_by_key(projections), _kp_by_teamset(projections))
    home_wp = projection.get("HomeWP") if projection else None
    return 100 - home_wp if flipped and home_wp is not None else home_wp


def build_games_for_date(date_espn: str, date_kp: str, sport: str = "cbb", *, fbs_only: bool = False) -> dict:
    scoreboard = get_scoreboard_snapshot(date_espn, sport, fbs_only=fbs_only)
    football = sport in ("cfb", "nfl")
    espn_games = parse_games(scoreboard.data, football=football, volleyball=sport == "wvb", college_hockey=sport == "mch")
    future = is_future_yyyymmdd_eastern(date_espn)
    date_kp = kp_date(date_kp)
    projections = None
    if sport == "cbb" and espn_games:
        try:
            projections = fetch_projections(date_kp)
        except (requests.RequestException, ValueError) as exc:
            logger.warning("Torvik projections unavailable for %s (%s)", date_kp, type(exc).__name__)

    kp_by_key = _kp_by_key(projections or [])
    kp_by_teamset = _kp_by_teamset(projections or [])
    games = []
    for event in espn_games:
        kp, flipped = _find_kp_match_for_espn_game(event, kp_by_key, kp_by_teamset)
        home_wp = kp.get("HomeWP") if kp else None
        game = {
            **event,
            "url": espn_game_url(event["event_id"], sport),
            "kp_found": kp is not None,
            "kp_game_id": kp.get("GameID") if kp else None,
            "kp_home_pred": kp.get("VisitorPred" if flipped else "HomePred") if kp else None,
            "kp_away_pred": kp.get("HomePred" if flipped else "VisitorPred") if kp else None,
            "kp_home_wp": 100 - home_wp if flipped and home_wp is not None else home_wp,
            "kp_thrill": kp.get("ThrillScore") if kp else None,
            "kp_pred_tempo": kp.get("PredTempo") if kp else None,
            "kp_home_rank": kp.get("VisitorRank" if flipped else "HomeRank") if kp else None,
            "kp_away_rank": kp.get("HomeRank" if flipped else "VisitorRank") if kp else None,
        }
        _attach_conf_fields(game, event)
        games.append(game)

    result = {
        "date_espn": date_espn,
        "date_kp": date_kp,
        "count": len(games),
        "games": games,
        "snapshot": scoreboard.metadata(),
    }
    if future:
        result["mode"] = "future"
    if sport == "cbb":
        result["prediction_source"] = "torvik"
        result["predictions_available"] = any(game["kp_found"] for game in games)
        if games and projections is None:
            result["warning"] = "Projections are temporarily unavailable."
        elif any(not game["kp_found"] for game in games):
            result["warning"] = "Some games have no projection."
    return result
