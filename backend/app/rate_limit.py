"""Minimal in-process rate limiting.

This protects the auth endpoints from being hammered (password guessing).
It is per-process: with several workers the effective limit is multiplied,
and serverless instances each start empty. For multi-instance deployments
move the counters to Redis (the cache module already has a client).
"""

import time
from collections import deque
from typing import Deque, Dict


class SlidingWindowLimiter:
    def __init__(self, limit: int, window_seconds: int):
        self.limit = limit
        self.window = window_seconds
        self._hits: Dict[str, Deque[float]] = {}

    def hit(self, key: str) -> int:
        """Record one attempt. Returns 0 when allowed, else seconds to wait."""
        now = time.monotonic()
        cutoff = now - self.window
        # Prune BEFORE adding a new key, and also on the rate-limited path:
        # otherwise a flood from many addresses kept every key forever.
        self._prune(cutoff)

        bucket = self._hits.setdefault(key, deque())
        while bucket and bucket[0] < cutoff:
            bucket.popleft()

        if len(bucket) >= self.limit:
            return max(1, int(bucket[0] + self.window - now) + 1)

        bucket.append(now)
        return 0

    def _prune(self, cutoff: float) -> None:
        """Drop buckets with no hit inside the window, keeping the map bounded."""
        if len(self._hits) <= 10_000:
            return
        for existing in [k for k, v in self._hits.items() if not v or v[-1] < cutoff]:
            self._hits.pop(existing, None)
        # Every bucket is still active (a real 10k-source flood): hard cap so a
        # single process cannot grow without bound.
        while len(self._hits) > 20_000:
            self._hits.pop(next(iter(self._hits)))

    def reset(self, key: str) -> None:
        self._hits.pop(key, None)


# 5 login attempts per 5 minutes per (ip, email); 20 registrations per hour per ip.
login_limiter = SlidingWindowLimiter(limit=5, window_seconds=300)
register_limiter = SlidingWindowLimiter(limit=20, window_seconds=3600)
# 5 reset link requests per 15 minutes per (ip, email); 10 confirm attempts per 15 minutes per ip.
password_reset_limiter = SlidingWindowLimiter(limit=5, window_seconds=900)
password_reset_confirm_limiter = SlidingWindowLimiter(limit=10, window_seconds=900)


def client_ip(request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"
