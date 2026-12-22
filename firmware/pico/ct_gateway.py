"""The packet checks, in order: token, signature and anti-replay, rate limits, motion.

A port of ``cybertransit/security/pipeline.py`` and ``auth.py`` with the same reasons
and status codes, except the Kalman layer. Every packet arrives over one USB cable, so
per-IP limits treat the cable as a single source.

Runs on MicroPython and on CPython (tests, simulator), so it sticks to what both
have: MicroPython ships no ``hmac`` module, and times are integer milliseconds
because its floats are single precision and cannot hold an epoch time.
"""

import binascii
import hashlib
import json

from ct_motion import MotionChecker
from ct_rate import RateLimiter

BLOCK = 64  # SHA-256 block size, bytes
USB = "usb"  # the one source


def hmac_sha256_hex(key, message):
    if len(key) > BLOCK:
        key = hashlib.sha256(key).digest()
    key = key + b"\x00" * (BLOCK - len(key))
    inner = hashlib.sha256(bytes(b ^ 0x36 for b in key))
    inner.update(message)
    outer = hashlib.sha256(bytes(b ^ 0x5C for b in key))
    outer.update(inner.digest())
    return binascii.hexlify(outer.digest()).decode()


def same(a, b):
    """Compare two strings without stopping at the first difference."""
    a, b = a.encode(), b.encode()
    if len(a) != len(b):
        return False
    diff = 0
    for x, y in zip(a, b):
        diff |= x ^ y
    return diff == 0


def _number(value, low, high):
    return type(value) in (int, float) and low <= value <= high


def _text(value, longest):
    return isinstance(value, str) and 1 <= len(value) <= longest


def valid_schema(p):
    """The same limits as ``TelemetryUpdate``, without type coercion."""
    return (
        isinstance(p, dict)
        and _text(p.get("bus_id"), 32)
        and _number(p.get("lat"), -90, 90)
        and _number(p.get("lon"), -180, 180)
        and _number(p.get("speed_kmh"), 0, 100000)
        and _text(p.get("status"), 32)
        and (p.get("timestamp") is None or isinstance(p.get("timestamp"), str))
    )


class Gateway:
    def __init__(self, token, secret, route, limits):
        self.token = token
        self.secret = secret.encode()
        self.max_age_ms = limits["max_age_ms"]
        self.max_nonces = limits["max_nonces"]
        window = limits["rate_window_ms"]
        self.unproven_rate = RateLimiter(limits["rate_unproven"], window)
        self.bus_rate = RateLimiter(limits["rate_per_bus"], window)
        self.gateway_rate = RateLimiter(limits["rate_per_gateway"], window)
        self.motion = MotionChecker(route, limits)
        self.defended = True
        self._epoch_offset = None  # epoch ms at uptime 0
        self._nonces = {}  # nonce -> epoch ms after which its timestamp is stale
        self._next_prune = 0

    def reset(self):
        """Forget the buses, but not used nonces: that would let old packets back in."""
        self.unproven_rate.reset()
        self.bus_rate.reset()
        self.gateway_rate.reset()
        self.motion.reset()

    # -- clock -----------------------------------------------------------------

    def set_clock(self, epoch_ms, uptime_ms):
        """Accepted once per boot, so later messages cannot rewind the clock."""
        if self._epoch_offset is not None:
            return False
        self._epoch_offset = epoch_ms - uptime_ms
        return True

    # -- checks ----------------------------------------------------------------

    def check(self, body, headers, uptime_ms):
        """``(status, reason)`` for one packet. ``headers`` = token, ts, nonce, sig."""
        try:
            payload = json.loads(body)
        except (ValueError, TypeError):
            return 400, "invalid_json"
        if not valid_schema(payload):
            return 422, "schema_invalid"
        if not self.defended:
            return 200, "ok"

        token, ts, nonce, sig = headers
        if not same(token, self.token):
            status, reason = 401, "missing_or_invalid_token"
        else:
            status, reason = self._check_signature(body, ts, nonce, sig, uptime_ms)
        if status == 401 and not self.unproven_rate.allow(USB, uptime_ms):
            return 429, "rate_limited"
        if status != 200:
            return status, reason

        bus_id = payload["bus_id"]
        if not self.bus_rate.ready(bus_id, uptime_ms):
            return 429, "bus_rate_limited"
        if not self.gateway_rate.allow(USB, uptime_ms):
            return 429, "gateway_rate_limited"
        self.bus_rate.add(bus_id, uptime_ms)
        return self.motion.check(payload, uptime_ms)

    def _check_signature(self, body, ts, nonce, sig, uptime_ms):
        if not (ts and nonce and sig):
            return 401, "missing_signature"
        if self._epoch_offset is None:
            return 503, "clock_not_set"
        try:
            ts_ms = int(ts) * 1000
        except ValueError:
            return 401, "bad_timestamp"
        now = self._epoch_offset + uptime_ms
        if abs(now - ts_ms) > self.max_age_ms:
            return 401, "stale_signature"
        message = b"\n".join([ts.encode(), nonce.encode(), body])
        if not same(hmac_sha256_hex(self.secret, message), sig):
            return 401, "bad_signature"

        if now >= self._next_prune or len(self._nonces) >= self.max_nonces:
            self._next_prune = now + 1000
            for old in [n for n, expires in self._nonces.items() if expires < now]:
                del self._nonces[old]
        if nonce in self._nonces:
            return 401, "replayed_nonce"
        if len(self._nonces) >= self.max_nonces:
            # Refuse rather than forget one: a forgotten nonce could be replayed.
            return 429, "nonce_cache_full"
        self._nonces[nonce] = ts_ms + self.max_age_ms
        return 200, "ok"
