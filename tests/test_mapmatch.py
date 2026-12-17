"""Tests for the route map-matching defense."""

from cybertransit.geo import destination_point
from cybertransit.security.mapmatch import MapMatcher

# A segment of the Zhongxiao Rd corridor.
POLY = [(25.0417, 121.5331), (25.0417, 121.5436), (25.0417, 121.5516)]


def _p(lat, lon):
    return {"bus_id": "307-A", "lat": lat, "lon": lon, "speed_kmh": 20.0, "status": "in_service"}


def test_on_route_accepted():
    mm = MapMatcher(POLY, max_offroute_m=120.0)
    ok, _ = mm.check(_p(25.0417, 121.5436))
    assert ok


def test_off_route_rejected():
    mm = MapMatcher(POLY, max_offroute_m=120.0)
    # 200 m north of the corridor
    off = destination_point((25.0417, 121.5436), 0.0, 200.0)
    ok, reason = mm.check(_p(off[0], off[1]))
    assert not ok and reason.startswith("off_route")


def test_within_tolerance_accepted():
    mm = MapMatcher(POLY, max_offroute_m=120.0)
    near = destination_point((25.0417, 121.5436), 0.0, 80.0)  # 80 m < 120 m
    ok, _ = mm.check(_p(near[0], near[1]))
    assert ok
