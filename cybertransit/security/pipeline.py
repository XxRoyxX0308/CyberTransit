"""Security pipeline: run the defense layers in order and audit every rejection."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from ..config import Settings
from ..state import RouteModel
from .audit import AuditLog
from .auth import Authenticator
from .kalman import KalmanBank
from .mapmatch import MapMatcher
from .plausibility import PlausibilityChecker
from .ratelimit import RateLimiter


@dataclass
class RequestInfo:
    client_ip: str
    headers: Mapping[str, str]
    raw_body: bytes
    payload: dict
    received_at: float


@dataclass
class Decision:
    ok: bool
    status: int
    reason: str


class SecurityPipeline:
    def __init__(self, route: RouteModel, settings: Settings):
        self.settings = settings
        self.rate = RateLimiter(
            settings.rate_limit_max_requests, settings.rate_limit_window_s
        )
        self.auth = Authenticator(
            settings.api_token, settings.hmac_secret, settings.signature_max_age_s
        )
        self.plausible = PlausibilityChecker(
            settings.max_speed_kmh, settings.geofence, settings.allowed_status
        )
        self.mapmatch = MapMatcher(route.polyline, settings.max_offroute_m)
        self.kalman = KalmanBank(route.polyline[0], gate_sigma=settings.kalman_gate_sigma)
        self.audit = AuditLog(settings.security_log_path)

    def evaluate(self, req: RequestInfo) -> Decision:
        ip = req.client_ip
        p = req.payload
        now = req.received_at

        def reject(status: int, reason: str) -> Decision:
            self.audit.record(ip, status, reason, AuditLog.summarize(p))
            return Decision(False, status, reason)

        # 1. rate limit (shed floods before touching auth)
        if not self.rate.allow(ip, now):
            return reject(429, "rate_limited")

        # 2. API token
        if not self.auth.check_token(req.headers):
            return reject(401, "missing_or_invalid_token")

        # 3. signature + anti-replay
        ok, reason = self.auth.check_signature(req.headers, req.raw_body, now)
        if not ok:
            return reject(401, reason)

        # 4. static plausibility
        ok, reason = self.plausible.check_static(p)
        if not ok:
            return reject(422, reason)

        # 5. dynamic plausibility (implied vs reported speed)
        ok, reason = self.plausible.check_dynamic(p, now)
        if not ok:
            return reject(422, reason)

        # 6. route map-matching
        ok, reason = self.mapmatch.check(p)
        if not ok:
            return reject(422, reason)

        # 7. physics (Kalman NIS gate)
        ok, reason = self.kalman.check(p, now)
        if not ok:
            return reject(422, reason)

        # accepted: advance per-bus reference state
        self.plausible.commit(p, now)
        self.kalman.commit(p, now)
        return Decision(True, 200, "ok")

    def reset(self) -> None:
        self.rate.reset()
        self.auth.reset()
        self.plausible.reset()
        self.kalman.reset()
