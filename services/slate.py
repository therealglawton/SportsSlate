import logging
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from threading import Lock
from time import monotonic
from typing import Literal

import requests
from fastapi import HTTPException

from services.nhl import add_nhl_power_play
from services.espn import espn_game_url, get_scoreboard_snapshot, get_volleyball_conference_teams, parse_games
from services.game_details import get_game_summary
from services.mlb_espn import get_mlb_game_summary, get_mlb_scoreboard_snapshot, mlb_game_url
from services.pga_espn import get_pga_live_leaders, get_pga_round_starts, get_pga_scoreboard_snapshot
from services.snapshots import Snapshot
from utils.dates import TZ

Sport = Literal["mlb", "nfl", "cfb", "cbb", "nba", "nhl", "mch", "pga", "wvb"]
FavoritesWindow = Literal["all", "recent", "later"]
SPORTS: tuple[Sport, ...] = ("mlb", "nfl", "cfb", "cbb", "nba", "nhl", "mch", "pga", "wvb")
UPCOMING_LIMIT = 6
LOOKAHEAD_DAYS = 7
LATE_PERIOD = {"nfl": 3, "cfb": 3, "cbb": 2, "nba": 3, "nhl": 3, "mch": 3, "mlb": 6}
REGULATION_PERIODS = {"nfl": 4, "cfb": 4, "cbb": 2, "nba": 4, "nhl": 3, "mch": 3}
CLOSE_MARGIN = {"nfl": 8, "cfb": 8, "cbb": 3, "nba": 3, "nhl": 1, "mch": 1}
# Live Now ranks games in broad groups so small swings don't reshuffle the list.
# Win probability gap (home minus away, in points): toss-up within 40-60, competitive within 25-75.
TOSS_UP_PROBABILITY_GAP = 20
COMPETITIVE_PROBABILITY_GAP = 50
# Without a probability, the score margin decides the group.
TOSS_UP_MARGIN = {**CLOSE_MARGIN, "mlb": 1}
COMPETITIVE_MARGIN = {"nfl": 16, "cfb": 16, "cbb": 10, "nba": 10, "nhl": 2, "mch": 2, "mlb": 3}
# ESPN uses different conference IDs for basketball and football.
MAJOR_CONFERENCES = {
    "cbb": {"2", "4", "7", "8", "23"},  # ACC, Big East, Big Ten, Big 12, SEC
    "cfb": {"1", "4", "5", "8"},  # ACC, Big 12, Big Ten, SEC
}
VOLLEYBALL_MAJOR_GROUPS = ("49", "51", "52", "54", "71")  # ACC, Big 12, Big East, Big Ten, SEC
NOTRE_DAME_TEAM_ID = "87"
logger = logging.getLogger(__name__)
pool = ThreadPoolExecutor(max_workers=10, thread_name_prefix="live-slate")
probability_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="live-probability")
probability_lock = Lock()
probability_cache = {}
probability_pending = set()
PROBABILITY_REFRESH_SECONDS = 6
# A failed or slow refresh keeps the last probability for this long, so the game doesn't
# drop down the list and jump back when the next refresh succeeds.
PROBABILITY_MAX_AGE_SECONDS = 300
PROBABILITY_MAX_PENDING = 24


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


