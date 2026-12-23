"""The bundled synthetic traffic must never be mistaken for an attack."""

import json
import re
from pathlib import Path

import pytest

from cybertransit.config import LIVE_SNAPSHOT_PATH, SETTINGS
from cybertransit.feedcheck import honest_requests, rejected_reports
from cybertransit.pico import SIGNED_HEADERS, SimLink

ROOT = Path(__file__).resolve().parent.parent
SNAPSHOT = json.loads(SETTINGS.snapshot_path.read_text(encoding="utf-8"))


def test_bundled_snapshot_is_the_synthetic_one():
    assert SNAPSHOT["metadata"]["snapshot_kind"] == "synthetic"


@pytest.mark.parametrize("jitter_s", [0.0, 1.0])
def test_python_defense_accepts_every_honest_report(jitter_s):
    assert rejected_reports(SNAPSHOT, SETTINGS, jitter_s, seed=99, passes=3) == []


def test_pico_firmware_accepts_every_honest_report():
    gateway = SimLink().device.gateway
    start = None
    for req in honest_requests(SNAPSHOT, SETTINGS, 1.0, seed=7, passes=3):
        ms = int(req.received_at * 1000)
        if start is None:
            start = ms
            gateway.set_clock(ms, 0)
        headers = [req.headers[h] for h in SIGNED_HEADERS]
        assert gateway.check(req.raw_body, headers, ms - start) == (200, "ok")


def test_the_check_notices_a_feed_that_is_rejected():
    live = json.loads(LIVE_SNAPSHOT_PATH.read_text(encoding="utf-8"))
    assert {r.split("(")[0] for _, r in rejected_reports(live, SETTINGS, passes=1)} == {"off_route"}


def test_attacks_do_not_borrow_a_synthetic_bus_id():
    used = {b["bus_id"] for f in SNAPSHOT["frames"] for b in f["buses"]}
    sources = [*(ROOT / "attacks").glob("*.py"), ROOT / "cybertransit" / "lab" / "attacks.py"]
    named = set(re.findall(r'"(307-\w+)"', "".join(p.read_text(encoding="utf-8") for p in sources)))
    assert named and not named & used
