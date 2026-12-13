import logging
import sys
import time
from collections import Counter, OrderedDict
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


def _payload_size(data: Any) -> int:
    """Estimate retained JSON memory, conservatively counting shared values twice."""
    size = sys.getsizeof(data)
    if isinstance(data, dict):
        size += sum(sys.getsizeof(k) + _payload_size(v) for k, v in data.items())
    elif isinstance(data, (tuple, list)):
        size += sum(_payload_size(v) for v in data)
    return size


class SnapshotCache:
    """Share recent upstream responses and serve the last good one on a short outage."""

    def __init__(self, capacity: int = 64, max_bytes: int = 64 * 1024 * 1024, *, name=None):
        self.name = name
        self.next_report = 0
        self.capacity = capacity
        self.max_bytes = max_bytes
        self.used_bytes = 0
        self.sizes: dict[tuple, int] = {}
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
        size = _payload_size(snapshot.data)
        with self.guard:
            self.entries.pop(key, None)
            self.used_bytes -= self.sizes.pop(key, 0)
            if size > self.max_bytes:
                return
            self.entries[key] = (snapshot, retry_at)
            self.sizes[key] = size
            self.used_bytes += size
            while self.entries and (len(self.entries) > self.capacity or self.used_bytes > self.max_bytes):
                oldest, _ = self.entries.popitem(last=False)
                self.used_bytes -= self.sizes.pop(oldest)
            if self.name and time.monotonic() >= self.next_report:
                self.next_report = time.monotonic() + 60
                categories = Counter()
                for cache_key, weight in self.sizes.items():
                    # Directory keys contain search text. Only log fixed categories.
                    category = cache_key[0] if self.name in ("feeds", "explore") else self.name
                    categories[category] += weight
                logging.getLogger("uvicorn.error").info(
                    "cache_memory pool=%s entries=%d estimated_bytes=%d budget_bytes=%d categories=%s",
                    self.name, len(self.entries), self.used_bytes, self.max_bytes, dict(categories),
                )


snapshots = SnapshotCache(max_bytes=48 * 1024 * 1024, name="feeds")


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
