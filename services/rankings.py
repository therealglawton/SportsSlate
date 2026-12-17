from datetime import date
from html import unescape
import re

import requests

from services.feed_text import feed_json, repair_text

from normalize import normalize_team
from services.espn import get_team_directory_snapshot
from services.explore import FeedUnavailable, _feed, _image, _sport_path, _team
from services.snapshots import snapshots


COLLEGE_POLLS = {
    "cbb": {"ap": "AP Top 25", "usa": "Coaches Poll"},
    "cfb": {"cfp": "CFP Rankings", "ap": "AP Top 25", "usa": "Coaches Poll"},
    "mch": {"USCHOMENSPOLL": "USCHO Poll"},
    "wvb": {"ap": "AVCA Top 25"},
}
PRO_LEAGUES = {"nfl": 32, "nba": 30, "nhl": 32, "mlb": 30}
RANKING_SPORTS = (*COLLEGE_POLLS, *PRO_LEAGUES)
ESPN_SEARCH = "https://site.api.espn.com/apis/search/v2"
ESPN_RANKINGS_TTL = 300
RANK_HEADING = re.compile(r"<h(?P<level>[2-4])\b[^>]*>(.*?)</h(?P=level)\s*>", re.I | re.S)
TEAM_RANK = re.compile(r"(?:No\.\s*)?(\d+)[.)]\s+(.+?)(?:\s*\(([0-9-]+)\))?$", re.I)
PUBLISHED = re.compile(r'"datePublished"\s*:\s*"(\d{4}-\d{2}-\d{2})')


def _date_label(value: str) -> str:
    try:
        day = date.fromisoformat(value[:10])
    except (TypeError, ValueError):
        return ""
    return f"{day:%b} {day.day}, {day.year}"


def get_college_poll(sport: str, poll: str) -> dict | None:
    path = _sport_path(sport)
    data = _feed(f"https://site.api.espn.com/apis/site/v2/sports/{path}/rankings", ttl=ESPN_RANKINGS_TTL)
    ranking = next((row for row in (data or {}).get("rankings", []) if row.get("type") == poll), None)
    if not ranking:
        return None

    rows = []
    for entry in ranking.get("ranks") or []:
        team_data = entry.get("team") or {}
        team = _team(team_data)
        if not team_data.get("displayName") and team_data.get("location"):
            team["name"] = " ".join(filter(None, (team_data["location"], team_data.get("name"))))
        rank, previous = entry.get("current"), entry.get("previous")
        if team["name"] and type(rank) is int and rank > 0:
            rows.append({
                "team": team, "rank": rank, "record": entry.get("recordSummary") or "",
                "previous": previous if type(previous) is int and previous > 0 else None,
            })
    if not rows:
        return None
    return {
        "title": COLLEGE_POLLS[sport][poll],
        "date": _date_label(ranking.get("date") or ""),
        "source": f"https://www.espn.com/{path.split('/', 1)[1]}/rankings",
        "rows": sorted(rows, key=lambda row: row["rank"]),
        "poll": True,
    }


def _article_rows(html: str, teams: list[dict], expected: int) -> list[dict]:
    directory = {}
    for team in teams:
        for name in (team["label"], *team.get("aliases", [])):
            if name:
                directory.setdefault(normalize_team(name), set()).add(team["team_id"])
    by_id = {team["team_id"]: team for team in teams}

    rows = {}
    for heading in RANK_HEADING.finditer(html):
        text = " ".join(unescape(re.sub(r"<[^>]*>", " ", heading[2])).split())
        match = TEAM_RANK.fullmatch(text)
        if not match:
            continue
        rank, name, record = match.groups()
        rank = int(rank)
        matches = directory.get(normalize_team(name), set())
        if not 1 <= rank <= expected or len(matches) != 1:
            continue
        team = by_id[next(iter(matches))]
        if rank in rows and rows[rank]["team"]["id"] != team["team_id"]:
            raise ValueError("ESPN article lists conflicting ranks.")
        rows[rank] = {
            "team": {"id": team["team_id"], "name": team["label"], "logo": _image(team.get("logo"))},
            "rank": rank, "record": record or "",
        }
    if len(rows) != expected or len({row["team"]["id"] for row in rows.values()}) != expected:
        raise ValueError("ESPN article has no complete power ranking.")
    return [rows[rank] for rank in range(1, expected + 1)]


def get_power_rankings(sport: str) -> dict:
    def fetch():
        search = requests.get(ESPN_SEARCH, params={"query": f"{sport.upper()} power rankings", "type": "article", "limit": 15}, timeout=5)
        search.raise_for_status()
        results = [item for group in feed_json(search).get("results", []) for item in group.get("contents", [])]
        title = re.compile(rf"\b{sport}\s+power rankings\b", re.I)
        article_path = re.compile(rf"https://www\.espn\.com/{sport}/story/_/id/(\d+)(?:/[a-z0-9-]+)?", re.I)
        candidates = []
        for item in results:
            link = (item.get("link") or {}).get("web") or ""
            article = article_path.fullmatch(link)
            if article and title.search(item.get("displayName") or ""):
                candidates.append((int(article[1]), link))
        if not candidates:
            raise ValueError("ESPN search returned no power rankings.")
        # ESPN can return an edited older story ahead of the new edition.
        _, url = max(candidates)
        response = requests.get(url, headers={"User-Agent": "SportsSlate/1.0", "Accept": "text/html"}, timeout=5)
        response.raise_for_status()
        response.encoding = "utf-8-sig"
        article = repair_text(response.text)
        rows = _article_rows(article, get_team_directory_snapshot(sport).data, PRO_LEAGUES[sport])
        published = PUBLISHED.search(article)
        return {
            "title": "ESPN Power Rankings", "rows": rows, "source": url,
            "date": _date_label(published[1]) if published else "",
        }

    try:
        return snapshots.get(("espn-power-rankings", sport), fetch, ttl=ESPN_RANKINGS_TTL, max_stale=604800).data
    except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise FeedUnavailable from exc
