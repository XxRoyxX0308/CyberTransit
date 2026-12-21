"""Tests for motion timing on sampled feeds, and the slow-cadence speed lie."""

from cybertransit.config import Geofence
from cybertransit.geo import destination_point
from cybertransit.security.motion import MotionTracker
from cybertransit.security.plausibility import PlausibilityChecker

START = (25.0417, 121.5331)


def _p(east_m: float, speed: float = 22.0) -> dict:
    lat, lon = destination_point(START, 90.0, east_m)
    return {"bus_id": "b", "lat": lat, "lon": lon, "speed_kmh": speed, "status": "in_service"}


def _checker() -> PlausibilityChecker:
    return PlausibilityChecker(90.0, Geofence(), ("in_service",))


def _drive(checker, step_s: float, step_m: float, speed: float, n: int) -> list[bool]:
    out = []
    for i in range(n):
        p = _p(i * step_m, speed)
        ok, _ = checker.check_dynamic(p, 1000.0 + i * step_s)
        out.append(ok)
        if ok:
            checker.commit(p, 1000.0 + i * step_s)
    return out


def test_steady_feed_has_exact_timing():
    mt = MotionTracker(3.0, 60.0)
    mt.commit(_p(0), 0.0)
    mt.commit(_p(18), 3.0)
    m = mt.observe(_p(36), 6.0)
    assert m.moved and m.dt_min == m.dt_max == 3.0


def test_repeats_do_not_restart_the_clock():
    mt = MotionTracker(3.0, 60.0)
    for t in (0.0, 3.0, 6.0):
        mt.commit(_p(0), t)
    m = mt.observe(_p(60), 9.0)
    assert m.dt_min == 3.0 and m.dt_max == 9.0


def test_silence_before_a_fix_is_counted_but_capped():
    mt = MotionTracker(3.0, 60.0)
    mt.commit(_p(0), 0.0)
    mt.commit(_p(40), 28.0)
    assert mt.observe(_p(256), 31.0).dt_max == 28.0
    mt.commit(_p(80), 1000.0)
    assert mt.observe(_p(256), 1003.0).dt_max == 63.0


def test_stale_feed_jump_accepted_but_steady_jump_rejected():
    # 216 m in 3 s: honest after 28 s of silence, impossible on a steady feed.
    stale = _checker()
    stale.commit(_p(0), 0.0)
    stale.commit(_p(40), 28.0)
    assert stale.check_dynamic(_p(256, 36.0), 31.0)[0]

    steady = _checker()
    steady.commit(_p(0), 0.0)
    steady.commit(_p(18), 3.0)
    ok, reason = steady.check_dynamic(_p(234, 36.0), 6.0)
    assert not ok and reason.startswith("implied_speed_over_limit")


def test_slow_cadence_crawl_lie_is_caught():
    # Reporting every 6 s avoids the direct comparison, but the lie adds up.
    out = _drive(_checker(), step_s=6.0, step_m=36.7, speed=2.0, n=12)
    assert not all(out) and not out[-1]
    assert out.index(False) <= 5


def test_slow_cadence_fast_lie_is_caught():
    out = _drive(_checker(), step_s=6.0, step_m=17.0, speed=80.0, n=12)
    assert not out[-1]


def test_slow_cadence_honest_bus_accepted():
    assert all(_drive(_checker(), step_s=6.0, step_m=36.7, speed=22.0, n=20))


def test_rejected_lies_do_not_age_into_acceptance():
    c = _checker()
    c.commit(_p(0), 0.0)
    for t in range(1, 40):  # 22 km/h, claims 2 km/h, one report a second
        assert not c.check_dynamic(_p(6.1 * t, 2.0), float(t))[0]


def test_distrusted_bus_recovers_after_honest_reports():
    c = _checker()
    c.commit(_p(0), 0.0)
    assert not c.check_dynamic(_p(18, 2.0), 3.0)[0]
    for i in range(2, 10):
        assert c.check_dynamic(_p(18 * i), 3.0 * i)[0]
        c.commit(_p(18 * i), 3.0 * i)
    assert c._lie_score["b"] == (0.0, 0.0)
