import logging
import re
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from unicodedata import normalize

import requests

from services.espn import get_team_directory_snapshot


logger = logging.getLogger(__name__)
LEAGUES = {
    "mlb": "MLB Major League Baseball",
    "nfl": "NFL National Football League",
    "cfb": "CFB NCAA College Football",
    "cbb": "CBB NCAAM NCAA Mens College Basketball",
    "nba": "NBA National Basketball Association",
    "nhl": "NHL National Hockey League",
    "mch": "MCH NCAA Men’s Mens College Ice Hockey",
    "wvb": "WVB NCAA Womens College Volleyball",
}
RESULT_LIMIT = 24
pool = ThreadPoolExecutor(max_workers=len(LEAGUES), thread_name_prefix="team-directory")


@lru_cache(maxsize=8192)
def search_words(value: str) -> tuple[str, ...]:
    folded = normalize("NFKD", value.casefold()).encode("ascii", "ignore").decode()
    return tuple(re.findall(r"[a-z0-9]+", folded.replace("'", "")))


def search_teams(query: str) -> dict:
    terms = search_words(query)
    if not terms:
        return {"teams": [], "has_more": False, "unavailable_sports": []}

    matches = []
    unavailable = []
    requests_by_sport = {sport: pool.submit(get_team_directory_snapshot, sport) for sport in LEAGUES}
    for sport, future in requests_by_sport.items():
        try:
            directory = future.result().data
        except (requests.RequestException, ValueError, IndexError, KeyError, TypeError, AttributeError) as exc:
            logger.warning("Team directory unavailable for %s (%s)", sport, type(exc).__name__)
            unavailable.append(sport)
            continue

        league_words = search_words(LEAGUES[sport])
        for team in directory:
            aliases = [search_words(value) for value in [team["label"], *team["aliases"]] if isinstance(value, str)]
            team_words = tuple(word for alias in aliases for word in alias)
            if not any(word.startswith(term) for term in terms for word in team_words):
                continue
            words = team_words + league_words
            if not all(any(word.startswith(term) for word in words) for term in terms):
                continue
            if terms in aliases:
                rank = 0
            elif any(alias[:len(terms)] == terms for alias in aliases):
                rank = 1
            else:
                rank = 2
            matches.append((rank, team["label"].casefold(), sport, team["team_id"], team["label"]))

    matches.sort()
    return {
        "teams": [
            {"sport": sport, "team_id": team_id, "label": label}
            for _, _, sport, team_id, label in matches[:RESULT_LIMIT]
        ],
        "has_more": len(matches) > RESULT_LIMIT,
        "unavailable_sports": unavailable,
    }
