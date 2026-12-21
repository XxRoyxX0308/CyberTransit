"""Tests for replay pacing, trip IDs and stale buses."""

from cybertransit.replayer import frame_offsets, trip_id
from cybertransit.state import RouteModel, StateStore


def _frame(ts):
    return {"buses": [{"timestamp": ts}]}


def test_offsets_follow_recorded_times():
    frames = [_frame(f"2026-12-17T22:0{m}+08:00") for m in ("0:22", "0:26", "1:01")]
    assert frame_offsets(frames, 3.0) == [0.0, 4.0, 39.0]


def test_offsets_fall_back_to_fixed_interval():
    assert frame_offsets([_frame(None), _frame(None)], 3.0) == [0.0, 3.0]
    same = [_frame("2026-12-17T22:00:00+08:00")] * 3
    assert frame_offsets(same, 3.0) == [0.0, 3.0, 6.0]


def test_each_pass_is_a_new_trip():
    assert trip_id("307-A", 1) == "307-A"
    assert trip_id("307-A", 2) == "307-A/2"


def test_silent_bus_leaves_the_board():
    route = RouteModel({
        "metadata": {}, "stops": [],
        "route_polyline": [[25.0417, 121.5331], [25.0417, 121.5436]],
    })
    store = StateStore(route)
    bus = store.apply_update("old", 25.0417, 121.534, 20.0, "in_service", None)
    store.apply_update("new", 25.0417, 121.534, 20.0, "in_service", None)
    bus.received_at -= 1000.0
    assert [b.bus_id for b in store.buses()] == ["new"]
