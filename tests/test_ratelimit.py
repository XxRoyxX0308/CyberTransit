"""Tests for the sliding-window rate limiter."""

from cybertransit.security.ratelimit import RateLimiter


def test_allows_up_to_limit_then_blocks():
    rl = RateLimiter(max_requests=3, window_s=10.0)
    assert rl.allow("ip", now=100.0)
    assert rl.allow("ip", now=100.1)
    assert rl.allow("ip", now=100.2)
    assert not rl.allow("ip", now=100.3)  # 4th within window


def test_window_slides():
    rl = RateLimiter(max_requests=2, window_s=10.0)
    assert rl.allow("ip", now=0.0)
    assert rl.allow("ip", now=1.0)
    assert not rl.allow("ip", now=2.0)
    assert rl.allow("ip", now=11.5)  # first hit (t=0) has aged out


def test_clients_are_independent():
    rl = RateLimiter(max_requests=1, window_s=10.0)
    assert rl.allow("a", now=0.0)
    assert rl.allow("b", now=0.0)
    assert not rl.allow("a", now=0.1)