def _cards(sport: Sport, raw: dict, selected_date: date, *, include_rounds: bool = False) -> list[dict]:
    cards = []
    events = raw.get("events") or []
    if sport == "pga":
        for event in events:
            comp = (event.get("competitions") or [{}])[0]
            competition_status = comp.get("status") or event.get("status") or {}
            status = competition_status.get("type") or {}
            cards.append({
                "id": event.get("id"),
                "sport": sport,
                "title": event.get("name") or "PGA Tour",
                "state": status.get("state"),
                "detail": status.get("shortDetail") or status.get("detail"),
                "start": comp.get("date") or event.get("date"),
            })
            if include_rounds:
                cards[-1]["round_starts"] = get_pga_round_starts(comp)
            if status.get("state") == "in":
                cards[-1]["pga_leaders"] = get_pga_live_leaders(comp, competition_status)
    else:
        for game in parse_games(raw, football=sport in ("cfb", "nfl"), volleyball=sport == "wvb", college_hockey=sport == "mch"):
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
                "away_abbr": game["away_abbr"],
                "home_abbr": game["home_abbr"],
                "away_logo": game["away_logo"],
                "home_logo": game["home_logo"],
                "away_rank": game["away_rank"],
                "home_rank": game["home_rank"],
                "url": mlb_game_url(game["event_id"]) if sport == "mlb" else espn_game_url(game["event_id"], sport),
                "state": game["status_state"],
                "status_name": game["status_name"],
                "detail": game["status_detail"],
                "start": game["start_utc"],
                "away_score": game["away_score"],
                "home_score": game["home_score"],
                "period": game["period"],
                "clock": game["clock"],
                "away_team_id": game["away_team_id"],
                "home_team_id": game["home_team_id"],
                "away_conference_id": game["away_conf"]["id"],
                "home_conference_id": game["home_conf"]["id"],
                "network": game["network"],
            })
            if sport == "nhl":
                add_nhl_power_play(game)
                if "power_play" in game:
                    cards[-1]["power_play"] = game["power_play"]
            if "pregame_odds" in game:
                cards[-1]["pregame_odds"] = game["pregame_odds"]
            if "football_live" in game:
                cards[-1]["football_live"] = game["football_live"]
            if game.get("match_round"):
                cards[-1]["match_round"] = game["match_round"]
            if game.get("venue"):
                cards[-1]["venue"] = game["venue"]
            if sport == "wvb":
                cards[-1].update(
                    period_scores=game["period_scores"], match_round=game["match_round"], venue=game["venue"],
                    ncaa_tournament=game["ncaa_tournament"], season_year=game["season_year"],
                )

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


def _load(sports: list[Sport], date_key: str, selected_date: date, *, include_rounds: bool = False) -> tuple[list[dict], set[Sport], set[Sport]]:
    return _collect_scores(_submit_scores(sports, date_key), selected_date, include_rounds=include_rounds)


def _submit_scores(sports, date_key):
    return {sport: pool.submit(_scoreboard, sport, date_key) for sport in sports}


def _collect_scores(futures, selected_date, *, include_rounds=False):
    cards = []
    stale = set()
    unavailable = set()
    for sport, future in futures.items():
        try:
            snapshot = future.result()
            cards.extend(_cards(sport, snapshot.data, selected_date, include_rounds=include_rounds))
            if snapshot.stale:
                stale.add(sport)
        except (HTTPException, TypeError, ValueError, AttributeError) as exc:
            logger.warning("Could not load %s for Live Now (%s)", sport, type(exc).__name__)
            unavailable.add(sport)
    return cards, stale, unavailable


def get_day_slate(sports: list[Sport], selected_date: date) -> dict:
    sports = list(dict.fromkeys(sports))
    cards, stale, unavailable = _load(sports, selected_date.strftime("%Y%m%d"), selected_date, include_rounds=True)
    if len(unavailable) == len(sports):
        raise HTTPException(status_code=502, detail="Scores are temporarily unavailable.")
    order = {"in": 0, "pre": 1, "post": 2}
    cards.sort(key=lambda card: (order.get(card["state"], 3), card["start"] or ""))
    return {
        "games": cards,
        "stale_sports": [sport for sport in sports if sport in stale],
        "unavailable_sports": [sport for sport in sports if sport in unavailable],
    }


def _live_probability(card: dict) -> dict | None:
    sport = card["sport"]
    event_id = str(card["id"])
    try:
        if sport == "mlb":
            return (get_mlb_game_summary(event_id, ttl=4) or {}).get("win_probability")
        side_by_id = {card[f"{side}_team_id"]: side for side in ("away", "home") if card[f"{side}_team_id"]}
        summary = get_game_summary(sport, event_id, "in", side_by_id)
        return None if summary.stale else summary.data.get("win_probability")
    except (requests.RequestException, TypeError, ValueError, AttributeError) as exc:
        logger.debug("Live probability unavailable for %s %s (%s)", sport, event_id, type(exc).__name__)
        return None


