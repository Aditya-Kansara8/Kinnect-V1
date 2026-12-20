"""Per-visitor request limits for the public endpoints.

Every browser-tester message can call a paid model (Nebius Token Factory), so a
script hammering /api/brain could drain the credits. Each visitor (client IP,
which Render passes through with --proxy-headers) gets a fixed number of
requests per minute per bucket. Kept in memory: Render runs one instance, and a
restart simply starts the counts again.
"""

from __future__ import annotations

import time
from collections import deque
from typing import Callable


class RateLimiter:
    def __init__(self, per_minute: int, clock: Callable[[], float] = time.monotonic) -> None:
        self.per_minute = per_minute
        self.clock = clock
        self.hits: dict[str, deque[float]] = {}

    def allow(self, key: str) -> bool:
        now = self.clock()
        q = self.hits.setdefault(key, deque())
        while q and q[0] <= now - 60:
            q.popleft()
        if len(q) >= self.per_minute:
            return False
        q.append(now)
        if len(self.hits) > 10_000:  # forget idle visitors
            for k in [k for k, v in self.hits.items() if not v or v[-1] <= now - 60]:
                del self.hits[k]
        return True
