"""Tests for the Kalman physics anomaly detector."""

from cybertransit.geo import destination_point, point_at_distance
from cybertransit.security.kalman import KalmanBank

POLY = [(25.0417, 121.5331), (25.0417, 121.5436), (25.0417, 121.5516)]


def _p(lat, lon, speed=21.0):
    return {"bus_id": "307-A", "lat": lat, "lon": lon, "speed_kmh": speed, "status": "in_service"}


def _converge(kb: KalmanBank, t0: float) -> tuple[float, float]:
    """Feed several on-route reports to converge the filter; return (last_offset, t)."""
    t = t0
    off = 0.0
    for _ in range(6):
        lat, lon = point_at_distance(POLY, off)
        kb.commit(_p(lat, lon), t)
        off += 18.0  # ~22 km/h over 3 s
        t += 3.0
    return off, t


def test_first_report_accepted():
    kb = KalmanBank(POLY[0])
    ok, _ = kb.check(_p(*POLY[0]), now=1000.0)
    assert ok


def test_consistent_motion_accepted():
    kb = KalmanBank(POLY[0])
    off, t = _converge(kb, 1000.0)
    lat, lon = point_at_distance(POLY, off)
    ok, _ = kb.check(_p(lat, lon), now=t)
    assert ok


def test_large_jump_rejected():
    kb = KalmanBank(POLY[0])
    off, t = _converge(kb, 1000.0)
    base = point_at_distance(POLY, off)
    # 70 m lateral hop in 3 s: under 90 km/h and < 120 m off-route, but physically
    # inconsistent with the tracked trajectory.
    jump = destination_point(base, 0.0, 70.0)
    ok, reason = kb.check(_p(jump[0], jump[1], speed=84.0), now=t)
    assert not ok and reason.startswith("physics_anomaly")
