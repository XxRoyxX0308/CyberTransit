"""Lab console: each attack damages the open lane and is stopped by the defended one."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from cybertransit.lab import Lab
from cybertransit.lab import attacks as atk
from cybertransit.lab.app import create_lab_app
from cybertransit.lab.lanes import layer_of


@pytest.fixture
def lab() -> Lab:
    lab = Lab()
    for bus in lab.feed.frames[0]["buses"]:
        lab.feed.send(bus)
    return lab


@pytest.fixture
def no_sleep(monkeypatch):
    async def instant(_s):
        return None

    monkeypatch.setattr(atk.asyncio, "sleep", instant)


def run_attack(lab: Lab, kind: str, **kw) -> atk.AttackRun:
    run = atk.AttackRun(kind, [lab.lanes["open"], lab.lanes["defended"]])
    asyncio.run(atk.RUNNERS[kind](lab, run, **kw))
    return run


def test_legit_feed_reaches_truth_and_both_lanes(lab):
    n = len(lab.feed.frames[0]["buses"])
    assert len(lab.truth.buses()) == n
    assert len(lab.lanes["open"].store.buses()) == n
    assert lab.lanes["defended"].counts[("legit", "accepted")] > 0


def test_teleport_hits_open_and_is_blocked_by_token(lab, no_sleep):
    run = run_attack(lab, "teleport")
    assert run.stats["open"].accepted == run.stats["open"].sent
    assert run.stats["defended"].accepted == 0
    assert set(run.stats["defended"].layers) == {"auth"}
    view = lab.state()["lanes"]
    assert view["open"]["metrics"]["tampered"] >= 1
    assert view["defended"]["metrics"]["tampered"] == 0


def test_status_spoof_shows_suspended_only_on_open(lab, no_sleep):
    run_attack(lab, "status")
    lanes = lab.state()["lanes"]
    assert lanes["open"]["metrics"]["suspended_stops"] > 0
    assert lanes["defended"]["metrics"]["suspended_stops"] == 0


def test_flood_fills_open_and_is_throttled(lab, no_sleep):
    run = run_attack(lab, "flood", duration=0.5)
    d = run.stats["defended"]
    assert run.stats["open"].accepted == run.stats["open"].sent
    assert d.accepted == 0 and d.layers["rate"] > d.layers["auth"]
    lanes = lab.state()["lanes"]
    assert lanes["open"]["metrics"]["phantom"] > 50
    assert lanes["defended"]["metrics"]["phantom"] == 0


def test_replay_is_blocked_by_anti_replay(lab, no_sleep):
    run = run_attack(lab, "replay", count=4)
    assert run.stats["open"].accepted == 4
    assert run.stats["defended"].accepted == 0
    assert set(run.stats["defended"].layers) == {"sig"}


def test_drift_is_stopped_by_map_matching(lab, no_sleep):
    run = run_attack(lab, "drift")
    assert run.stats["open"].accepted == 25
    d = run.stats["defended"]
    assert d.accepted > 0 and d.blocked > 0  # stealthy at first, then caught
    assert "route" in d.layers
    assert run.result["max_accepted_offroute_m"]["defended"] <= 120


def test_poison_lies_are_rejected(lab):
    run = run_attack(lab, "poison", steps=3, dt=1.0)
    assert run.stats["open"].accepted == 4
    d = run.stats["defended"]
    assert d.accepted == 1  # only the honest first report
    assert set(d.layers) == {"dynamic"}


def test_reason_to_layer():
    assert layer_of("off_route(130m)") == "route"
    assert layer_of("replayed_nonce") == "sig"
    assert layer_of("speed_mismatch(reported=2,implied=22)") == "dynamic"


def test_app_endpoints(lab):
    client = TestClient(create_lab_app(lab, autostart=False))
    meta = client.get("/lab/api/meta").json()
    assert len(meta["layers"]) == 7 and len(meta["attacks"]) == 6
    assert client.get("/lab").status_code == 200
    assert client.get("/lab/static/lab.js").status_code == 200

    state = client.get("/lab/api/state").json()
    assert set(state["lanes"]) == {"open", "defended"}
    assert state["cursor"] > 0

    # the CLI attack scripts can target a lane directly
    body = {"bus_id": "X-1", "lat": 25.04, "lon": 121.54, "speed_kmh": 10,
            "status": "in_service", "timestamp": None}
    assert client.post("/lanes/open/update", json=body).status_code == 200
    assert client.post("/lanes/defended/update", json=body).status_code == 401
    assert client.get("/lanes/defended/health").json()["defended"] is True
    assert client.post("/lab/api/attacks", json={"kind": "nope"}).status_code == 409
