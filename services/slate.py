import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from typing import Literal

from fastapi import HTTPException

from services.espn import espn_game_url, get_scoreboard_snapshot, parse_games
from services.mlb_espn import get_mlb_game_summary, get_mlb_scoreboard_snapshot, mlb_game_url
from services.pga_espn import get_pga_scoreboard_snapshot
from services.snapshots import Snapshot
from utils.dates import TZ

Sport = Literal["mlb", "nfl", "cfb", "cbb", "nba", "pga"]
SPORTS: tuple[Sport, ...] = ("mlb", "nfl", "cfb", "cbb", "nba", "pga")
UPCOMING_LIMIT = 6
LOOKAHEAD_DAYS = 7
logger = logging.getLogger(__name__)
pool = ThreadPoolExecutor(max_workers=10, thread_name_prefix="live-slate")


def _scoreboard(sport: Sport, date_key: str) -> Snapshot:
    if sport == "mlb":
        return get_mlb_scoreboard_snapshot(date_key)
    if sport == "pga":
        return get_pga_scoreboard_snapshot(date_key)
    return get_scoreboard_snapshot(date_key, sport)


def _start_time(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        start = datetime.fromisoformat(raw)
        return start.astimezone(timezone.utc) if start.tzinfo is not None else None
    except (TypeError, ValueError):
        return None


def _cards(sport: Sport, raw: dict, selected_date: date) -> list[dict]:
    cards = []
    events = raw.get("events") or []
    if sport == "pga":
        for event in events:
            comp = (event.get("competitions") or [{}])[0]
            status = (comp.get("status") or event.get("status") or {}).get("type") or {}
            cards.append({
                "id": event.get("id"),
                "sport": sport,
                "title": event.get("name") or "PGA Tour",
                "state": status.get("state"),
                "detail": status.get("shortDetail") or status.get("detail"),
                "start": comp.get("date") or event.get("date"),
            })
    else:
        for game in parse_games(raw):
            if not game["away"] or not game["home"]:
                continue
            cards.append({
                "id": game["event_id"],
                "sport": sport,
                "title": f"{game['away']} @ {game['home']}",
                "away": game["away"],
                "home": game["home"],
                "away_full_name": game["away_full_name"],
                "home_full_name": game["home_full_name"],
                "url": mlb_game_url(game["event_id"]) if sport == "mlb" else espn_game_url(game["event_id"], sport),
                "state": game["status_state"],
                "status_name": game["status_name"],
                "detail": game["status_detail"],
                "start": game["start_utc"],
                "away_score": game["away_score"],
                "home_score": game["home_score"],
                "network": game["network"],
            })
            if "pregame_odds" in game:
                cards[-1]["pregame_odds"] = game["pregame_odds"]

    excluded = {"STATUS_CANCELED", "STATUS_CANCELLED", "STATUS_POSTPONED"}
    excluded_ids = {
        event.get("id") for event in events
        if any(
            (status.get("type") or {}).get("name") in excluded
            for status in [event.get("status") or {}, ((event.get("competitions") or [{}])[0]).get("status") or {}]
        )
    }
    cards = [card for card in cards if card["id"] and card["id"] not in excluded_ids]
    for card in cards:
        start = _start_time(card["start"])
        card["date"] = (start.astimezone(TZ).date() if start else selected_date).isoformat()
    return cards


def _load(sports: list[Sport], date_key: str, selected_date: date) -> tuple[list[dict], set[Sport], set[Sport]]:
    cards = []
    stale = set()
    unavailable = set()
    futures = {sport: pool.submit(_scoreboard, sport, date_key) for sport in sports}
    for sport, future in futures.items():
        try:
            snapshot = future.result()
            cards.extend(_cards(sport, snapshot.data, selected_date))
            if snapshot.stale:
                stale.add(sport)
        except (HTTPException, TypeError, ValueError, AttributeError) as exc:
            logger.warning("Could not load %s for Live Now (%s)", sport, type(exc).__name__)
            unavailable.add(sport)
    return cards, stale, unavailable


def get_live_slate(sports: list[Sport], selected_date: date, *, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    sports = list(dict.fromkeys(sports))
    today_cards, stale, unavailable = _load(sports, selected_date.strftime("%Y%m%d"), selected_date)
    if len(unavailable) == len(sports):
        raise HTTPException(status_code=502, detail="Scores are temporarily unavailable.")

    live = [card for card in today_cards if card["state"] == "in"]
    upcoming = []
    if not live:
        lookahead = min(LOOKAHEAD_DAYS, (date.max - selected_date).days)
        end_date = selected_date + timedelta(days=lookahead)

        def scheduled(cards: list[dict]) -> list[dict]:
            return [
                card for card in cards
                if card["state"] == "pre" and (start := _start_time(card["start"])) is not None
                and start >= now and selected_date <= start.astimezone(TZ).date() <= end_date
            ]

        upcoming = scheduled(today_cards)
        if len(upcoming) < UPCOMING_LIMIT and lookahead:
            start_date = selected_date + timedelta(days=1)
            # ESPN's monthly queries cover this window for less dense leagues.
            # College basketball can hit ESPN's monthly item limit, so query it by day.
            other_sports = [sport for sport in sports if sport != "cbb"]
            for month in dict.fromkeys((start_date.strftime("%Y%m"), end_date.strftime("%Y%m"))):
                later, later_stale, later_unavailable = _load(other_sports, month, start_date)
                upcoming.extend(scheduled(later))
                stale.update(later_stale)
                unavailable.update(later_unavailable)

            if "cbb" in sports:
                for offset in range(1, lookahead + 1):
                    day = selected_date + timedelta(days=offset)
                    earlier = {(card["sport"], card["id"]) for card in upcoming if card["date"] < day.isoformat()}
                    if len(earlier) >= UPCOMING_LIMIT:
                        break
                    later, later_stale, later_unavailable = _load(["cbb"], day.strftime("%Y%m%d"), day)
                    upcoming.extend(scheduled(later))
                    stale.update(later_stale)
                    unavailable.update(later_unavailable)
                    if later_unavailable:
                        break

        unique = {(card["sport"], card["id"]): card for card in upcoming}
        upcoming = sorted(unique.values(), key=lambda card: _start_time(card["start"]))[:UPCOMING_LIMIT]

        if "mlb" not in stale:
            today = now.astimezone(TZ).date().isoformat()
            mlb_summaries = [
                (card, pool.submit(get_mlb_game_summary, str(card["id"]), 60))
                for card in upcoming
                if card["sport"] == "mlb" and card["date"] == today and not card.get("pregame_odds")
            ]
            for card, summary in mlb_summaries:
                odds = (summary.result() or {}).get("pregame_odds")
                if odds:
                    card["pregame_odds"] = odds

    return {
        "date": selected_date.isoformat(),
        "live": live,
        "upcoming": upcoming,
        "lookahead_days": LOOKAHEAD_DAYS,
        "stale_sports": [sport for sport in sports if sport in stale],
        "unavailable_sports": [sport for sport in sports if sport in unavailable],
    }
