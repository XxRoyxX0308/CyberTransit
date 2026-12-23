"""Central configuration for CyberTransit.

All tunables (geofence, speed limits, rate limits, security secrets, paths) live
here so the core system, the attack scripts, and the defense layer read one
source of truth. Values fall back to safe lab defaults and can be overridden via
environment variables (loaded from a local ``.env`` when present).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

try:  # Optional: load .env if python-dotenv is installed.
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # pragma: no cover - dotenv is optional at runtime.
    pass

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
SNAPSHOT_PATH = DATA_DIR / "tdx_route_307.json"
LIVE_SNAPSHOT_PATH = DATA_DIR / "tdx_route_307_live.json"  # recorded from TDX
SECURITY_LOG_PATH = REPO_ROOT / "security.log"


def _get(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass(frozen=True)
class Geofence:
    """Axis-aligned bounding box around the Greater Taipei service area.

    Coordinates outside this box are physically impossible for Route 307 and are
    rejected by the plausibility defense.
    """

    lat_min: float = 24.90
    lat_max: float = 25.15
    lon_min: float = 121.35
    lon_max: float = 121.65

    def contains(self, lat: float, lon: float) -> bool:
        return (
            self.lat_min <= lat <= self.lat_max
            and self.lon_min <= lon <= self.lon_max
        )


@dataclass(frozen=True)
class Settings:
    # --- Route / data ---
    route_name: str = "307"
    snapshot_path: Path = SNAPSHOT_PATH
    replay_interval_s: float = 3.0
    bus_timeout_s: float = 90.0  # a bus silent for longer drops off the board

    # --- Server ---
    host: str = field(default_factory=lambda: _get("CYBERTRANSIT_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: int(_get("CYBERTRANSIT_PORT", "8000")))

    # --- Plausibility defense ---
    max_speed_kmh: float = 90.0  # urban hard ceiling; updates above this are rejected
    geofence: Geofence = field(default_factory=Geofence)
    allowed_status: tuple[str, ...] = (
        "in_service",
        "at_stop",
        "approaching",
        "service_suspended",
        "out_of_service",
    )

    # --- Map-matching defense ---
    # Max perpendicular distance (metres) a report may sit off the Route 307
    # polyline before it is treated as off-route spoofing.
    max_offroute_m: float = 120.0

    # --- Kalman / physics anomaly defense ---
    # Reject a report whose normalised innovation (distance from the predicted
    # position, in standard deviations) exceeds this gate.
    kalman_gate_sigma: float = 4.0

    # --- Rate limiting defense ---
    # Sliding windows, all ``rate_limit_window_s`` long. Many buses can share one
    # gateway IP, so who is counted depends on whether the request proves itself:
    #   * unproven requests (bad token / signature) are counted per source IP;
    #   * proven requests are counted per bus, so one bus cannot starve another;
    #   * all proven requests from one IP share a ceiling, so a stolen credential
    #     cannot flood by inventing bus IDs.
    rate_limit_window_s: float = 10.0
    rate_limit_max_requests: int = 30
    rate_limit_per_bus: int = 20
    rate_limit_per_gateway: int = 150

    # --- Motion timing (sampled feeds) ---
    # Longest silence that may be used to explain a position change.
    max_silence_s: float = 60.0
    # Above this, reported (instant) and implied (average) speed are not directly
    # comparable, so single mismatches are accumulated instead of rejected.
    direct_speed_check_s: float = 5.0
    # Accumulated "moving but claims to crawl" evidence that triggers a rejection.
    speed_lie_limit: float = 5.0

    # --- Authentication defense ---
    api_token: str = field(
        default_factory=lambda: _get("CYBERTRANSIT_API_TOKEN", "change-me-dev-token")
    )
    hmac_secret: str = field(
        default_factory=lambda: _get(
            "CYBERTRANSIT_HMAC_SECRET", "change-me-dev-hmac-secret"
        )
    )
    # Signed requests older than this (seconds) are rejected (anti-replay window).
    signature_max_age_s: float = 15.0

    # --- Audit ---
    security_log_path: Path = SECURITY_LOG_PATH

    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"


SETTINGS = Settings()
