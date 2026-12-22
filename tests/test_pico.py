"""Tests for the Pico gateway: firmware logic, LED/button timing, and the PC bridge."""

import json
import random
import sys
import time

import pytest
from fastapi.testclient import TestClient

from cybertransit.config import SETTINGS
from cybertransit.geo import destination_point, point_at_distance
from cybertransit.pico import FIRMWARE_DIR, PicoError, PicoPipeline, SimLink, device_config
from cybertransit.pico_vectors import build_vectors, reason_key
from cybertransit.security.auth import Authenticator
from cybertransit.security.kalman import BusKalman
from cybertransit.server import create_app
from cybertransit.signing import sign, signed_headers
from cybertransit.state import RouteModel

sys.path.append(str(FIRMWARE_DIR))

from ct_gateway import Gateway, hmac_sha256_hex  # noqa: E402
from ct_kalman import Kalman  # noqa: E402
from ct_panel import HOLD_MS, Alert, Button  # noqa: E402

NOW_S = 1_800_000_000
TOKEN, SECRET = "token", "secret"
ROUTE = RouteModel.from_file()
ON_ROUTE = tuple(round(v, 6) for v in point_at_distance(ROUTE.polyline, 2000.0))


def _gateway(**limits):
    cfg = device_config(ROUTE)
    return Gateway(TOKEN, SECRET, cfg["ROUTE"], {**cfg["LIMITS"], **limits})


def _body(**changes) -> bytes:
    payload = {"bus_id": "307-A", "lat": ON_ROUTE[0], "lon": ON_ROUTE[1], "speed_kmh": 22.0,
               "status": "in_service", "timestamp": None}
    return json.dumps({**payload, **changes}).encode()


def _headers(body, ts=NOW_S, nonce="n1", secret=SECRET, token=TOKEN):
    return [token, str(ts), nonce, sign(secret, body, str(ts), nonce)]


@pytest.fixture
def gateway():
    g = _gateway(max_nonces=4)
    g.set_clock(NOW_S * 1000, 0)
    return g


# -- firmware checks ---------------------------------------------------------------


@pytest.mark.parametrize("secret", ["k", "x" * 64, "y" * 100])
def test_hand_written_hmac_matches_the_server(secret):
    body = _body()
    expected = sign(secret, body, "123", "abc")
    assert hmac_sha256_hex(secret.encode(), b"123\nabc\n" + body) == expected


def test_verdicts_match_the_python_defense(gateway):
    body = _body()
    good = _headers(body)
    cases = [
        good,
        good,  # replayed
        ["", *good[1:]],
        ["wrong", *good[1:]],
        [TOKEN, "", "", ""],
        [TOKEN, "soon", "n2", "x"],
        _headers(body, ts=NOW_S - 16, nonce="n3"),
        _headers(body, ts=NOW_S + 16, nonce="n4"),
        _headers(body, nonce="n5", secret="other"),
        _headers(_body(lat=25.05), nonce="n6"),  # signature of a different body
    ]
    auth = Authenticator(TOKEN, SECRET, 15.0)
    names = ("x-api-token", "x-timestamp", "x-nonce", "x-signature")
    for case in cases:
        headers = dict(zip(names, case))
        if not auth.check_token(headers):
            expected = (401, "missing_or_invalid_token")
        else:
            ok, reason = auth.check_signature(headers, body, NOW_S)
            expected = (200 if ok else 401, reason)
        assert gateway.check(body, case, 0) == expected


def test_nonce_from_a_fast_clock_is_remembered_until_it_is_stale(gateway):
    body = _body()
    headers = _headers(body, ts=NOW_S + 10)
    assert gateway.check(body, headers, 0)[0] == 200
    assert gateway.check(body, headers, 20_000) == (401, "replayed_nonce")
    assert gateway.check(body, headers, 26_000) == (401, "stale_signature")


def test_full_nonce_cache_refuses_then_recovers(gateway):
    body = _body()
    for i in range(4):
        assert gateway.check(body, _headers(body, nonce=f"a{i}"), 0)[0] == 200
    assert gateway.check(body, _headers(body, nonce="b"), 0) == (429, "nonce_cache_full")
    later = _headers(body, ts=NOW_S + 16, nonce="c")
    assert gateway.check(body, later, 16_000)[0] == 200


