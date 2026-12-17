"""Sliding-window rate limiter (per client).

Keeps a deque of recent request timestamps per client key (source IP). If more
than ``max_requests`` fall inside the trailing ``window_s`` seconds, the request
is throttled. Runs first in the pipeline so a flood is shed before it can reach
the authentication layer.

The default budget is sized to comfortably pass multi-bus legitimate replay from a
single host while still shedding a high-rate flood.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque


class RateLimiter:
    def __init__(self, max_requests: int, window_s: float):
        self.max_requests = max_requests
        self.window_s = window_s
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        with self._lock:
            q = self._hits[key]
            cutoff = now - self.window_s
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= self.max_requests:
                return False
            q.append(now)
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
