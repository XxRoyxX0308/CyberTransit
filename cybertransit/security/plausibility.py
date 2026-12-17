"""Plausibility checks.

Static (single report):
  * status must be on the allow-list,
  * reported speed must be at or under the urban ceiling,
  * coordinates must fall inside the Taipei geofence.

Dynamic (report vs the bus's last accepted report):
  * the speed implied by the position change must not exceed the ceiling (catches
    teleports), and
  * the reported speed must be roughly consistent with the implied speed (catches
    ETA-average poisoning, where a moving bus lies that it is crawling).

Only accepted reports update the per-bus history, so rejected (malicious) reports
never move the reference point.
"""

from __future__ import annotations

import threading

from ..config import Geofence
from ..geo import haversine_m


class PlausibilityChecker:
    def __init__(
        self,
        max_speed_kmh: float,
        geofence: Geofence,
        allowed_status: tuple[str, ...],
        min_speed_for_ratio: float = 5.0,
    ):
        self.max_speed_kmh = max_speed_kmh
        self.geofence = geofence
        self.allowed_status = set(allowed_status)
        self.min_speed_for_ratio = min_speed_for_ratio
        self._last: dict[str, tuple[float, float, float]] = {}  # bus -> (lat, lon, t)
        self._lock = threading.Lock()

    def check_static(self, payload: dict) -> tuple[bool, str]:
        if payload["status"] not in self.allowed_status:
            return False, "status_not_allowed"
        if payload["speed_kmh"] > self.max_speed_kmh:
            return False, "reported_speed_over_limit"
        if not self.geofence.contains(payload["lat"], payload["lon"]):
            return False, "outside_geofence"
        return True, "ok"

    def check_dynamic(self, payload: dict, now: float) -> tuple[bool, str]:
        with self._lock:
            last = self._last.get(payload["bus_id"])
        if last is None:
            return True, "ok"  # first report for this bus; nothing to compare
        lat0, lon0, t0 = last
        dt = now - t0
        if dt <= 0.2:
            return True, "ok"  # too close in time to estimate a speed
        dist = haversine_m((lat0, lon0), (payload["lat"], payload["lon"]))
        implied = dist / dt * 3.6
        if implied > self.max_speed_kmh:
            return False, f"implied_speed_over_limit({implied:.0f}kmh)"
        reported = payload["speed_kmh"]
        if implied >= self.min_speed_for_ratio and (
            reported < 0.4 * implied or reported > 2.5 * implied
        ):
            return False, f"speed_mismatch(reported={reported},implied={implied:.0f})"
        return True, "ok"

    def commit(self, payload: dict, now: float) -> None:
        with self._lock:
            self._last[payload["bus_id"]] = (payload["lat"], payload["lon"], now)

    def reset(self) -> None:
        with self._lock:
            self._last.clear()
