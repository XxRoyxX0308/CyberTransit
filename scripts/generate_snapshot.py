#!/usr/bin/env python3
"""Generate the bundled offline Route 307 snapshot.

The snapshot mirrors the shape of a live TDX pull (see ``fetch_snapshot.py``) but
is fully reproducible and works offline. Stop coordinates follow the real Route
307 corridor through central Taipei (Banqiao -> Houshanpi along Zhongxiao Rd).

Bus motion is integrated from a per-frame speed profile, so each reported
``speed_kmh`` is physically consistent with the distance moved over the 3 s
frame interval. That matters: legitimate replayed telemetry must pass the
plausibility, physics, and map-matching defenses added in later phases.

Run:  python scripts/generate_snapshot.py
"""

from __future__ import annotations

import json
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cybertransit import ATTRIBUTION  # noqa: E402
from cybertransit.config import SETTINGS  # noqa: E402
from cybertransit.geo import point_at_distance, polyline_length_m  # noqa: E402

TAIPEI_TZ = timezone(timedelta(hours=8))

# Real Route 307 corridor stops (Banqiao -> Houshanpi), west to east.
# Coordinates follow the actual corridor; use fetch_snapshot.py for exact TDX data.
STOPS: list[dict] = [
    {"name_zh": "板橋", "name_en": "Banqiao", "lat": 25.0098, "lon": 121.4590},
    {"name_zh": "萬板橋", "name_en": "Wanban Bridge", "lat": 25.0233, "lon": 121.4860},
    {"name_zh": "萬華", "name_en": "Wanhua", "lat": 25.0333, "lon": 121.4999},
    {"name_zh": "西門", "name_en": "Ximen", "lat": 25.0421, "lon": 121.5076},
    {"name_zh": "台北車站(忠孝)", "name_en": "Taipei Main (Zhongxiao)", "lat": 25.0455, "lon": 121.5140},
    {"name_zh": "善導寺", "name_en": "Shandao Temple", "lat": 25.0446, "lon": 121.5230},
    {"name_zh": "忠孝新生", "name_en": "Zhongxiao Xinsheng", "lat": 25.0417, "lon": 121.5331},
    {"name_zh": "忠孝復興", "name_en": "Zhongxiao Fuxing", "lat": 25.0417, "lon": 121.5436},
    {"name_zh": "忠孝敦化", "name_en": "Zhongxiao Dunhua", "lat": 25.0417, "lon": 121.5516},
    {"name_zh": "國父紀念館", "name_en": "SYS Memorial Hall", "lat": 25.0411, "lon": 121.5576},
    {"name_zh": "市政府", "name_en": "Taipei City Hall", "lat": 25.0410, "lon": 121.5637},
    {"name_zh": "永春", "name_en": "Yongchun", "lat": 25.0407, "lon": 121.5760},
    {"name_zh": "後山埤", "name_en": "Houshanpi", "lat": 25.0451, "lon": 121.5820},
]

NUM_BUSES = 3
NUM_FRAMES = 90           # 90 frames x 3 s = 4.5 min replay loop
FRAME_INTERVAL_S = SETTINGS.replay_interval_s
SEED = 307


def _speed_profile(rng: random.Random, n: int) -> list[float]:
    """A realistic urban speed sequence in km/h: cruise ~22, dwell near stops."""
    speeds: list[float] = []
    cruise = 22.0
    for _ in range(n):
        if rng.random() < 0.18:           # ~1 in 5 frames: slowing for a stop
            speeds.append(round(rng.uniform(0.0, 6.0), 1))
        else:
            speeds.append(round(max(5.0, rng.gauss(cruise, 4.0)), 1))
    return speeds


def build_snapshot() -> dict:
    rng = random.Random(SEED)
    polyline = [(s["lat"], s["lon"]) for s in STOPS]
    route_len_m = polyline_length_m(polyline)

    base_time = datetime(2026, 12, 17, 8, 0, 0, tzinfo=TAIPEI_TZ)

    # Each bus starts at a different offset along the first half of the route.
    buses = []
    for i in range(NUM_BUSES):
        start = route_len_m * (0.05 + 0.18 * i)
        buses.append(
            {
                "bus_id": f"307-{chr(ord('A') + i)}",
                "offset_m": start,
                "speeds": _speed_profile(rng, NUM_FRAMES),
            }
        )

    frames = []
    for f in range(NUM_FRAMES):
        ts = (base_time + timedelta(seconds=f * FRAME_INTERVAL_S)).isoformat()
        frame_buses = []
        for bus in buses:
            speed_kmh = bus["speeds"][f]
            # advance distance = speed(m/s) * dt, keeping bus on the route.
            bus["offset_m"] += (speed_kmh / 3.6) * FRAME_INTERVAL_S
            if bus["offset_m"] > route_len_m:     # loop the bus back onto the route
                bus["offset_m"] -= route_len_m
            lat, lon = point_at_distance(polyline, bus["offset_m"])
            status = "at_stop" if speed_kmh < 3.0 else "in_service"
            frame_buses.append(
                {
                    "bus_id": bus["bus_id"],
                    "lat": round(lat, 6),
                    "lon": round(lon, 6),
                    "speed_kmh": speed_kmh,
                    "status": status,
                    "timestamp": ts,
                }
            )
        frames.append({"index": f, "offset_s": f * FRAME_INTERVAL_S, "buses": frame_buses})

    stops = [
        {
            "sequence": i + 1,
            "stop_id": f"TPE-307-{i + 1:02d}",
            "name_zh": s["name_zh"],
            "name_en": s["name_en"],
            "lat": s["lat"],
            "lon": s["lon"],
        }
        for i, s in enumerate(STOPS)
    ]

    return {
        "metadata": {
            "route_name": "307",
            "direction": 0,
            "direction_label": "Banqiao -> Houshanpi (eastbound)",
            "snapshot_kind": "bundled-synthetic",
            "generated_at": datetime.now(TAIPEI_TZ).isoformat(),
            "frame_interval_s": FRAME_INTERVAL_S,
            "route_length_m": round(route_len_m, 1),
            "attribution": ATTRIBUTION,
            "note": (
                "Bundled offline snapshot derived from the real Route 307 "
                "corridor. Run scripts/fetch_snapshot.py with TDX credentials "
                "for exact live data."
            ),
        },
        "stops": stops,
        "route_polyline": [[s["lat"], s["lon"]] for s in STOPS],
        "frames": frames,
    }


def main() -> None:
    snapshot = build_snapshot()
    out = SETTINGS.snapshot_path
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    meta = snapshot["metadata"]
    print(f"Wrote {out}")
    print(
        f"  route 307: {len(snapshot['stops'])} stops, "
        f"{len(snapshot['frames'])} frames, "
        f"{meta['route_length_m']} m corridor"
    )


if __name__ == "__main__":
    main()
