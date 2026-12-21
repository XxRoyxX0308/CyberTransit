"""Integration tests for the security pipeline."""

import json
import time

from cybertransit.config import SETTINGS
from cybertransit.security import RequestInfo, SecurityPipeline
from cybertransit.signing import signed_headers
from cybertransit.state import RouteModel

SNAPSHOT = {
    "metadata": {"route_name": "307", "direction_label": "test", "attribution": "x"},
    "route_polyline": [[25.0417, 121.5331], [25.0417, 121.5436], [25.0417, 121.5516]],
    "stops": [
        {"sequence": 1, "stop_id": "s1", "name_zh": "a", "name_en": "A", "lat": 25.0417, "lon": 121.5331},
        {"sequence": 2, "stop_id": "s2", "name_zh": "b", "name_en": "B", "lat": 25.0417, "lon": 121.5516},
    ],
}


def _pipeline() -> SecurityPipeline:
    return SecurityPipeline(RouteModel(SNAPSHOT), SETTINGS)


def _req(payload: dict, *, signed: bool = True, headers: dict | None = None) -> RequestInfo:
    body = json.dumps(payload).encode()
    if headers is None:
        headers = (
            signed_headers(SETTINGS.hmac_secret, SETTINGS.api_token, body) if signed else {}
        )
    return RequestInfo("127.0.0.1", headers, body, payload, time.time())


def _payload(lat=25.0417, lon=121.5436, speed=22.0, status="in_service"):
    return {"bus_id": "307-A", "lat": lat, "lon": lon, "speed_kmh": speed,
            "status": status, "timestamp": None}


def test_valid_signed_request_accepted():
    assert _pipeline().evaluate(_req(_payload())).ok


def test_missing_token_rejected():
    d = _pipeline().evaluate(_req(_payload(), signed=False))
    assert not d.ok and d.status == 401


def test_bad_signature_rejected():
    bad = {"x-api-token": SETTINGS.api_token, "x-timestamp": str(int(time.time())),
           "x-nonce": "abc", "x-signature": "deadbeef"}
    d = _pipeline().evaluate(_req(_payload(), headers=bad))
    assert not d.ok and d.status == 401


def test_replayed_nonce_rejected_on_second_use():
    pipe = _pipeline()
    req = _req(_payload())
    first = pipe.evaluate(req)
    second = pipe.evaluate(req)  # identical bytes + headers = same nonce
    assert first.ok
    assert not second.ok and second.status == 401 and second.reason == "replayed_nonce"


def test_offroute_authenticated_request_rejected():
    # valid auth, inside geofence, under speed limit, but 300 m off the route
    from cybertransit.geo import destination_point

    off = destination_point((25.0417, 121.5436), 0.0, 300.0)
    d = _pipeline().evaluate(_req(_payload(lat=off[0], lon=off[1])))
    assert not d.ok and d.status == 422 and d.reason.startswith("off_route")


def test_unauthenticated_flood_does_not_starve_buses_on_the_same_ip():
    pipe = _pipeline()
    flood = [pipe.evaluate(_req(_payload(), signed=False)).status for _ in range(100)]
    assert flood.count(401) == SETTINGS.rate_limit_max_requests
    assert flood.count(429) == 100 - SETTINGS.rate_limit_max_requests
    assert pipe.evaluate(_req(_payload())).ok


def test_many_buses_can_share_one_gateway():
    pipe = _pipeline()
    for _ in range(3):
        for i in range(16):
            assert pipe.evaluate(_req({**_payload(), "bus_id": f"bus-{i}"})).ok


def test_one_bus_is_rate_limited_alone():
    pipe = _pipeline()
    n = SETTINGS.rate_limit_per_bus
    got = [pipe.evaluate(_req(_payload())) for _ in range(n + 1)]
    assert all(d.ok for d in got[:n])
    assert got[n].status == 429 and got[n].reason == "bus_rate_limited"
    assert pipe.evaluate(_req({**_payload(), "bus_id": "other"})).ok


def test_stolen_credential_cannot_flood_by_inventing_buses():
    pipe = _pipeline()
    n = SETTINGS.rate_limit_per_gateway
    got = [pipe.evaluate(_req({**_payload(), "bus_id": f"x{i}"})) for i in range(n + 20)]
    assert sum(d.ok for d in got) == n
    assert got[-1].reason == "gateway_rate_limited"
