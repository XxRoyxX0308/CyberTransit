"""Tests for the plausibility checks."""

from cybertransit.config import Geofence
from cybertransit.security.plausibility import PlausibilityChecker

GEO = Geofence()
ALLOWED = ("in_service", "at_stop", "service_suspended")


def _checker() -> PlausibilityChecker:
    return PlausibilityChecker(max_speed_kmh=90.0, geofence=GEO, allowed_status=ALLOWED)


def _p(lat=25.0417, lon=121.5436, speed=24.0, status="in_service", bus="307-A"):
    return {"bus_id": bus, "lat": lat, "lon": lon, "speed_kmh": speed, "status": status}


def test_static_rejects_bad_status():
    ok, reason = _checker().check_static(_p(status="teleporting"))
    assert not ok and reason == "status_not_allowed"


def test_static_rejects_overspeed():
    ok, reason = _checker().check_static(_p(speed=850.0))
    assert not ok and reason == "reported_speed_over_limit"


def test_static_rejects_outside_geofence():
    ok, reason = _checker().check_static(_p(lat=22.63, lon=120.30))  # Kaohsiung
    assert not ok and reason == "outside_geofence"


def test_static_accepts_normal():
    ok, _ = _checker().check_static(_p())
    assert ok


def test_dynamic_first_report_ok():
    ok, _ = _checker().check_dynamic(_p(), now=1000.0)
    assert ok


def test_dynamic_rejects_teleport():
    c = _checker()
    c.commit(_p(lat=25.0417, lon=121.5436), now=1000.0)
    # ~300 km away 3 s later -> impossible implied speed
    ok, reason = c.check_dynamic(_p(lat=22.63, lon=120.30), now=1003.0)
    assert not ok and reason.startswith("implied_speed_over_limit")


def test_dynamic_rejects_speed_mismatch():
    c = _checker()
    c.commit(_p(lat=25.0417, lon=121.5436), now=1000.0)
    # moved ~18 m in 3 s (~22 km/h) but reports 2 km/h -> poisoning
    ok, reason = c.check_dynamic(
        _p(lat=25.04186, lon=121.5436, speed=2.0), now=1003.0
    )
    assert not ok and reason.startswith("speed_mismatch")


def test_dynamic_accepts_consistent():
    c = _checker()
    c.commit(_p(lat=25.0417, lon=121.5436), now=1000.0)
    ok, _ = c.check_dynamic(_p(lat=25.04186, lon=121.5436, speed=21.0), now=1003.0)
    assert ok
