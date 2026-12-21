"""Telemetry replayer.

Reads the cached Route 307 snapshot and posts each frame's bus positions to the
transport server, looping. Frames are paced by the times they were recorded: every
3 s for the bundled snapshot, but with longer pauses for a live TDX capture, where
rate limiting spread the polls out. Playing those at a fixed 3 s would fast-forward
the buses to impossible speeds, and the defense would rightly reject them. Each
report's timestamp is re-stamped to the send time.

Each pass after the first is a new trip with new bus IDs (``307-A/2``). Reusing the
IDs would make every bus jump from the end of the route back to the start.

The replayer auto-detects whether the server is defended (via ``/health``) and, if
so, signs every request with the API token + HMAC so legitimate replay keeps
working against the hardened server.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from .config import SETTINGS
from .signing import signed_headers

TAIPEI_TZ = timezone(timedelta(hours=8))


def frame_offsets(frames: list[dict], default_interval_s: float) -> list[float]:
    """Seconds from the first frame to each frame, from the recorded timestamps.

    Falls back to a fixed interval when timestamps are missing or go backwards.
    """
    fixed = [i * default_interval_s for i in range(len(frames))]
    try:
        times = [
            max(datetime.fromisoformat(b["timestamp"]) for b in f["buses"]) for f in frames
        ]
    except (KeyError, TypeError, ValueError):
        return fixed
    offsets = [(t - times[0]).total_seconds() for t in times]
    if any(b <= a for a, b in zip(offsets, offsets[1:])):
        return fixed
    return offsets


def trip_id(bus_id: str, trip: int) -> str:
    return bus_id if trip == 1 else f"{bus_id}/{trip}"


class Replayer:
    def __init__(
        self,
        server_url: str | None = None,
        snapshot_path: Path | None = None,
        interval_s: float | None = None,
        loop: bool = True,
        signed: bool | None = None,
    ):
        self.server_url = (server_url or SETTINGS.base_url()).rstrip("/")
        self.snapshot_path = snapshot_path or SETTINGS.snapshot_path
        self.interval_s = interval_s or SETTINGS.replay_interval_s
        self.fixed_pace = interval_s is not None
        self.loop = loop
        self.signed = signed
        self._snapshot = json.loads(Path(self.snapshot_path).read_text(encoding="utf-8"))

    def _detect_mode(self, client: httpx.Client) -> None:
        if self.signed is not None:
            return
        try:
            self.signed = bool(client.get(f"{self.server_url}/health").json().get("defended"))
        except httpx.HTTPError:
            self.signed = False

    def _headers(self, body: bytes) -> dict[str, str]:
        if self.signed:
            h = signed_headers(SETTINGS.hmac_secret, SETTINGS.api_token, body)
            h["content-type"] = "application/json"
            return h
        return {"content-type": "application/json"}

    def _send(self, client: httpx.Client, bus: dict, trip: int = 1) -> int:
        payload = {
            "bus_id": trip_id(bus["bus_id"], trip),
            "lat": bus["lat"],
            "lon": bus["lon"],
            "speed_kmh": bus["speed_kmh"],
            "status": bus["status"],
            "timestamp": datetime.now(TAIPEI_TZ).isoformat(timespec="seconds"),
        }
        body = json.dumps(payload).encode()
        resp = client.post(f"{self.server_url}/update", content=body, headers=self._headers(body))
        return resp.status_code

    def run(self) -> None:
        frames = self._snapshot["frames"]
        if self.fixed_pace:
            offsets = [i * self.interval_s for i in range(len(frames))]
        else:
            offsets = frame_offsets(frames, self.interval_s)
        route = self._snapshot["metadata"].get("route_name", "307")
        with httpx.Client(timeout=5.0) as client:
            self._detect_mode(client)
            print(
                f"Replaying route {route}: {len(frames)} frames over "
                f"{offsets[-1] if offsets else 0:.0f}s "
                f"-> {self.server_url}  (loop={self.loop}, signed={self.signed})"
            )
            passes = 0
            while True:
                start = time.monotonic()
                for frame, offset in zip(frames, offsets):
                    time.sleep(max(0.0, start + offset - time.monotonic()))
                    accepted = 0
                    for bus in frame["buses"]:
                        try:
                            code = self._send(client, bus, passes + 1)
                            accepted += 1 if code < 400 else 0
                        except httpx.HTTPError as exc:
                            print(f"  send error: {exc}")
                    print(
                        f"  frame {frame['index']:>3}  "
                        f"buses={len(frame['buses'])}  accepted={accepted}",
                        end="\r",
                        flush=True,
                    )
                time.sleep(self.interval_s)
                passes += 1
                print(f"\n  completed pass {passes}")
                if not self.loop:
                    break
