"""CyberTransit transport server (FastAPI).

Phase 1 (core) exposes an *undefended* ingestion endpoint: any client may POST
telemetry with no authentication or validation beyond basic schema. That is the
vulnerable baseline the attack phase targets. The defense phase activates a
security pipeline behind the ``defended`` flag without changing this contract.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, RedirectResponse

from . import ATTRIBUTION, __version__
from .board import BOARD_HTML
from .config import SETTINGS
from .eta import compute_etas
from .models import BoardResponse, StopETA, TelemetryUpdate, UpdateAccepted
from .state import RouteModel, StateStore

TAIPEI_TZ = timezone(timedelta(hours=8))


def _defense_default() -> bool:
    return os.environ.get("CYBERTRANSIT_DEFENSE", "off").lower() in {"on", "1", "true"}


def create_app(route: RouteModel | None = None, defended: bool | None = None) -> FastAPI:
    route = route or RouteModel.from_file()
    store = StateStore(route)
    defended = _defense_default() if defended is None else defended

    app = FastAPI(title="CyberTransit Transport Server", version=__version__)
    app.state.store = store
    app.state.route = route
    app.state.defended = defended

    # The defense phase installs its security pipeline here when `defended` is on.
    _install_defenses(app)

    @app.get("/", include_in_schema=False)
    def root() -> RedirectResponse:
        return RedirectResponse(url="/board")

    @app.get("/health")
    def health() -> dict:
        return {
            "status": "ok",
            "route": route.route_name,
            "defended": app.state.defended,
            "active_buses": len(store.buses()),
        }

    @app.post("/update", response_model=UpdateAccepted)
    def update(payload: TelemetryUpdate) -> UpdateAccepted:
        store.apply_update(
            bus_id=payload.bus_id,
            lat=payload.lat,
            lon=payload.lon,
            speed_kmh=payload.speed_kmh,
            status=payload.status,
            timestamp=payload.timestamp,
        )
        return UpdateAccepted(bus_id=payload.bus_id)

    @app.get("/api/board", response_model=BoardResponse)
    def api_board() -> BoardResponse:
        etas = compute_etas(route, store.buses())
        stops = [
            StopETA(
                sequence=e.sequence,
                stop_id=e.stop_id,
                name_zh=e.name_zh,
                name_en=e.name_en,
                eta_minutes=e.eta_minutes,
                serving_bus=e.serving_bus,
            )
            for e in etas
        ]
        return BoardResponse(
            route_name=route.route_name,
            direction_label=route.direction_label,
            updated_at=datetime.now(TAIPEI_TZ).isoformat(timespec="seconds"),
            attribution=route.attribution or ATTRIBUTION,
            stops=stops,
            active_buses=len(store.buses()),
        )

    @app.get("/board", response_class=HTMLResponse, include_in_schema=False)
    def board() -> str:
        return BOARD_HTML

    return app


def _install_defenses(app: FastAPI) -> None:
    """Hook point for the security pipeline.

    In the core phase there is nothing to install; the defense phase replaces this
    with the real token / HMAC / plausibility / Kalman / map-match / rate-limit
    pipeline, gated on ``app.state.defended``.
    """
    return None


# Module-level app for `uvicorn cybertransit.server:app`.
app = create_app()