def _refresh_probability(key: tuple, card: dict) -> None:
    probability = None
    try:
        probability = _live_probability(card)
    finally:
        with probability_lock:
            now = monotonic()
            # Cache entries are (last checked, probability, when that probability was fetched).
            _, previous, previous_at = probability_cache.get(key, (None, None, None))
            if probability is None and previous is not None:
                probability_cache[key] = (now, previous, previous_at)
            else:
                probability_cache[key] = (now, probability, now)
            probability_pending.remove(key)


def _rank_probabilities(cards: list[dict]) -> dict:
    now = monotonic()
    probabilities = {}
    with probability_lock:
        for key, (checked, _, _) in list(probability_cache.items()):
            if now - checked >= PROBABILITY_MAX_AGE_SECONDS:
                del probability_cache[key]

        refresh = {}
        for card in cards:
            key = (card["sport"], card["id"])
            cached = probability_cache.get(key)
            if cached is not None:
                checked, probability, fetched = cached
                if probability is not None and now - fetched < PROBABILITY_MAX_AGE_SECONDS:
                    probabilities[key] = probability
                if now - checked < PROBABILITY_REFRESH_SECONDS:
                    continue
            if key not in probability_pending:
                refresh[key] = (cached is not None, card)

        # Give games without a cached result a turn before refreshing known games.
        ordered = sorted(refresh, key=lambda key: refresh[key][0])
        for key in ordered[:PROBABILITY_MAX_PENDING - len(probability_pending)]:
            probability_pending.add(key)
            probability_pool.submit(_refresh_probability, key, refresh[key][1])
    return probabilities


def _sort_live(cards: list[dict]) -> list[dict]:
    def score_margin(card: dict) -> float:
        away, home = card.get("away_score"), card.get("home_score")
        return abs(home - away) if home is not None and away is not None else float("inf")

    def phase(card: dict) -> int:
        sport = card["sport"]
        threshold = LATE_PERIOD.get(sport)
        if threshold is None:
            return 4
        period = card.get("period")
        if not isinstance(period, int):
            return 3
        final_period = REGULATION_PERIODS.get(sport)
        if final_period is not None:
            if period > final_period:
                return 0
            clock = card.get("clock")
            if period == final_period and isinstance(clock, (int, float)) and 0 < clock < 120:
                if score_margin(card) <= CLOSE_MARGIN[sport]:
                    return 1
        return 2 if period >= threshold else 3

    probability_candidates = []
    for group in range(4):
        candidates = [card for card in cards if phase(card) == group]
        if len(candidates) > 1:
            probability_candidates.extend(card for card in candidates if card["sport"] != "mch")
    probabilities = _rank_probabilities(probability_candidates)

    def closeness(card: dict, probability: dict | None) -> int:
        """0 for a toss-up, 1 for competitive, 2 for lopsided."""
        if probability:
            gap = abs(probability["home"] - probability["away"])
            return 0 if gap <= TOSS_UP_PROBABILITY_GAP else 1 if gap <= COMPETITIVE_PROBABILITY_GAP else 2
        margin = score_margin(card)
        sport = card["sport"]
        return 0 if margin <= TOSS_UP_MARGIN.get(sport, 1) else 1 if margin <= COMPETITIVE_MARGIN.get(sport, 2) else 2

    def sort_key(card: dict) -> tuple:
        probability = probabilities.get((card["sport"], card["id"]))
        start = _start_time(card.get("start")) or datetime.max.replace(tzinfo=timezone.utc)
        # Within a group, games keep a fixed order by start time instead of trading places
        # every time the win probability moves a point.
        return phase(card), probability is None, closeness(card, probability), start, card["sport"], str(card["id"])

    for card in cards:
        # Overtime and close finishes may jump to the top of Live Now right away.
        card["urgent"] = phase(card) <= 1
    return sorted(cards, key=sort_key)