def test_clock_is_needed_and_set_only_once():
    g = _gateway()
    body = _body()
    assert g.check(body, _headers(body), 0) == (503, "clock_not_set")
    assert g.set_clock(NOW_S * 1000, 0)
    assert not g.set_clock(0, 0)
    assert g.check(body, _headers(body), 0)[0] == 200


@pytest.mark.parametrize("body, status", [
    (b"not json", 400), (b"[1]", 422), (_body(lat=91), 422), (_body(speed_kmh=-1), 422),
    (_body(bus_id=""), 422), (_body(lon=True), 422),
])
def test_malformed_packets_are_refused_even_when_open(gateway, body, status):
    gateway.defended = False
    assert gateway.check(body, ["", "", "", ""], 0)[0] == status


def test_whole_scenario_matches_the_python_defense():
    vectors = build_vectors(ROUTE)
    cfg = device_config(ROUTE)
    g = Gateway(cfg["TOKEN"], cfg["HMAC_SECRET"], cfg["ROUTE"], cfg["LIMITS"])
    g.set_clock(vectors[0]["t"], 0)
    start = vectors[0]["t"]
    wrong = []
    for v in vectors:
        status, reason = g.check(v["body"].encode(), v["h"], v["t"] - start)
        if [status, reason_key(reason)] != v["expect"]:
            wrong.append((v["name"], v["expect"], status, reason))
    assert not wrong
    # The scenario must actually exercise every layer it claims to compare.
    assert {v["expect"][1] for v in vectors} >= {
        "ok", "missing_or_invalid_token", "bad_signature", "replayed_nonce", "stale_signature",
        "rate_limited", "bus_rate_limited", "gateway_rate_limited", "status_not_allowed",
        "reported_speed_over_limit", "outside_geofence", "implied_speed_over_limit",
        "speed_mismatch", "speed_lie_trend", "off_route", "physics_anomaly",
    }


def test_kalman_matches_the_numpy_filter():
    rng = random.Random(307)
    ours, theirs = Kalman(0.0, 0.0, 6.0, 0.5), BusKalman((0.0, 0.0), 0.0, 6.0, 0.5)
    x = y = t = 0.0
    for _ in range(200):
        dt, spread = rng.uniform(0.0, 60.0), rng.choice([0.0, 15.0])
        x, y, t = x + rng.uniform(-9, 20) * dt, y + rng.uniform(-5, 5) * dt, t + dt
        nis, step = ours.innovate(x, y, dt, spread)
        assert nis == pytest.approx(theirs.nis((x, y), t, spread), rel=1e-6)
        ours.update(step)
        theirs.update((x, y), t, spread)
        assert [ours.x, ours.y, ours.vx, ours.vy] == pytest.approx(list(theirs.x), abs=1e-6)


