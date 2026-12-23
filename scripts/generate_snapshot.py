#!/usr/bin/env python3
"""Generate the bundled Route 307 snapshot: real stops, synthetic buses.

The stops come from the recorded TDX capture (``data/tdx_route_307_live.json``). The
buses are simulated: they drive the line between the stops with limited acceleration
and wait at each stop. Because they stay exactly on that line, none is mistaken for an
off-route bus, which happens to about 10 % of the recorded reports.

Before anything is written, the traffic is run through the full defense, with uneven
arrival times. If a single honest report is rejected, no file is written.

Run:  python scripts/generate_snapshot.py
"""

from __future__ import annotations

import json
import random
import sys
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cybertransit import ATTRIBUTION  # noqa: E402
from cybertransit.config import LIVE_SNAPSHOT_PATH, SETTINGS  # noqa: E402
from cybertransit.feedcheck import rejected_reports  # noqa: E402
from cybertransit.geo import (  # noqa: E402
    haversine_m,
    point_at_distance,
    polyline_length_m,
)

TAIPEI_TZ = timezone(timedelta(hours=8))
NUM_BUSES = 10
NUM_FRAMES = 90  # 90 frames x 3 s = 4.5 min replay loop
FRAME_INTERVAL_S = SETTINGS.replay_interval_s
SEED = 307
TICK_S = 0.5
ACCEL = 1.0  # m/s^2, for speeding up and braking


def _drive(rng: random.Random, stops_m: list[float], start_m: float, end_m: float):
    """Yield (offset_m, average km/h, waiting) for each frame."""
    pos, speed, wait = start_m, 0.0, 0.0
    cruise = rng.uniform(28, 40) / 3.6
    ahead = [s for s in stops_m if s > start_m + 1.0]
    while True:
        before = pos
        for _ in range(round(FRAME_INTERVAL_S / TICK_S)):
            if wait > 0:
                wait -= TICK_S
                continue
            target = ahead[0] if ahead else end_m
            gap = target - pos
            # Fastest speed from which the bus can still brake for the next stop.
            brake = (2 * ACCEL * max(0.0, gap)) ** 0.5
            speed = min(speed + ACCEL * TICK_S, cruise, brake)
            step = max(speed, 0.5) * TICK_S
            if step >= gap - 0.5:
                pos, speed = target, 0.0
                wait = rng.uniform(6, 18) if ahead else float("inf")
                if ahead:
                    ahead.pop(0)
                    cruise = rng.uniform(28, 40) / 3.6
            else:
                pos += step
        yield pos, (pos - before) / FRAME_INTERVAL_S * 3.6, pos == before


def build_snapshot() -> dict:
    rng = random.Random(SEED)
    live = json.loads(LIVE_SNAPSHOT_PATH.read_text(encoding="utf-8"))
    stops = live["stops"]
    polyline = [(s["lat"], s["lon"]) for s in stops]
    length = polyline_length_m(polyline)
    stops_m = [0.0]
    for a, b in zip(polyline, polyline[1:]):
        stops_m.append(stops_m[-1] + haversine_m(a, b))

    # Spread over the route. The names must differ from the bus IDs the attacks use.
    buses = {
        f"SIM-{i + 1:02d}": _drive(rng, stops_m, length * (0.02 + 0.09 * i), length)
        for i in range(NUM_BUSES)
    }
    base_time = datetime(2026, 12, 24, 8, 0, 0, tzinfo=TAIPEI_TZ)
    frames = []
    for f in range(NUM_FRAMES):
        rows = []
        for bus_id, drive in buses.items():
            offset, speed, waiting = next(drive)
            lat, lon = point_at_distance(polyline, offset)
            rows.append(
                {
                    "bus_id": bus_id,
                    "lat": round(lat, 6),
                    "lon": round(lon, 6),
                    "speed_kmh": round(speed, 1),
                    "status": "at_stop" if waiting else "in_service",
                    "timestamp": (base_time + timedelta(seconds=f * FRAME_INTERVAL_S)).isoformat(),
                }
            )
        frames.append({"index": f, "offset_s": f * FRAME_INTERVAL_S, "buses": rows})

    return {
        "metadata": {
            "route_name": "307",
            "direction": live["metadata"]["direction"],
            "direction_label": f"{stops[0]['name_zh']} → {stops[-1]['name_zh']}",
            "snapshot_kind": "synthetic",
            "generated_at": datetime.now(TAIPEI_TZ).isoformat(timespec="seconds"),
            "frame_interval_s": FRAME_INTERVAL_S,
            "route_length_m": round(length, 1),
            "attribution": ATTRIBUTION,
            "note": "Stop positions are real (TDX). Bus positions are simulated.",
        },
        "stops": stops,
        "route_polyline": [list(p) for p in polyline],
        "frames": frames,
    }


def main() -> int:
    snapshot = build_snapshot()
    for seed in range(5):
        rejected = rejected_reports(snapshot, replace(SETTINGS), jitter_s=1.0, seed=seed)
        if rejected:
            print(f"not written: the defense rejects honest reports: {rejected[:5]}",
                  file=sys.stderr)
            return 1
    out = SETTINGS.snapshot_path
    out.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"Wrote {out}\n  route 307: {len(snapshot['stops'])} stops, {NUM_BUSES} synthetic "
        f"buses, {len(snapshot['frames'])} frames; no honest report rejected"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
