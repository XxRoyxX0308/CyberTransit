"""HMAC request signing for telemetry updates (anti-replay primitive).

A signed update binds three security headers to the request body:

    X-Timestamp : when the request was signed (freshness)
    X-Nonce     : a unique per-request value (uniqueness)
    X-Signature : HMAC-SHA256(secret, timestamp \\n nonce \\n body)

Because the signature covers the timestamp, nonce, and exact body, an attacker
who only captured valid traffic cannot forge a *new* valid request (no secret)
and cannot reuse an old one once its nonce is seen or its timestamp expires.

Shared infrastructure: the legitimate client signs, the defense verifies, and the
replay-attack tooling uses it to model captured victim traffic.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time

TOKEN_HEADER = "x-api-token"
TIMESTAMP_HEADER = "x-timestamp"
NONCE_HEADER = "x-nonce"
SIGNATURE_HEADER = "x-signature"


def canonical_message(body: bytes, timestamp: str, nonce: str) -> bytes:
    return b"\n".join([timestamp.encode(), nonce.encode(), body])


def sign(secret: str, body: bytes, timestamp: str, nonce: str) -> str:
    return hmac.new(
        secret.encode(), canonical_message(body, timestamp, nonce), hashlib.sha256
    ).hexdigest()


def verify(secret: str, body: bytes, timestamp: str, nonce: str, signature: str) -> bool:
    expected = sign(secret, body, timestamp, nonce)
    return hmac.compare_digest(expected, signature or "")


def new_nonce() -> str:
    return secrets.token_hex(16)


def now_ts() -> str:
    return str(int(time.time()))


def signed_headers(secret: str, token: str, body: bytes) -> dict[str, str]:
    """Build the full set of auth + signature headers for a request body."""
    ts = now_ts()
    nonce = new_nonce()
    return {
        TOKEN_HEADER: token,
        TIMESTAMP_HEADER: ts,
        NONCE_HEADER: nonce,
        SIGNATURE_HEADER: sign(secret, body, ts, nonce),
    }
