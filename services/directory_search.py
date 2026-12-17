import logging
import re
from concurrent.futures import ThreadPoolExecutor

import requests

from services.feed_text import feed_json

from services.espn import ESPN_TEAMS_URLS
from services.explore import numeric_id
from services.snapshots import SnapshotCache
from services.team_search import search_teams, search_words


PLAYER_SEARCH_URL = "https://site.web.api.espn.com/apis/search/v2"
PGA_ATHLETES_URL = "https://sports.core.api.espn.com/v3/sports/golf/pga/athletes"
SPORT_BY_LEAGUE = {url.split("/")[-2]: sport for sport, url in ESPN_TEAMS_URLS.items()}
GOLF_LEAGUES = {"pga", "eur"}
PLAYER_ID = re.compile(r"(?:^|~)a:([0-9]{1,20})$")
player_cache = SnapshotCache(capacity=256, max_bytes=4 * 1024 * 1024, name="player_search")
golfer_cache = SnapshotCache(capacity=1, max_bytes=8 * 1024 * 1024, name="golfer_directory")
player_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="player-directory")
logger = logging.getLogger(__name__)


def _fetch_players(query: str) -> list[dict]:
    response = requests.get(PLAYER_SEARCH_URL, params={"query": query, "type": "player", "limit": 24}, timeout=3)
    response.raise_for_status()
    payload = feed_json(response)
    if not isinstance(payload, dict) or payload.get("errors"):
        raise ValueError("ESPN returned an invalid player search response")
    terms = search_words(query)
    matches = {}
    for group in payload.get("results") or []:
        if group.get("type") != "player":
            continue
        for item in group.get("contents") or []:
            name = item.get("displayName") or ""
            league = item.get("defaultLeagueSlug")
            sport = "pga" if league in GOLF_LEAGUES else SPORT_BY_LEAGUE.get(league)
            athlete_id = PLAYER_ID.search(item.get("uid") or "")
            words = search_words(name)
            if not sport or not athlete_id or not all(any(word.startswith(term) for word in words) for term in terms):
                continue
            key = (sport, athlete_id[1])
            matches.setdefault(key, {
                "sport": sport, "player_id": athlete_id[1], "label": name,
                "team": item.get("subtitle") or "",
            })
    return sorted(matches.values(), key=lambda player: search_words(player["label"]) != terms)


def _search_players(query: str) -> tuple[list[dict], bool]:
    try:
        result = player_cache.get((query.casefold(),), lambda: _fetch_players(query), ttl=300, max_stale=3600)
        return result.data, False
    except (requests.RequestException, ValueError, TypeError, AttributeError) as exc:
        logger.warning("Player directory unavailable (%s)", type(exc).__name__)
        return [], True


def _fetch_pga_directory() -> list[dict]:
    def page(number: int) -> dict:
        response = requests.get(PGA_ATHLETES_URL, params={"limit": 1000, "page": number}, timeout=3)
        response.raise_for_status()
        data = feed_json(response)
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            raise ValueError("ESPN returned an invalid PGA directory")
        return data

    first = page(1)
    with ThreadPoolExecutor(max_workers=4) as pool:
        pages = [first, *pool.map(page, range(2, first["pageCount"] + 1))]
    players = {}
    for payload in pages:
        for item in payload["items"]:
            player_id = numeric_id(item.get("id"))
            name = item.get("displayName")
            if player_id and isinstance(name, str) and name:
                players[player_id] = {"sport": "pga", "player_id": player_id, "label": name, "team": ""}
    return list(players.values())


def _search_golfers(terms: tuple[str, ...]) -> tuple[list[dict], bool]:
    try:
        directory = golfer_cache.get(("pga",), _fetch_pga_directory, ttl=86400, max_stale=604800).data
    except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError) as exc:
        logger.warning("PGA directory unavailable (%s)", type(exc).__name__)
        return [], True
    matches = []
    for player in directory:
        words = search_words(player["label"])
        if all(any(word.startswith(term) for word in words) for term in terms):
            matches.append(player)
    return matches, False


def search_directory(query: str) -> dict:
    query = query.strip()
    terms = search_words(query)
    if not terms or len(query) < 2:
        return {"teams": [], "players": [], "has_more": False, "unavailable_sports": [], "players_unavailable": False}
    player_lookup = player_pool.submit(_search_players, query)
    golfer_lookup = player_pool.submit(_search_golfers, terms)
    teams = search_teams(query)
    players, unavailable = player_lookup.result()
    golfers, golfers_unavailable = golfer_lookup.result()
    matches = {(player["sport"], player["player_id"]): player for player in [*players, *golfers]}

    def rank(player: dict) -> int:
        if search_words(player["label"]) != terms:
            return 2
        return 0 if player["sport"] == "pga" else 1

    return {**teams, "players": sorted(matches.values(), key=rank)[:24],
            "players_unavailable": unavailable or golfers_unavailable}
