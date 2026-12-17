"""Route map-matching defense.

A genuine Route 307 bus is always on (or within GPS error of) the route polyline.
This check rejects any report whose perpendicular (cross-track) distance to the
route exceeds a tolerance. It is what catches the stealth-drift attack: each drift
step is slow and inside the geofence, but the accumulated cross-track error
eventually leaves the road.
"""

from __future__ import annotations

from ..geo import Point, distance_to_polyline_m


class MapMatcher:
    def __init__(self, polyline: list[Point], max_offroute_m: float):
        self.polyline = polyline
        self.max_offroute_m = max_offroute_m

    def check(self, payload: dict) -> tuple[bool, str]:
        d = distance_to_polyline_m((payload["lat"], payload["lon"]), self.polyline)
        if d > self.max_offroute_m:
            return False, f"off_route({d:.0f}m)"
        return True, "ok"
