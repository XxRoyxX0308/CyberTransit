"""Sliding-window rate limiter with bounded memory (port of ``security/ratelimit.py``).

``ready`` and ``add`` are separate so that a request over one limit is not counted
against another; only admitted requests can then create entries.
"""


class RateLimiter:
    def __init__(self, max_requests, window_ms):
        self.max_requests = max_requests
        self.window_ms = window_ms
        self._hits = {}  # key -> times of recent requests, at most max_requests
        self._next_prune = 0

    def _drop_old(self, hits, now):
        cutoff = now - self.window_ms
        while hits and hits[0] < cutoff:
            hits.pop(0)

    def ready(self, key, now):
        if now >= self._next_prune:
            self._next_prune = now + self.window_ms
            for k in list(self._hits):
                self._drop_old(self._hits[k], now)
                if not self._hits[k]:
                    del self._hits[k]
        hits = self._hits.get(key)
        if hits is None:
            return True
        self._drop_old(hits, now)
        return len(hits) < self.max_requests

    def add(self, key, now):
        self._hits.setdefault(key, []).append(now)

    def allow(self, key, now):
        if not self.ready(key, now):
            return False
        self.add(key, now)
        return True

    def reset(self):
        self._hits.clear()
