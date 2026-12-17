"""CyberTransit transport server (FastAPI).

The ingestion contract is identical in both modes; only the checks differ:

* **open** (default): any schema-valid report is accepted. The vulnerable baseline.
* **defended** (``--defended`` / ``CYBERTRANSIT_DEFENSE=on``): every report runs
  through the security pipeline (rate limit, token, signature/anti-replay,
  plausibility, map-matching, Kalman physics) before it can change the board.
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import ValidationError

from . import ATTRIBUTION, __version__
from .board import BOARD_HTML
from .config import SETTINGS
from .eta import compute_etas
from .models import BoardResponse, StopETA, TelemetryUpdate, UpdateAccepted
from .security import RequestInfo, SecurityPipeline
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
    app.state.pipeline = SecurityPipeline(route, SETTINGS) if defended else None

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
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return JSONResponse({"detail": "invalid_json"}, status_code=400)
        try:
            model = TelemetryUpdate(**data)
        except ValidationError as exc:
            return JSONResponse({"detail": exc.errors()}, status_code=422)

        payload = model.model_dump()
        now = time.time()

        if app.state.pipeline is not None:
            req = RequestInfo(
                client_ip=request.client.host if request.client else "unknown",
                headers=request.headers,
                raw_body=raw,
                payload=payload,
                received_at=now,
            )
            decision = app.state.pipeline.evaluate(req)
            if not decision.ok:
                return JSONResponse(
                    {"detail": decision.reason}, status_code=decision.status
                )

        store.apply_update(
            bus_id=payload["bus_id"],
            lat=payload["lat"],
            lon=payload["lon"],
            speed_kmh=payload["speed_kmh"],
            status=payload["status"],
            timestamp=payload["timestamp"],
        )
        return JSONResponse(UpdateAccepted(bus_id=payload["bus_id"]).model_dump())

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


# Module-level app for `uvicorn cybertransit.server:app`.
app = create_app()
