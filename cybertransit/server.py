"""CyberTransit transport server (FastAPI).

The ingestion contract is identical in both modes; only the checks differ:

* **open** (default): any schema-valid report is accepted. The vulnerable baseline.
* **defended** (``--defended`` / ``CYBERTRANSIT_DEFENSE=on``): every report runs
  through the security pipeline (rate limit, token, signature/anti-replay,
  plausibility, map-matching, Kalman physics) before it can change the board.
"""

from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from . import ATTRIBUTION, __version__
from .board import BOARD_HTML
from .config import SETTINGS
from .eta import compute_etas
from .ingest import ingest, ingest_response
from .models import BoardResponse, StopETA
from .security import SecurityPipeline
from .state import RouteModel, StateStore

TAIPEI_TZ = timezone(timedelta(hours=8))


def build_board(route: RouteModel, store: StateStore) -> BoardResponse:
    """The smart stop board for the current bus states."""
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


def _defense_default() -> bool:
    return os.environ.get("CYBERTRANSIT_DEFENSE", "off").lower() in {"on", "1", "true"}


def create_app(
    route: RouteModel | None = None, defended: bool | None = None, pipeline=None
) -> FastAPI:
    """``pipeline`` replaces the built-in defense, e.g. with the Pico gateway."""
    route = route or RouteModel.from_file()
    store = StateStore(route)
    if pipeline is not None:
        defended = True
    elif defended is None:
        defended = _defense_default()
    if defended and pipeline is None:
        pipeline = SecurityPipeline(route, SETTINGS)

    app = FastAPI(title="CyberTransit Transport Server", version=__version__)
    app.state.store = store
    app.state.route = route
    app.state.defended = defended
    app.state.pipeline = pipeline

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

    @app.post("/update")
    async def update(request: Request) -> JSONResponse:
        raw = await request.body()
        result = ingest(
            store,
            app.state.pipeline,
            raw,
            request.headers,
            request.client.host if request.client else "unknown",
            time.time(),
        )
        return ingest_response(result)

    @app.get("/api/board", response_model=BoardResponse)
    def api_board() -> BoardResponse:
        return build_board(route, store)

    @app.get("/board", response_class=HTMLResponse, include_in_schema=False)
    def board() -> str:
        return BOARD_HTML

    return app


# Module-level app for `uvicorn cybertransit.server:app`.
app = create_app()
