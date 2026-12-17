"""ETA engine.

For each stop, the estimated time of arrival is the remaining along-route
distance to the nearest upstream bus divided by that bus's recent average speed
(haversine geometry via the projected route offset).

Note: the core engine trusts the *reported* ``speed_kmh``, averaged over recent
reports. This is deliberate — it is exactly what the ETA-poisoning attack abuses,
and what the physics / plausibility defense later protects by cross-checking the
reported speed against the speed implied by position movement.
"""

from __future__ import annotations

from dataclasses import dataclass

from .state import BusState, RouteModel

MIN_SPEED_KMH = 3.0       # floor so a dwelling bus does not yield an infinite ETA
MAX_ETA_MIN = 999.0       # display ceiling
APPROACH_TOLERANCE_M = 50.0


@dataclass
class ETAResult:
    sequence: int
    stop_id: str
    name_zh: str
    name_en: str
    eta_minutes: float | None
    serving_bus: str | None


def _avg_speed_kmh(bus: BusState) -> float:
    if bus.history:
        speeds = [s for (_, _, s) in bus.history]
        avg = sum(speeds) / len(speeds)
    else:
        avg = bus.speed_kmh
    return max(avg, MIN_SPEED_KMH)


def _bus_offset(bus: BusState, route: RouteModel) -> float:
    if bus.history:
        return bus.history[-1][1]
    from .geo import project_onto_polyline

    offset, _ = project_onto_polyline(bus.point, route.polyline)
    return offset


def compute_etas(route: RouteModel, buses: list[BusState]) -> list[ETAResult]:
    """Compute an ETA for every stop on the route."""
    offsets = [(b, _bus_offset(b, route), _avg_speed_kmh(b)) for b in buses]

    results: list[ETAResult] = []
    for stop in route.stops:
        best_bus: BusState | None = None
        best_remaining = float("inf")
        best_speed = MIN_SPEED_KMH
        for bus, offset, avg in offsets:
            remaining = stop.offset_m - offset
            # upstream bus that has not yet passed this stop (small tolerance)
            if -APPROACH_TOLERANCE_M <= remaining < best_remaining:
                best_bus = bus
                best_remaining = max(0.0, remaining)
                best_speed = avg

        if best_bus is None:
            results.append(
                ETAResult(stop.sequence, stop.stop_id, stop.name_zh, stop.name_en, None, None)
            )
            continue

        speed_m_per_min = best_speed * 1000.0 / 60.0
        eta_min = min(MAX_ETA_MIN, round(best_remaining / speed_m_per_min, 1))
        results.append(
            ETAResult(
                stop.sequence,
                stop.stop_id,
                stop.name_zh,
                stop.name_en,
                eta_min,
                best_bus.bus_id,
            )
        )
    return results
