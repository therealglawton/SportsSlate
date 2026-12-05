import logging
import re
from concurrent.futures import ThreadPoolExecutor

import requests

from services.espn import ESPN_TEAMS_URLS
from services.snapshots import SnapshotCache
from services.team_search import search_teams, search_words


PLAYER_SEARCH_URL = "https://site.web.api.espn.com/apis/search/v2"
SPORT_BY_LEAGUE = {url.split("/")[-2]: sport for sport, url in ESPN_TEAMS_URLS.items()}
PLAYER_ID = re.compile(r"(?:^|~)a:([0-9]{1,20})$")
player_cache = SnapshotCache(capacity=256)
player_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="player-directory")
logger = logging.getLogger(__name__)


def _fetch_players(query: str) -> list[dict]:
    response = requests.get(PLAYER_SEARCH_URL, params={"query": query, "type": "player", "limit": 24}, timeout=3)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or payload.get("errors"):
        raise ValueError("ESPN returned an invalid player search response")
    terms = search_words(query)
    matches = {}
    for group in payload.get("results") or []:
        if group.get("type") != "player":
            continue
        for item in group.get("contents") or []:
            name = item.get("displayName") or ""
            sport = SPORT_BY_LEAGUE.get(item.get("defaultLeagueSlug"))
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


def search_directory(query: str) -> dict:
    query = query.strip()
    if not search_words(query) or len(query) < 2:
        return {"teams": [], "players": [], "has_more": False, "unavailable_sports": [], "players_unavailable": False}
    player_lookup = player_pool.submit(_search_players, query)
    teams = search_teams(query)
    players, unavailable = player_lookup.result()
    return {**teams, "players": players, "players_unavailable": unavailable}
