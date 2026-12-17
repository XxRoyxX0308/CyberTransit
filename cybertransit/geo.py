"""Geographic helpers: distances and polyline math on the WGS84 sphere.

Kept dependency-free (pure math) so every component — the ETA engine, the
snapshot generator, and the map-matching defense — shares one implementation.
"""

from __future__ import annotations

import math
from typing import Iterable, Sequence

EARTH_RADIUS_M = 6_371_000.0
Point = tuple[float, float]  # (lat, lon) in degrees


def haversine_m(a: Point, b: Point) -> float:
    """Great-circle distance between two (lat, lon) points, in metres."""
    lat1, lon1 = a
    lat2, lon2 = b
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    h = (
        math.sin(dphi / 2) ** 2
        + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    )
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(h)))


def _local_xy(point: Point, origin: Point) -> tuple[float, float]:
    """Project a lat/lon point to local east/north metres about an origin.

    An equirectangular approximation is accurate to well under a metre across a
    single bus route and keeps the segment math simple and fast.
    """
    lat, lon = point
    lat0, lon0 = origin
    x = math.radians(lon - lon0) * math.cos(math.radians(lat0)) * EARTH_RADIUS_M
    y = math.radians(lat - lat0) * EARTH_RADIUS_M
    return x, y


def point_to_segment_m(p: Point, a: Point, b: Point) -> float:
    """Perpendicular distance (metres) from point ``p`` to segment ``a``-``b``."""
    ax, ay = _local_xy(a, a)
    bx, by = _local_xy(b, a)
    px, py = _local_xy(p, a)

    dx, dy = bx - ax, by - ay
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq == 0.0:
        return math.hypot(px - ax, py - ay)

    t = ((px - ax) * dx + (py - ay) * dy) / seg_len_sq
    t = max(0.0, min(1.0, t))
    cx, cy = ax + t * dx, ay + t * dy
    return math.hypot(px - cx, py - cy)


def distance_to_polyline_m(p: Point, polyline: Sequence[Point]) -> float:
    """Shortest distance (metres) from ``p`` to a polyline of ≥1 points."""
    if not polyline:
        raise ValueError("polyline must contain at least one point")
    if len(polyline) == 1:
        return haversine_m(p, polyline[0])
    return min(
        point_to_segment_m(p, polyline[i], polyline[i + 1])
        for i in range(len(polyline) - 1)
    )


def polyline_length_m(polyline: Sequence[Point]) -> float:
    """Total length of a polyline, in metres."""
    return sum(
        haversine_m(polyline[i], polyline[i + 1])
        for i in range(len(polyline) - 1)
    )


def interpolate(a: Point, b: Point, t: float) -> Point:
    """Linear interpolation between two points (t in [0, 1])."""
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


def point_at_distance(polyline: Sequence[Point], dist_m: float) -> Point:
    """Point located ``dist_m`` metres along a polyline from its start."""
    if not polyline:
        raise ValueError("polyline must contain at least one point")
    if dist_m <= 0:
        return polyline[0]
    travelled = 0.0
    for i in range(len(polyline) - 1):
        seg = haversine_m(polyline[i], polyline[i + 1])
        if travelled + seg >= dist_m:
            t = 0.0 if seg == 0 else (dist_m - travelled) / seg
            return interpolate(polyline[i], polyline[i + 1], t)
        travelled += seg
    return polyline[-1]


def project_onto_polyline(p: Point, polyline: Sequence[Point]) -> tuple[float, float]:
    """Project ``p`` onto a polyline.

    Returns ``(offset_m, cross_track_m)`` where ``offset_m`` is the distance from
    the polyline start to the closest point, and ``cross_track_m`` is the
    perpendicular distance from ``p`` to the polyline. Used by both the ETA engine
    (how far along the route a bus is) and the map-matching defense (how far off
    the route a report sits).
    """
    if len(polyline) < 2:
        raise ValueError("polyline must contain at least two points")

    best_cross = float("inf")
    best_offset = 0.0
    base = 0.0
    for i in range(len(polyline) - 1):
        a, b = polyline[i], polyline[i + 1]
        seg_len = haversine_m(a, b)
        ax, ay = _local_xy(a, a)
        bx, by = _local_xy(b, a)
        px, py = _local_xy(p, a)
        dx, dy = bx - ax, by - ay
        seg_sq = dx * dx + dy * dy
        t = 0.0 if seg_sq == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg_sq))
        cx, cy = ax + t * dx, ay + t * dy
        cross = math.hypot(px - cx, py - cy)
        if cross < best_cross:
            best_cross = cross
            best_offset = base + t * seg_len
        base += seg_len
    return best_offset, best_cross


def bearing_deg(a: Point, b: Point) -> float:
    """Initial compass bearing (degrees, 0=N) from point ``a`` to point ``b``."""
    lat1, lat2 = math.radians(a[0]), math.radians(b[0])
    dlon = math.radians(b[1] - a[1])
    x = math.sin(dlon) * math.cos(lat2)
    y = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(dlon)
    return (math.degrees(math.atan2(x, y)) + 360.0) % 360.0


def destination_point(p: Point, bearing_deg_: float, dist_m: float) -> Point:
    """Point reached by travelling ``dist_m`` metres from ``p`` on ``bearing_deg_``."""
    lat1 = math.radians(p[0])
    lon1 = math.radians(p[1])
    br = math.radians(bearing_deg_)
    dr = dist_m / EARTH_RADIUS_M
    lat2 = math.asin(
        math.sin(lat1) * math.cos(dr) + math.cos(lat1) * math.sin(dr) * math.cos(br)
    )
    lon2 = lon1 + math.atan2(
        math.sin(br) * math.sin(dr) * math.cos(lat1),
        math.cos(dr) - math.sin(lat1) * math.sin(lat2),
    )
    return (math.degrees(lat2), math.degrees(lon2))


def total_route_distance(points: Iterable[Point]) -> float:
    """Convenience wrapper around :func:`polyline_length_m` for any iterable."""
    return polyline_length_m(list(points))
