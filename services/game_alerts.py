"""Game alerts for favorite teams and saved games: starting soon, close late, and final.

A background task checks the scoreboards of the sports people follow about once a minute.
Each alert is recorded before it is sent, so it goes out at most once per game and account,
even after a restart or with several server workers.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from fastapi.concurrency import run_in_threadpool
from sqlalchemy.exc import SQLAlchemyError

from services.accounts import AccountStore
from services.apple_push import ApplePush
from services.slate import CLOSE_MARGIN, REGULATION_PERIODS, _load, _start_time
from utils.dates import TZ


logger = logging.getLogger(__name__)
CHECK_INTERVAL_SECONDS = 60
START_WINDOW = timedelta(minutes=15)
# Last five minutes of regulation, or any overtime.
CLOSE_CLOCK_SECONDS = 300
# Baseball: ninth inning or later within one run.
BASEBALL_LATE_INNING = 9
FINAL_MAX_AGE = timedelta(hours=18)


def _margin(card: dict) -> float:
    away, home = card.get("away_score"), card.get("home_score")
    return abs(home - away) if isinstance(home, (int, float)) and isinstance(away, (int, float)) else float("inf")


def is_close_late(card: dict) -> bool:
    sport, period = card["sport"], card.get("period")
    if not isinstance(period, int):
        return False
    if sport == "mlb":
        return period >= BASEBALL_LATE_INNING and _margin(card) <= 1
    final_period = REGULATION_PERIODS.get(sport)
    if final_period is None:
        return False
    if period > final_period:
        return True
    clock = card.get("clock")
    return (period == final_period and isinstance(clock, (int, float)) and 0 < clock <= CLOSE_CLOCK_SECONDS
            and _margin(card) <= CLOSE_MARGIN[sport])


def alert_kinds(card: dict, now: datetime) -> set[str]:
    state = card.get("state")
    start = _start_time(card.get("start"))
    if state == "pre":
        return {"start"} if start and now < start <= now + START_WINDOW else set()
    if state == "in":
        return {"close"} if is_close_late(card) else set()
    if state == "post" and start and now - FINAL_MAX_AGE <= start <= now:
        return {"final"}
    return set()


def _score_line(card: dict) -> str:
    return f"{card.get('away')} {card.get('away_score')}, {card.get('home')} {card.get('home_score')}"


def alert_message(kind: str, card: dict, now: datetime) -> dict:
    detail = (card.get("detail") or "").strip()
    if kind == "start":
        start = _start_time(card.get("start")) or now
        minutes = max(1, round((start - now).total_seconds() / 60))
        network = card.get("network")
        body = f"Starts in {minutes} min" + (f" on {network}" if network else "")
        return {"title": card["title"], "body": body}
    if kind == "close":
        return {"title": "Close game: " + card["title"], "body": _score_line(card) + (f" · {detail}" if detail else "")}
    suffix = f" ({detail})" if detail and detail.lower() != "final" else ""
    return {"title": "Final" + suffix, "body": _score_line(card)}


def _follows(entry: dict, card: dict) -> bool:
    sport = card["sport"]
    if (sport, str(card["id"])) in entry["games"]:
        return True
    return any((sport, str(card.get(side + "_team_id"))) in entry["teams"] for side in ("away", "home"))


def load_alert_cards(sports: list[str], now: datetime) -> list[dict]:
    """Yesterday's and today's games, so games past midnight Eastern still count."""
    today = now.astimezone(TZ).date()
    cards = {}
    for day in (today - timedelta(days=1), today):
        loaded, _, _ = _load(sports, day.strftime("%Y%m%d"), day)
        for card in loaded:
            cards[(card["sport"], str(card["id"]))] = card
    return list(cards.values())


class GameAlertWatcher:
    def __init__(self, store: AccountStore, push: ApplePush, load_cards=load_alert_cards):
        self.store = store
        self.push = push
        self.load_cards = load_cards

    async def run_once(self, now: datetime | None = None) -> int:
        now = now or datetime.now(timezone.utc)
        audience = await run_in_threadpool(self.store.alert_audience)
        if not audience:
            return 0
        sports = sorted({sport for entry in audience for sport, _ in (*entry["teams"], *entry["games"])} - {"pga"})
        if not sports:
            return 0
        cards = await run_in_threadpool(self.load_cards, sports, now)
        sent = 0
        for card in cards:
            followers = [entry for entry in audience if _follows(entry, card)]
            if not followers:
                continue
            sport, event_id = card["sport"], str(card["id"])
            if card.get("state") == "in":
                # A final alert needs proof the game was live while we watched, so a deploy or
                # a new follower never sends results for games that ended earlier.
                await run_in_threadpool(self.store.claim_alert, sport, event_id, "live")
            kinds = alert_kinds(card, now)
            if "final" in kinds and not await run_in_threadpool(self.store.alert_claimed, sport, event_id, "live"):
                kinds.discard("final")
            for kind in kinds:
                message = alert_message(kind, card, now)
                payload = {"aps": {"alert": message, "sound": "default", "thread-id": f"{sport}-{event_id}"},
                           "sport": sport, "event_id": event_id}
                for entry in followers:
                    if kind not in entry["kinds"]:
                        continue
                    if not await run_in_threadpool(self.store.claim_alert, sport, event_id, kind, entry["account"]):
                        continue
                    for device_token, environment in entry["devices"]:
                        result = await self.push.send(device_token, environment, payload,
                                                      collapse_id=f"{sport}-{event_id}-{kind}")
                        if result == "sent":
                            sent += 1
                        elif result == "gone":
                            await run_in_threadpool(self.store.remove_device, device_token)
        return sent

    async def run_forever(self, interval: float = CHECK_INTERVAL_SECONDS):
        while True:
            try:
                await self.run_once()
            except SQLAlchemyError as exc:
                logger.warning("Game alerts skipped a check (%s)", type(exc).__name__)
            except Exception:
                logger.exception("Game alerts check failed")
            await asyncio.sleep(interval)
