"""Tests for the ETA engine and route/state model."""

from cybertransit.eta import compute_etas
from cybertransit.state import RouteModel, StateStore

# A short straight route: 3 stops ~1.1 km apart along a meridian line.
SNAPSHOT = {
    "metadata": {"route_name": "T", "direction_label": "test", "attribution": "x"},
    "route_polyline": [[25.00, 121.5], [25.01, 121.5], [25.02, 121.5]],
    "stops": [
        {"sequence": 1, "stop_id": "s1", "name_zh": "一", "name_en": "One", "lat": 25.00, "lon": 121.5},
        {"sequence": 2, "stop_id": "s2", "name_zh": "二", "name_en": "Two", "lat": 25.01, "lon": 121.5},
        {"sequence": 3, "stop_id": "s3", "name_zh": "三", "name_en": "Three", "lat": 25.02, "lon": 121.5},
    ],
}


def _store() -> tuple[RouteModel, StateStore]:
    route = RouteModel(SNAPSHOT)
    return route, StateStore(route)


def test_upstream_bus_yields_finite_eta():
    route, store = _store()
    # Bus just past stop 1, moving at 30 km/h; stop 3 is ~2.2 km ahead.
    store.apply_update("bus-1", 25.001, 121.5, 30.0, "in_service", None)
    etas = {e.sequence: e for e in compute_etas(route, store.buses())}
    assert etas[3].eta_minutes is not None
    assert etas[3].serving_bus == "bus-1"
    assert etas[3].eta_minutes > etas[2].eta_minutes  # farther stop, later ETA


def test_passed_stop_has_no_serving_bus():
    route, store = _store()
    # Bus already at the last stop: earlier stops have no upstream bus.
    store.apply_update("bus-1", 25.02, 121.5, 20.0, "in_service", None)
    etas = {e.sequence: e for e in compute_etas(route, store.buses())}
    assert etas[1].serving_bus is None
    assert etas[1].eta_minutes is None


def test_zero_speed_does_not_divide_by_zero():
    route, store = _store()
    store.apply_update("bus-1", 25.001, 121.5, 0.0, "at_stop", None)
    etas = {e.sequence: e for e in compute_etas(route, store.buses())}
    # floored speed keeps the ETA finite and capped
    assert etas[3].eta_minutes is not None
    assert etas[3].eta_minutes <= 999.0
