"""Tests for HMAC request signing (anti-replay primitive)."""

from cybertransit.signing import new_nonce, sign, signed_headers, verify

SECRET = "unit-test-secret"
BODY = b'{"bus_id":"307-A","lat":25.0,"lon":121.5}'


def test_sign_verify_roundtrip():
    nonce = new_nonce()
    ts = "1700000000"
    sig = sign(SECRET, BODY, ts, nonce)
    assert verify(SECRET, BODY, ts, nonce, sig)


def test_wrong_secret_fails():
    nonce, ts = new_nonce(), "1700000000"
    sig = sign(SECRET, BODY, ts, nonce)
    assert not verify("other-secret", BODY, ts, nonce, sig)


def test_tampered_body_fails():
    nonce, ts = new_nonce(), "1700000000"
    sig = sign(SECRET, BODY, ts, nonce)
    assert not verify(SECRET, BODY + b"x", ts, nonce, sig)


def test_changed_nonce_fails():
    ts = "1700000000"
    sig = sign(SECRET, BODY, ts, new_nonce())
    assert not verify(SECRET, BODY, ts, new_nonce(), sig)


def test_nonces_are_unique():
    assert new_nonce() != new_nonce()


def test_signed_headers_shape():
    h = signed_headers(SECRET, "token-123", BODY)
    assert h["x-api-token"] == "token-123"
    assert verify(SECRET, BODY, h["x-timestamp"], h["x-nonce"], h["x-signature"])
