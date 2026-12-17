"""Pydantic models for telemetry ingestion and board output."""

from __future__ import annotations

from pydantic import BaseModel, Field


class TelemetryUpdate(BaseModel):
    """A single bus position report posted to ``POST /update``."""

    bus_id: str = Field(..., min_length=1, max_length=32)
    lat: float = Field(..., ge=-90.0, le=90.0)
    lon: float = Field(..., ge=-180.0, le=180.0)
    speed_kmh: float = Field(..., ge=0.0, le=100_000.0)
    status: str = Field(..., min_length=1, max_length=32)
    timestamp: str | None = Field(
        default=None,
        description="ISO-8601 time the report was produced; server time is used if absent.",
    )


class StopETA(BaseModel):
    sequence: int
    stop_id: str
    name_zh: str
    name_en: str
    eta_minutes: float | None
    serving_bus: str | None


class BoardResponse(BaseModel):
    route_name: str
    direction_label: str
    updated_at: str
    attribution: str
    stops: list[StopETA]
    active_buses: int


class UpdateAccepted(BaseModel):
    status: str = "accepted"
    bus_id: str
