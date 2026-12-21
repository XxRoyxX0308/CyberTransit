"""Plausibility checks.

Static (single report):
  * status must be on the allow-list,
  * reported speed must be at or under the urban ceiling,
  * coordinates must fall inside the Taipei geofence.

Dynamic (report vs the bus's last accepted fix, timed by :mod:`.motion`):
  * the speed implied by the position change must not exceed the ceiling even when
    given the longest time the move could have taken (catches teleports), and
  * the reported speed must be roughly consistent with the implied speed (catches
    ETA-average poisoning, where a moving bus lies that it is crawling).

When fixes are far apart an honest bus can drive and then stop, so one mismatch
proves nothing. Those are accumulated in two CUSUM scores instead, one for claiming
to be too slow and one for too fast: every lying fix adds one, every consistent fix
takes one away, and a bus that keeps lying is rejected once a score hits the limit.

Only accepted reports update the per-bus history, so rejected (malicious) reports
never move the reference point.
"""

from __future__ import annotations

import threading

from ..config import Geofence
from .motion import Motion, MotionTracker


class PlausibilityChecker:
    def __init__(
        self,
        max_speed_kmh: float,
        geofence: Geofence,
        allowed_status: tuple[str, ...],
        min_speed_for_ratio: float = 5.0,
        motion: MotionTracker | None = None,
        direct_check_s: float = 5.0,
        lie_limit: float = 5.0,
    ):
        self.max_speed_kmh = max_speed_kmh
        self.geofence = geofence
        self.allowed_status = set(allowed_status)
        self.min_speed_for_ratio = min_speed_for_ratio
        self.motion = motion or MotionTracker(nominal_interval_s=3.0, max_silence_s=60.0)
        self.direct_check_s = direct_check_s
        self.lie_limit = lie_limit
        self._lie_score: dict[str, tuple[float, float]] = {}  # bus -> (slow, fast)
        self._lock = threading.Lock()

    def check_static(self, payload: dict) -> tuple[bool, str]:
        if payload["status"] not in self.allowed_status:
            return False, "status_not_allowed"
        if payload["speed_kmh"] > self.max_speed_kmh:
            return False, "reported_speed_over_limit"
        if not self.geofence.contains(payload["lat"], payload["lon"]):
            return False, "outside_geofence"
        return True, "ok"

    def _judge(self, payload: dict, m: Motion | None) -> tuple[bool, bool] | None:
        """Whether the reported speed is (too slow, too fast), or None if no evidence."""
        if m is None or not m.moved or m.dt_max <= 0.2:
            return None
        average = m.dist_m / m.dt_max * 3.6
        if average < self.min_speed_for_ratio:
            return None
        quickest = m.dist_m / max(m.dt_min, 0.2) * 3.6
        reported = payload["speed_kmh"]
        return reported < 0.4 * average, reported > 2.5 * quickest

    def _next_scores(self, bus_id: str, lies: tuple[bool, bool]) -> tuple[float, float]:
        with self._lock:
            scores = self._lie_score.get(bus_id, (0.0, 0.0))
        slow, fast = (
            min(self.lie_limit, max(0.0, score + (1.0 if lie else -1.0)))
            for score, lie in zip(scores, lies)
        )
        return slow, fast

    def check_dynamic(self, payload: dict, now: float) -> tuple[bool, str]:
        m = self.motion.observe(payload, now)
        if m is None or not m.moved:
            return True, "ok"  # first report, or the feed repeating the last fix
        if m.dt_max <= 0.2:
            return True, "ok"  # too close in time to estimate a speed
        implied = m.dist_m / m.dt_max * 3.6
        if implied > self.max_speed_kmh:
            return False, f"implied_speed_over_limit({implied:.0f}kmh)"
        lies = self._judge(payload, m)
        if lies is None or not any(lies):
            return True, "ok"
        detail = f"(reported={payload['speed_kmh']},implied={implied:.0f})"
        bus_id = payload["bus_id"]
        if m.dt_max <= self.direct_check_s:
            # Caught red-handed: distrust the bus until honest reports earn it back.
            # Otherwise each rejection would age the reference fix and, a few seconds
            # later, let the same lie in under the long-gap rule.
            with self._lock:
                self._lie_score[bus_id] = tuple(
                    self.lie_limit if lie else 0.0 for lie in lies
                )
            return False, "speed_mismatch" + detail
        scores = self._next_scores(bus_id, lies)
        if any(lie and score >= self.lie_limit for lie, score in zip(lies, scores)):
            return False, "speed_lie_trend" + detail
        return True, "ok"

    def commit(self, payload: dict, now: float) -> None:
        lies = self._judge(payload, self.motion.observe(payload, now))
        if lies is not None:
            scores = self._next_scores(payload["bus_id"], lies)
            with self._lock:
                self._lie_score[payload["bus_id"]] = scores
        self.motion.commit(payload, now)

    def reset(self) -> None:
        self.motion.reset()
        with self._lock:
            self._lie_score.clear()