def _send(g, t_ms, n, **changes):
    g.set_clock(NOW_S * 1000, 0)  # only the first call counts
    body = _body(**changes)
    return g.check(body, _headers(body, ts=NOW_S + t_ms // 1000, nonce=f"m{n}"), t_ms)


def test_bus_table_is_bounded_and_frees_silent_buses():
    g = _gateway(max_buses=2)
    assert _send(g, 0, 1, bus_id="a")[0] == 200
    assert _send(g, 0, 2, bus_id="b")[0] == 200
    assert _send(g, 1000, 3, bus_id="c") == (429, "bus_table_full")
    assert _send(g, 1000, 4, bus_id="a")[0] == 200
    assert _send(g, 91_000, 5, bus_id="c")[0] == 200  # "b" went silent


def test_rejected_and_invented_ids_do_not_use_memory():
    g = _gateway(rate_per_gateway=5)
    for i in range(50):
        _send(g, 0, i, bus_id=f"x{i}")
    assert len(g.bus_rate._hits) == 5
    lat, lon = destination_point(ON_ROUTE, 0.0, 3000.0)
    g = _gateway()
    assert _send(g, 0, 1, lat=lat, lon=lon)[1].startswith("off_route")
    assert not g.motion._tracks


# -- LED and button ----------------------------------------------------------------


def _flashes(alert, start, length):
    levels = [alert.level(t) for t in range(start, start + length, 10)]
    return sum(b > a for a, b in zip([0] + levels, levels))


@pytest.mark.parametrize("status, group_ms, flashes", [(401, 1100, 2), (422, 1400, 3)])
def test_alarm_flash_counts(status, group_ms, flashes):
    alert = Alert()
    alert.blocked(status, 0)
    assert _flashes(alert, 0, group_ms) == flashes


def test_flood_outranks_other_alarms_and_all_expire():
    alert = Alert()
    alert.blocked(401, 0)
    alert.blocked(429, 100)
    alert.blocked(401, 200)
    alert.accepted(300)
    assert alert.kind == "flood"
    assert alert.level(100 + HOLD_MS) == 0 and alert.kind is None


def _press(button, start, length):
    events = [button.poll(start <= t < start + length, t) for t in range(0, start + length + 200, 5)]
    return [e for e in events if e]


@pytest.mark.parametrize("length, expected", [(10, []), (150, ["short"]), (2500, ["long"])])
def test_button(length, expected):
    assert _press(Button(), 100, length) == expected


# -- PC bridge, with the firmware simulated ------------------------------------------


@pytest.fixture
def bridge():
    link = SimLink()
    pipeline = PicoPipeline(lambda: link)
    app = create_app(pipeline=pipeline)
    with TestClient(app) as client:
        yield link, pipeline, client, app.state.store


def _signed(body):
    return signed_headers(SETTINGS.hmac_secret, SETTINGS.api_token, body)


def _press_sim(link, length_ms):
    now = link.uptime_ms()
    for t in range(0, length_ms + 200, 10):
        link.emit(link.device.poll_button(t < length_ms, now + t))


def test_spoof_and_replay_are_blocked(bridge):
    _, _, client, store = bridge
    assert client.get("/health").json()["defended"]  # so the replayer signs
    body = _body()
    headers = _signed(body)
    assert client.post("/update", content=body, headers=headers).status_code == 200
    assert client.post("/update", content=body, headers=headers).status_code == 401
    assert client.post("/update", content=_body(lat=22.6, speed_kmh=850)).status_code == 401
    assert store.get("307-A").lat == ON_ROUTE[0]


def test_button_turns_the_defense_off_and_on(bridge):
    link, pipeline, client, store = bridge
    spoof = _body(lat=22.6)
    assert client.post("/update", content=spoof).status_code == 401
    _press_sim(link, 150)
    assert pipeline.defended is False
    assert client.post("/update", content=spoof).status_code == 200
    assert store.get("307-A").lat == 22.6
    _press_sim(link, 150)
    assert client.post("/update", content=spoof).status_code == 401


def test_reset_event_reaches_the_pc_but_keeps_nonces(bridge):
    link, pipeline, client, _ = bridge
    events = []
    pipeline.on_event = events.append
    body = _body()
    headers = _signed(body)
    client.post("/update", content=body, headers=headers)
    _press_sim(link, 2500)
    assert events == [{"ev": "reset"}]
    assert client.post("/update", content=body, headers=headers).status_code == 401


def test_new_server_session_forgets_buses_but_a_reconnect_does_not():
    link = SimLink()
    pipeline = PicoPipeline(lambda: link)
    pipeline.connect()
    link.device.gateway.motion._tracks["a"] = None
    pipeline.close()
    pipeline.connect()
    assert "a" in link.device.gateway.motion._tracks
    PicoPipeline(lambda: link).connect()
    assert not link.device.gateway.motion._tracks


def test_missing_pico_refuses_packets():
    def connect():
        raise PicoError("unplugged")

    with TestClient(create_app(pipeline=PicoPipeline(connect))) as client:
        body = _body()
        assert client.post("/update", content=body, headers=_signed(body)).status_code == 503


def test_silent_pico_times_out_and_reconnects():
    links = []

    def connect():
        links.append(SimLink())
        return links[-1]

    pipeline = PicoPipeline(connect, timeout_s=0.05)
    pipeline.connect()
    links[0].write = lambda line: None
    with TestClient(create_app(pipeline=pipeline)) as client:
        body = _body()
        start = time.monotonic()
        assert client.post("/update", content=body, headers=_signed(body)).status_code == 503
        assert time.monotonic() - start < 1
        assert client.post("/update", content=body, headers=_signed(body)).status_code == 200
    assert len(links) == 2