def _upcoming_window(
    sports: list[Sport], selected_date: date, now: datetime, eligible,
    today_cards: list[dict], stale: set[Sport], unavailable: set[Sport],
    *, limit: int | None = UPCOMING_LIMIT, lookahead_days: int = LOOKAHEAD_DAYS, include_today: bool = True,
) -> list[dict]:
    lookahead = min(lookahead_days, (date.max - selected_date).days)
    end_date = selected_date + timedelta(days=lookahead)

    def scheduled(cards: list[dict]) -> list[dict]:
        return [
            card for card in cards
            if card["state"] == "pre" and (start := _start_time(card["start"])) is not None
            and start >= now and selected_date <= start.astimezone(TZ).date() <= end_date
            and (include_today or card["date"] > selected_date.isoformat())
            and eligible(card)
        ]

    upcoming = scheduled(today_cards)
    if lookahead and (limit is None or len(upcoming) < limit):
        start_date = selected_date + timedelta(days=1)
        # These college feeds can truncate a month, so load them one day at a time.
        daily_sports = [sport for sport in sports if sport in ("cfb", "cbb")]
        other_sports = [sport for sport in sports if sport not in daily_sports]
        months = list(dict.fromkeys((start_date.strftime("%Y%m"), end_date.strftime("%Y%m"))))
        if limit is None:
            # Favorites needs the whole window. Overlap date lookups and return them together.
            dates = [selected_date + timedelta(days=offset) for offset in range(1, lookahead + 1)]
            queries = [(daily_sports, day.strftime("%Y%m%d"), day) for day in dates if daily_sports]
            queries.extend((other_sports, month, start_date) for month in months if other_sports)
            with ThreadPoolExecutor(max_workers=4) as schedule_pool:
                for cards, cached, missing in schedule_pool.map(lambda query: _load(*query), queries):
                    upcoming.extend(scheduled(cards))
                    stale.update(cached)
                    unavailable.update(missing)
            unique = {(card["sport"], card["id"]): card for card in upcoming}
            return sorted(unique.values(), key=lambda card: _start_time(card["start"]))

        for month in months:
            later, later_stale, later_unavailable = _load(other_sports, month, start_date)
            upcoming.extend(scheduled(later))
            stale.update(later_stale)
            unavailable.update(later_unavailable)

        for offset in range(1, lookahead + 1):
            if not daily_sports:
                break
            day = selected_date + timedelta(days=offset)
            earlier = {(card["sport"], card["id"]) for card in upcoming if card["date"] < day.isoformat()}
            if len(earlier) >= limit:
                break
            later, later_stale, later_unavailable = _load(daily_sports, day.strftime("%Y%m%d"), day)
            upcoming.extend(scheduled(later))
            stale.update(later_stale)
            unavailable.update(later_unavailable)
            daily_sports = [sport for sport in daily_sports if sport not in later_unavailable]

    unique = {(card["sport"], card["id"]): card for card in upcoming}
    return sorted(unique.values(), key=lambda card: _start_time(card["start"]))[:limit]


