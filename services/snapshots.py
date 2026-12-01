import logging
import time
from collections import OrderedDict
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from threading import Lock
from typing import Any, Callable

from fastapi import HTTPException

from utils.dates import TZ

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Snapshot:
    data: Any
    fetched_at: float
    stale: bool = False

    def metadata(self) -> dict:
        return {"fetched_at": self.fetched_at, "stale": self.stale}


class SnapshotCache:
    """Share recent upstream responses and serve the last good one on a short outage."""

    def __init__(self, capacity: int = 256):
        self.capacity = capacity
        self.entries: OrderedDict[tuple, tuple[Snapshot, float]] = OrderedDict()
        self.guard = Lock()
        self.refresh_locks = [Lock() for _ in range(64)]

    def get(self, key: tuple, fetch: Callable[[], Any], ttl: int, max_stale: int = 900) -> Snapshot:
        with self.refresh_locks[hash(key) % len(self.refresh_locks)]:
            now = time.time()
            with self.guard:
                entry = self.entries.get(key)
                if entry:
                    self.entries.move_to_end(key)

            if entry:
                snapshot, retry_at = entry
                age = now - snapshot.fetched_at
                if age < ttl:
                    return snapshot
                if age <= max_stale and now < retry_at:
                    return replace(snapshot, stale=True)

            try:
                data = fetch()
            except Exception:
                if not entry or time.time() - snapshot.fetched_at > max_stale:
                    raise
                self._store(key, snapshot, time.time() + min(ttl, 10))
                logger.warning("Serving stale data for %s", key, exc_info=True)
                return replace(snapshot, stale=True)

            snapshot = Snapshot(data, time.time())
            self._store(key, snapshot)
            return snapshot

    def _store(self, key: tuple, snapshot: Snapshot, retry_at: float = 0) -> None:
        with self.guard:
            self.entries[key] = (snapshot, retry_at)
            self.entries.move_to_end(key)
            if len(self.entries) > self.capacity:
                self.entries.popitem(last=False)


snapshots = SnapshotCache()


def validate_scoreboard(payload: object) -> dict:
    if not isinstance(payload, dict) or not isinstance(payload.get("events"), list):
        raise HTTPException(status_code=502, detail="ESPN returned an invalid scoreboard.")
    return payload


def scoreboard_ttl(date_key: str = "") -> int:
    today = datetime.now(TZ).date()
    if not date_key or date_key in (today.strftime("%Y%m%d"), (today - timedelta(days=1)).strftime("%Y%m%d")):
        return 2
    if len(date_key) == 6:
        return 300
    if date_key > today.strftime("%Y%m%d"):
        return 60
    return 1800
