"""Per-bus motion timing: how much time could a position change really have taken?

A feed such as TDX is sampled, not continuous. It repeats a bus's last position
until a new fix arrives, and it can go quiet for tens of seconds. Dividing a jump by
"time since the last report" then invents impossible speeds for honest buses.

The tracker keeps the bus's last accepted *fix* (a position that changed) and bounds
the time the next move can have taken:

* ``dt_min``: since the current position was last seen;
* ``dt_max``: since the current position was first seen, plus any silence before it,
  because the bus may have reached it at any moment of that silence.

On a steady feed the two are equal, so the checks stay as strict as before. Only
accepted reports move the reference, so an attacker cannot shift it.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

from ..geo import haversine_m

SAME_FIX_M = 0.5  # closer than this is a repeat of the same fix, not a move


@dataclass(frozen=True)
class Motion:
    moved: bool
    dist_m: float
    dt_min: float
    dt_max: float

    @property
    def timing_error_s(self) -> float:
        return self.dt_max - self.dt_min


@dataclass
class _Track:
    lat: float
    lon: float
    first_seen: float
    last_seen: float
    silence_s: float  # unexplained quiet time just before ``first_seen``


class MotionTracker:
    def __init__(self, nominal_interval_s: float, max_silence_s: float):
        self.nominal_interval_s = nominal_interval_s
        self.max_silence_s = max_silence_s
        self._tracks: dict[str, _Track] = {}
        self._lock = threading.Lock()

    def observe(self, payload: dict, now: float) -> Motion | None:
        """Timing bounds for this report, or ``None`` for a bus not seen before."""
        with self._lock:
            tr = self._tracks.get(payload["bus_id"])
            if tr is None:
                return None
            dist = haversine_m((tr.lat, tr.lon), (payload["lat"], payload["lon"]))
            return Motion(
                moved=dist > SAME_FIX_M,
                dist_m=dist,
                dt_min=max(0.0, now - tr.last_seen),
                dt_max=max(0.0, now - tr.first_seen) + tr.silence_s,
            )

    def commit(self, payload: dict, now: float) -> None:
        with self._lock:
            tr = self._tracks.get(payload["bus_id"])
            if tr is None:
                silence = 0.0
            else:
                dist = haversine_m((tr.lat, tr.lon), (payload["lat"], payload["lon"]))
                if dist <= SAME_FIX_M:
                    tr.last_seen = now
                    return
                quiet = now - tr.last_seen - self.nominal_interval_s
                silence = min(max(0.0, quiet), self.max_silence_s)
            self._tracks[payload["bus_id"]] = _Track(
                payload["lat"], payload["lon"], now, now, silence
            )

    def reset(self) -> None:
        with self._lock:
            self._tracks.clear()
