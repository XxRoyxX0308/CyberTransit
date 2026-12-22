"""Telemetry ingestion shared by the transport server and the lab console.

One function turns raw ``POST /update`` bytes into a decision and, when accepted,
a state change. The server and the lab console both call it, so the lab shows
exactly what the real server would do.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Mapping

from pydantic import ValidationError

from .models import TelemetryUpdate
from .security import RequestInfo, SecurityPipeline
from .state import StateStore


@dataclass
class IngestResult:
    status: int
    reason: str
    payload: dict | None  # the parsed report, or None if it did not parse

    @property
    def accepted(self) -> bool:
        return self.status < 400


def ingest(
    store: StateStore,
    pipeline: SecurityPipeline | None,
    raw: bytes,
    headers: Mapping[str, str],
    client_ip: str,
    now: float,
) -> IngestResult:
    """Validate a report, run it through the defense (if any), and apply it."""
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return IngestResult(400, "invalid_json", None)
    if not isinstance(data, dict):
        return IngestResult(400, "invalid_json", None)
    try:
        model = TelemetryUpdate(**data)
    except ValidationError as exc:
        return IngestResult(422, "schema_invalid", {"errors": exc.errors()})

    payload = model.model_dump()
    if pipeline is not None:
        decision = pipeline.evaluate(
            RequestInfo(
                client_ip=client_ip,
                headers=headers,
                raw_body=raw,
                payload=payload,
                received_at=now,
            )
        )
        if not decision.ok:
            return IngestResult(decision.status, decision.reason, payload)

    store.apply_update(
        bus_id=payload["bus_id"],
        lat=payload["lat"],
        lon=payload["lon"],
        speed_kmh=payload["speed_kmh"],
        status=payload["status"],
        timestamp=payload["timestamp"],
    )
    return IngestResult(200, "ok", payload)


def ingest_response(result: IngestResult):
    """The HTTP response the server sends for an ingest result."""
    from fastapi.responses import JSONResponse

    from .models import UpdateAccepted

    if result.accepted:
        return JSONResponse(UpdateAccepted(bus_id=result.payload["bus_id"]).model_dump())
    if result.reason == "schema_invalid" and result.payload:
        return JSONResponse({"detail": result.payload["errors"]}, status_code=result.status)
    return JSONResponse({"detail": result.reason}, status_code=result.status)
