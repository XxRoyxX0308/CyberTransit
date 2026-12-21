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
from .motion import MotionTracker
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
        window = settings.rate_limit_window_s
        self.unproven_rate = RateLimiter(settings.rate_limit_max_requests, window)
        self.bus_rate = RateLimiter(settings.rate_limit_per_bus, window)
        self.gateway_rate = RateLimiter(settings.rate_limit_per_gateway, window)
        self.auth = Authenticator(
            settings.api_token, settings.hmac_secret, settings.signature_max_age_s
        )
        self.motion = MotionTracker(settings.replay_interval_s, settings.max_silence_s)
        self.plausible = PlausibilityChecker(
            settings.max_speed_kmh,
            settings.geofence,
            settings.allowed_status,
            motion=self.motion,
            direct_check_s=settings.direct_speed_check_s,
            lie_limit=settings.speed_lie_limit,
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

        def reject_unproven(reason: str) -> Decision:
            # Counted per source IP, so a flood is shed as 429 without using up the
            # budget of honest buses behind the same gateway.
            if not self.unproven_rate.allow(ip, now):
                return reject(429, "rate_limited")
            return reject(401, reason)

        # 1. API token
        if not self.auth.check_token(req.headers):
            return reject_unproven("missing_or_invalid_token")

        # 2. signature + anti-replay
        ok, reason = self.auth.check_signature(req.headers, req.raw_body, now)
        if not ok:
            return reject_unproven(reason)

        # 3. rate limit for proven requests: per bus, then per gateway
        if not self.bus_rate.allow(p["bus_id"], now):
            return reject(429, "bus_rate_limited")
        if not self.gateway_rate.allow(ip, now):
            return reject(429, "gateway_rate_limited")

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

        # 7. physics (Kalman NIS gate), only when there is a new fix to judge
        t_fix, spread_m, is_new = self._fix_time(p, now)
        if is_new:
            ok, reason = self.kalman.check(p, t_fix, spread_m)
            if not ok:
                return reject(422, reason)

        # accepted: advance per-bus reference state
        if is_new:
            self.kalman.commit(p, t_fix, spread_m)
        self.plausible.commit(p, now)
        return Decision(True, 200, "ok")

    def _fix_time(self, p: dict, now: float) -> tuple[float, float, bool]:
        """Filter time of this fix, its position spread (m), and whether it is new.

        The filter runs on its own clock, advanced by the longest time each move can
        have taken. Timing error becomes position error at the bus's average speed.
        """
        m = self.motion.observe(p, now)
        last = self.kalman.last_time(p["bus_id"])
        if m is None or last is None:
            return now, 0.0, True
        speed = m.dist_m / m.dt_max if m.dt_max > 0 else 0.0
        return last + m.dt_max, speed * m.timing_error_s, m.moved

    def reset(self) -> None:
        self.unproven_rate.reset()
        self.bus_rate.reset()
        self.gateway_rate.reset()
        self.auth.reset()
        self.plausible.reset()
        self.kalman.reset()
