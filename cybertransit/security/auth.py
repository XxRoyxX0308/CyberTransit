"""Authentication and anti-replay.

Two checks:

* **API token** - every update must carry a valid ``X-API-Token`` header.
* **Signature / anti-replay** - the request must carry a fresh HMAC signature over
  ``timestamp \\n nonce \\n body``. A request is rejected if the signature is
  invalid, the timestamp is outside the freshness window, or the nonce has already
  been seen. A valid nonce is recorded immediately, so a captured request can be
  replayed at most once (and not at all once its timestamp expires).
"""

from __future__ import annotations

import threading

from ..signing import (
    NONCE_HEADER,
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    TOKEN_HEADER,
    verify,
)


class Authenticator:
    def __init__(self, api_token: str, hmac_secret: str, max_age_s: float):
        self.api_token = api_token
        self.hmac_secret = hmac_secret
        self.max_age_s = max_age_s
        self._seen_nonces: dict[str, float] = {}
        self._lock = threading.Lock()

    def _prune(self, now: float) -> None:
        cutoff = now - self.max_age_s
        for nonce in [n for n, ts in self._seen_nonces.items() if ts < cutoff]:
            del self._seen_nonces[nonce]

    def check_token(self, headers) -> bool:
        return headers.get(TOKEN_HEADER) == self.api_token

    def check_signature(self, headers, raw_body: bytes, now: float) -> tuple[bool, str]:
        ts = headers.get(TIMESTAMP_HEADER)
        nonce = headers.get(NONCE_HEADER)
        sig = headers.get(SIGNATURE_HEADER)
        if not (ts and nonce and sig):
            return False, "missing_signature"
        try:
            ts_val = int(ts)
        except ValueError:
            return False, "bad_timestamp"
        if abs(now - ts_val) > self.max_age_s:
            return False, "stale_signature"
        if not verify(self.hmac_secret, raw_body, ts, nonce, sig):
            return False, "bad_signature"
        with self._lock:
            self._prune(now)
            if nonce in self._seen_nonces:
                return False, "replayed_nonce"
            # record immediately so a captured request can be replayed at most once
            self._seen_nonces[nonce] = now
        return True, "ok"

    def reset(self) -> None:
        with self._lock:
            self._seen_nonces.clear()
