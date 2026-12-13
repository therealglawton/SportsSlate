"""Process-local admission control for expensive public profile pages."""
from collections import OrderedDict
from math import ceil
from threading import Lock
from time import monotonic

from fastapi import HTTPException, Request


class ProfileRateLimited(HTTPException):
    def __init__(self, delay):
        self.delay = delay
        super().__init__(429, "Too many profile requests. Try again shortly.",
                         headers={"Retry-After": str(delay), "Cache-Control": "no-store"})


class ProfileLimits:
    def __init__(self):
        self.lock = Lock()
        self.clients = OrderedDict()
        self.global_bucket = (24, monotonic())
        self.active = 0

    def enter(self, host):
        with self.lock:
            now = monotonic()
            tokens, last = self.clients.get(host, (12, now))
            available = min(12, tokens + (now - last) / 6)
            total, updated = self.global_bucket
            shared = min(24, total + (now - updated))
            if available < 1 or shared < 1 or self.active >= 4:
                delay = max(1, ceil((1 - available) * 6))
                raise ProfileRateLimited(delay)
            self.global_bucket = (shared - 1, now)
            self.clients[host] = (available - 1, now)
            self.clients.move_to_end(host)
            if len(self.clients) > 4096:
                self.clients.popitem(last=False)
            self.active += 1

    def leave(self):
        with self.lock:
            self.active -= 1


limits = ProfileLimits()


async def admit_profile(request: Request):
    # Use the ASGI client resolved by the server's trusted proxy configuration.
    guard = limits
    guard.enter(request.client.host if request.client else "unknown")
    try:
        yield
    finally:
        guard.leave()