def get_favorites_slate(
    favorites: list[tuple[Sport, str]], *, saved_games: Sequence[tuple[Sport, str, date]] = (),
    now: datetime | None = None, window: FavoritesWindow = "all",
) -> dict:
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(TZ).date()
    yesterday = today - timedelta(days=1)
    first_result_date, last_result_date = yesterday.isoformat(), today.isoformat()
    interests: dict[Sport, set[str]] = {}
    for sport, team_id in favorites:
        interests.setdefault(sport, set()).add(team_id)

    def eligible(card: dict) -> bool:
        ids = interests.get(card["sport"], ())
        return "" in ids or any(card.get(side + "_team_id") in ids for side in ("home", "away"))

    saved_by_date: dict[date, dict[Sport, set[str]]] = {}
    for sport, event_id, game_date in saved_games:
        if sport == "pga" or game_date < yesterday:
            continue
        if (window == "recent" and game_date > today) or (window == "later" and game_date <= today):
            continue
        saved_by_date.setdefault(game_date, {}).setdefault(sport, set()).add(event_id)

    stale: set[Sport] = set()
    unavailable: set[Sport] = set()
    today_cards = []
    recent = {}
    saved = []

    def load_date(day, sports):
        return _load(sports, day.strftime("%Y%m%d"), day)

    def collect_saved(cards, ids):
        return [card for card in cards if str(card["id"]) in ids.get(card["sport"], ())]

    pending = {}
    if window != "later":
        # Queue both dates on the existing bounded feed pool before waiting for either.
        for day in (yesterday, today):
            ids = saved_by_date.pop(day, {})
            sports = list(dict.fromkeys((*interests, *ids)))
            pending[day] = ids, _submit_scores(sports, day.strftime("%Y%m%d"))

    # Fetch the lookahead while recent feeds are in flight, then merge once.
    upcoming = _upcoming_window(
        list(interests), today, now, eligible, [], stale, unavailable, limit=None,
        lookahead_days=0 if window == "recent" else LOOKAHEAD_DAYS, include_today=window != "later",
    )
    for day, (ids, futures) in pending.items():
        cards, cached, missing = _collect_scores(futures, day)
        stale.update(cached)
        unavailable.update(missing)
        matched = [card for card in cards if eligible(card)]
        saved.extend(collect_saved(cards, ids))
        if day == today:
            today_cards = matched
        for card in matched:
            if first_result_date <= card["date"] <= last_result_date:
                recent[(card["sport"], card["id"])] = card
    if today_cards:
        upcoming.extend(_upcoming_window(
            list(interests), today, now, eligible, today_cards, stale, unavailable, limit=None, lookahead_days=0,
        ))
    if saved_by_date:
        def load_saved(entry):
            day, ids = entry
            cards, cached, missing = load_date(day, list(ids))
            return collect_saved(cards, ids), cached, missing

        with ThreadPoolExecutor(max_workers=4) as saved_pool:
            for cards, cached, missing in saved_pool.map(load_saved, saved_by_date.items()):
                saved.extend(cards)
                stale.update(cached)
                unavailable.update(missing)

    def merge(cards, state):
        return list({(card["sport"], card["id"]): card
                     for card in (*cards, *saved) if card["state"] == state}.values())

    live = merge(recent.values(), "in")
    upcoming = sorted(merge(upcoming, "pre"), key=lambda card: (card["date"], _start_time(card["start"]) or now))
    results = sorted(
        (card for card in merge(recent.values(), "post") if first_result_date <= card["date"] <= last_result_date),
        key=lambda card: (card["date"], card["start"] or ""), reverse=True,
    )
    return {
        "date": last_result_date, "live": live, "upcoming": upcoming, "results": results, "lookahead_days": LOOKAHEAD_DAYS,
        "stale_sports": [sport for sport in SPORTS if sport in stale],
        "unavailable_sports": [sport for sport in SPORTS if sport in unavailable],
    }


def get_live_slate(
    sports: list[Sport], selected_date: date, *, now: datetime | None = None, major_only: bool = False,
) -> dict:
    volleyball_teams = {}

    def eligible(card: dict) -> bool:
        if not major_only:
            return True
        sport = card["sport"]
        if sport == "wvb":
            if card["ncaa_tournament"]:
                return True
            season = card["season_year"] or selected_date.year
            if season not in volleyball_teams:
                rosters = [pool.submit(get_volleyball_conference_teams, season, group) for group in VOLLEYBALL_MAJOR_GROUPS]
                try:
                    volleyball_teams[season] = frozenset().union(*(roster.result() for roster in rosters))
                except (requests.RequestException, ValueError) as exc:
                    logger.warning("Volleyball conference rosters unavailable for %s (%s)", season, type(exc).__name__)
                    volleyball_teams[season] = None
            teams = volleyball_teams[season]
            return teams is None or card["away_team_id"] in teams or card["home_team_id"] in teams
        conferences = MAJOR_CONFERENCES.get(sport)
        return conferences is None or any(
            card.get(f"{side}_conference_id") in conferences
            or (sport == "cfb" and card.get(f"{side}_team_id") == NOTRE_DAME_TEAM_ID)
            for side in ("away", "home")
        )

    now = now or datetime.now(timezone.utc)
    sports = list(dict.fromkeys(sports))
    today_cards, stale, unavailable = _load(sports, selected_date.strftime("%Y%m%d"), selected_date)
    if len(unavailable) == len(sports):
        raise HTTPException(status_code=502, detail="Scores are temporarily unavailable.")

    live = _sort_live([card for card in today_cards if card["state"] == "in" and eligible(card)])
    upcoming = []
    if not live:
        upcoming = _upcoming_window(sports, selected_date, now, eligible, today_cards, stale, unavailable)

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
