"""One scripted scenario, judged by the Python defense, to compare the Pico against.

It mixes the recorded Route 307 feed (harder to judge than the synthetic one) with attacks on every defense layer. Each vector
carries its own time, so minutes of traffic can be checked in seconds.
"""

from __future__ import annotations

import json
from dataclasses import replace

from .config import LIVE_SNAPSHOT_PATH, SETTINGS
from .geo import bearing_deg, destination_point, point_at_distance
from .replayer import frame_offsets
from .security import RequestInfo, SecurityPipeline
from .signing import NONCE_HEADER, SIGNATURE_HEADER, TIMESTAMP_HEADER, TOKEN_HEADER, sign
from .state import RouteModel

START_MS = 1_800_000_000_000
HEADER_NAMES = (TOKEN_HEADER, TIMESTAMP_HEADER, NONCE_HEADER, SIGNATURE_HEADER)


def reason_key(reason: str) -> str:
    return reason.split("(", 1)[0]


class _Script:
    def __init__(self) -> None:
        self.packets: list[dict] = []

    def add(self, name, t_s, bus, point, speed, status="in_service", signed=True, age_s=0,
            secret=SETTINGS.hmac_secret) -> dict:
        body = json.dumps({
            "bus_id": bus, "lat": round(point[0], 6), "lon": round(point[1], 6),
            "speed_kmh": speed, "status": status, "timestamp": None,
        })
        t = START_MS + int(t_s * 1000)
        ts, nonce = str(t // 1000 - age_s), f"nonce-{len(self.packets)}"
        h = [SETTINGS.api_token, ts, nonce, sign(secret, body.encode(), ts, nonce)]
        packet = {"name": name, "t": t, "h": h if signed else [""] * 4, "body": body}
        self.packets.append(packet)
        return packet

    def again(self, packet, t_s) -> None:
        self.packets.append({**packet, "name": "replay", "t": START_MS + int(t_s * 1000)})


def build_vectors(route: RouteModel) -> list[dict]:
    s = _Script()

    def on_route(metres):
        return point_at_distance(route.polyline, metres)

    snap = json.loads(LIVE_SNAPSHOT_PATH.read_text(encoding="utf-8"))
    offsets = frame_offsets(snap["frames"], SETTINGS.replay_interval_s)
    for frame, offset in zip(snap["frames"], offsets):
        for bus in frame["buses"]:
            s.add("feed", offset, bus["bus_id"], (bus["lat"], bus["lon"]),
                  bus["speed_kmh"], bus["status"])

    # Attacks during the feed, each on its own bus.
    here = on_route(2000)
    s.add("spoof", 1, "spoof", (22.6273, 120.3014), 850.0, signed=False)
    s.again(s.add("captured", 2, "victim", here, 24.0), 3)
    s.add("stale", 4, "victim", here, 24.0, age_s=60)
    s.add("forged", 5, "victim", here, 24.0, secret="guess")
    s.add("status", 6, "static", here, 0.0, status="hijacked")
    s.add("speeding", 6, "static", here, 850.0)
    s.add("far away", 6, "static", (22.6273, 120.3014), 20.0)
    s.add("teleport", 7, "jump", here, 20.0)
    s.add("teleport", 10, "jump", on_route(3000), 20.0)
    for i in range(1, 26):  # stealth drift
        p, ahead = on_route(1000 + 10 * i), on_route(1005 + 10 * i)
        s.add("drift", 10 + i, "drift", destination_point(p, bearing_deg(p, ahead) + 90, 12 * i),
              56.0)
    for i in range(12):
        s.add("poison", 10 + i, "poison", on_route(2000 + 6.1 * i), 2.0)
        s.add("slow poison", 10 + 6 * i, "poison-6s", on_route(2000 + 36.7 * i), 2.0)
        s.add("honest", 10 + 6 * i, "honest-6s", on_route(2000 + 36.7 * i), 22.0)

    # A steady bus, then hops back: under every speed limit and on the route, but not a
    # movement a bus going the other way can make.
    for i in range(12):
        s.add("steady", 20 + 3 * i, "hopper", on_route(2000 + 17 * i), 20.0)
    s.add("hop", 56, "hopper", on_route(2187 - 70), 60.0)
    s.add("steady", 59, "hopper", on_route(2000 + 17 * 13), 20.0)

    # Floods, after the feed so their shared limits do not blur the cases above.
    end = offsets[-1] + 30
    for i in range(60):
        s.add("flood", end + i * 0.02, f"flood-{i}", here, 20.0, signed=False)
        s.add("one bus", end + i * 0.02, "chatty", here, 20.0)
    for i in range(200):
        s.add("stolen key", end + 30 + i * 0.02, f"fake-{i % 40}", here, 20.0)

    vectors = sorted(s.packets, key=lambda p: p["t"])
    pipe = SecurityPipeline(route, replace(SETTINGS))
    pipe.audit.record = lambda *args: None
    for v in vectors:
        d = pipe.evaluate(RequestInfo(
            "usb", dict(zip(HEADER_NAMES, v["h"])), v["body"].encode(),
            json.loads(v["body"]), v["t"] / 1000,
        ))
        v["expect"] = [d.status, reason_key(d.reason)]
    return vectors
