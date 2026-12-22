"""The legitimate Route 307 feed for the lab console.

Plays the snapshot exactly like :class:`cybertransit.replayer.Replayer` (same
pacing, same per-trip bus IDs, same signing) but in process: each report goes to
the ground-truth store and to every lane. Recent signed packets are kept per bus,
which is what an attacker on the LAN could have sniffed for the replay attack.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..config import SETTINGS
from ..replayer import frame_offsets, trip_id
from ..signing import signed_headers
from ..state import StateStore
from .lanes import Lane

TAIPEI_TZ = timezone(timedelta(hours=8))
GATEWAY_IP = "10.30.7.1"  # the bus operator's telemetry gateway


@dataclass
class Packet:
    """One legitimate request as it went over the wire."""

    sent_at: float
    body: bytes
    headers: dict[str, str]
    payload: dict


class LegitFeed:
    def __init__(self, truth: StateStore, lanes: list[Lane], snapshot_path: Path | None = None):
        self.truth = truth
        self.lanes = lanes
        snap = json.loads(Path(snapshot_path or SETTINGS.snapshot_path).read_text(encoding="utf-8"))
        self.frames: list[dict] = snap["frames"]
        self.offsets = frame_offsets(self.frames, SETTINGS.replay_interval_s)
        self.captured: dict[str, deque[Packet]] = defaultdict(lambda: deque(maxlen=30))
        self.frame_index = -1
        self.trip = 1
        self.next_frame_at: float | None = None
        self.started_at = time.time()

    def send(self, bus: dict) -> None:
        payload = {
            "bus_id": trip_id(bus["bus_id"], self.trip),
            "lat": bus["lat"],
            "lon": bus["lon"],
            "speed_kmh": bus["speed_kmh"],
            "status": bus["status"],
            "timestamp": datetime.now(TAIPEI_TZ).isoformat(timespec="seconds"),
        }
        body = json.dumps(payload).encode()
        headers = signed_headers(SETTINGS.hmac_secret, SETTINGS.api_token, body)
        headers["content-type"] = "application/json"
        now = time.time()
        self.truth.apply_update(
            payload["bus_id"], payload["lat"], payload["lon"],
            payload["speed_kmh"], payload["status"], payload["timestamp"],
        )
        for lane in self.lanes:
            lane.submit(body, headers, GATEWAY_IP, "legit", now=now)
        self.captured[payload["bus_id"]].append(Packet(now, body, headers, payload))

    async def run(self) -> None:
        while True:
            start = time.monotonic()
            wall = time.time()
            for i, (frame, offset) in enumerate(zip(self.frames, self.offsets)):
                self.next_frame_at = wall + offset
                await asyncio.sleep(max(0.0, start + offset - time.monotonic()))
                self.frame_index = i
                for bus in frame["buses"]:
                    self.send(bus)
                if i + 1 < len(self.frames):
                    self.next_frame_at = wall + self.offsets[i + 1]
            self.next_frame_at = time.time() + SETTINGS.replay_interval_s
            await asyncio.sleep(SETTINGS.replay_interval_s)
            self.trip += 1

    def status(self) -> dict:
        return {
            "frame": self.frame_index + 1,
            "frames": len(self.frames),
            "trip": self.trip,
            "duration_s": self.offsets[-1] if self.offsets else 0,
            "next_frame_in": (
                None if self.next_frame_at is None else max(0.0, self.next_frame_at - time.time())
            ),
        }
