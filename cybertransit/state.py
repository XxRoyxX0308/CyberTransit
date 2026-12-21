"""In-memory route model and live bus-state store.

The transport server keeps all state in memory (the lab is single-process and
loopback-only). This module loads the Route 307 snapshot into a :class:`RouteModel`
and tracks the most recent, and a short history of, each bus's reports.
"""

from __future__ import annotations

import json
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from .config import SETTINGS
from .geo import Point, project_onto_polyline


@dataclass(frozen=True)
class Stop:
    sequence: int
    stop_id: str
    name_zh: str
    name_en: str
    lat: float
    lon: float
    offset_m: float  # distance along the route polyline to this stop

    @property
    def point(self) -> Point:
        return (self.lat, self.lon)


@dataclass
class BusState:
    bus_id: str
    lat: float
    lon: float
    speed_kmh: float
    status: str
    timestamp: str | None
    received_at: float
    # recent (received_at, offset_m, speed_kmh) samples for ETA smoothing.
    history: deque = field(default_factory=lambda: deque(maxlen=10))

    @property
    def point(self) -> Point:
        return (self.lat, self.lon)


class RouteModel:
    """Static route geometry loaded from the snapshot."""

    def __init__(self, snapshot: dict):
        self.metadata: dict = snapshot["metadata"]
        self.route_name: str = self.metadata.get("route_name", SETTINGS.route_name)
        self.direction_label: str = self.metadata.get("direction_label", "")
        self.attribution: str = self.metadata.get("attribution", "")
        self.polyline: list[Point] = [tuple(p) for p in snapshot["route_polyline"]]

        self.stops: list[Stop] = []
        for s in snapshot["stops"]:
            offset, _ = project_onto_polyline((s["lat"], s["lon"]), self.polyline)
            self.stops.append(
                Stop(
                    sequence=s["sequence"],
                    stop_id=s["stop_id"],
                    name_zh=s["name_zh"],
                    name_en=s["name_en"],
                    lat=s["lat"],
                    lon=s["lon"],
                    offset_m=offset,
                )
            )

    @classmethod
    def from_file(cls, path: Path | None = None) -> "RouteModel":
        path = path or SETTINGS.snapshot_path
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(data)


class StateStore:
    """Thread-safe store of live bus states."""

    def __init__(self, route: RouteModel):
        self.route = route
        self._buses: dict[str, BusState] = {}
        self._lock = threading.Lock()
        self.last_update_at: float = 0.0

    def apply_update(
        self,
        bus_id: str,
        lat: float,
        lon: float,
        speed_kmh: float,
        status: str,
        timestamp: str | None,
    ) -> BusState:
        now = time.time()
        offset, _ = project_onto_polyline((lat, lon), self.route.polyline)
        with self._lock:
            bus = self._buses.get(bus_id)
            if bus is None:
                bus = BusState(bus_id, lat, lon, speed_kmh, status, timestamp, now)
                self._buses[bus_id] = bus
            else:
                bus.lat, bus.lon = lat, lon
                bus.speed_kmh = speed_kmh
                bus.status = status
                bus.timestamp = timestamp
                bus.received_at = now
            bus.history.append((now, offset, speed_kmh))
            self.last_update_at = now
            return bus

    def buses(self) -> list[BusState]:
        """Buses heard from recently; one that went silent leaves the board."""
        cutoff = time.time() - SETTINGS.bus_timeout_s
        with self._lock:
            return [b for b in self._buses.values() if b.received_at >= cutoff]

    def get(self, bus_id: str) -> BusState | None:
        with self._lock:
            return self._buses.get(bus_id)

    def reset(self) -> None:
        with self._lock:
            self._buses.clear()
            self.last_update_at = 0.0
