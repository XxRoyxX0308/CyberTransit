"""Lab console: each attack damages the open lane and is stopped by the defended one."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from cybertransit.lab import Lab
from cybertransit.lab import attacks as atk
from cybertransit.lab.app import create_lab_app
from cybertransit.lab.lanes import layer_of
from cybertransit.pico import PicoError, PicoPipeline, SimLink, connect_pico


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


# -- the Pico lane, with the firmware simulated ----------------------------------------


@pytest.fixture
def pico_lab(lab) -> Lab:
    return Lab(lab.route, connect_pico(lab.route, sim=True))


async def _run_with_pico(lab: Lab, kind: str, **kw) -> atk.AttackRun:
    """Run an attack while the lane's worker is running, after one feed frame."""
    lab.start_pico()
    try:
        for bus in lab.feed.frames[0]["buses"]:
            lab.feed.send(bus)
        run = atk.AttackRun(kind, list(lab.lanes.values()))
        await atk.RUNNERS[kind](lab, run, **kw)
        await asyncio.wait_for(run.settle(), 20)
        await asyncio.wait_for(lab.lanes["pico"].drain(), 20)
        return run
    finally:
        await lab.stop()


def _verdicts(run, lane):
    st = run.stats[lane]
    return st.sent, st.accepted, dict(st.layers)


@pytest.mark.parametrize("kind", ["teleport", "status", "replay"])
def test_pico_lane_agrees_with_the_defended_lane(pico_lab, no_sleep, kind):
    run = asyncio.run(_run_with_pico(pico_lab, kind))
    assert run.stats["open"].accepted == run.stats["open"].sent
    assert _verdicts(run, "pico") == _verdicts(run, "defended")
    lanes = pico_lab.state()["lanes"]
    assert lanes["pico"]["counts"] == lanes["defended"]["counts"]
    assert lanes["pico"]["active_layers"] == lanes["defended"]["active_layers"]


def test_flood_does_not_delay_real_buses_on_the_pico_lane(pico_lab, no_sleep):
    run = asyncio.run(_run_with_pico(pico_lab, "flood", duration=0.5))
    st = run.stats["pico"]
    assert st.sent == st.blocked == 80 and st.layers["rate"] == 50

    # Queue a flood first and one real report last: it must be judged second.
    lane, order = pico_lab.lanes["pico"], []
    for i in range(5):
        lane.submit(b"{}", {}, "attacker", "flood", done=lambda r: None)
    lane.submit(b"{}", {}, "gateway", "legit")
    while lane._queues:
        order.append(lane._next().ip)
    assert order[:2] == ["attacker", "gateway"]


def test_pico_button_opens_the_lane_and_reset_clears_it(pico_lab, no_sleep):
    lane, link = pico_lab.lanes["pico"], pico_lab.pico.link
    link.emit(link.device.poll_button(True, link.uptime_ms()))
    link.device.gateway.defended = False
    pico_lab.pico._on_line(b'{"ev": "mode", "defended": false}')
    run = asyncio.run(_run_with_pico(pico_lab, "teleport"))
    assert run.stats["pico"].accepted == run.stats["pico"].sent
    assert lane.active_layers() == [] and lane.events[-1].layers_on == 0
    lane.clear()
    assert not lane.store.buses() and not lane.counts


def test_unplugged_pico_refuses_packets_and_the_page_still_works(lab, no_sleep):
    def connect():
        raise PicoError("unplugged")

    broken = Lab(lab.route, PicoPipeline(connect))
    run = asyncio.run(_run_with_pico(broken, "teleport"))
    assert run.stats["pico"].accepted == 0 and set(run.stats["pico"].layers) == {"link"}
    assert broken.state()["lanes"]["pico"]["device"]["connected"] is False


def test_pico_lane_over_http_and_reset(pico_lab):
    with TestClient(create_lab_app(pico_lab)) as client:
        assert client.get("/lab/api/meta").json()["lanes"] == ["open", "defended", "pico"]
        body = {"bus_id": "X-1", "lat": 25.04, "lon": 121.54, "speed_kmh": 10,
                "status": "in_service", "timestamp": None}
        assert client.post("/lanes/pico/update", json=body).status_code == 401
        assert client.post("/lab/api/reset").status_code == 200
        assert client.post("/lanes/pico/update", json=body).status_code == 401
        assert client.get("/lab/api/state").json()["lanes"]["pico"]["device"]["port"] == "simulator"
