"""Telemetry replayer.

Reads the cached Route 307 snapshot and posts each frame's bus positions to the
transport server every 3 seconds, looping. Each report's timestamp is re-stamped
to the send time, so the gap between consecutive reports matches real elapsed
time — important once the physics/plausibility defense checks implied speed.

The defense phase extends this client to sign requests so legitimate replay keeps
working against the hardened server.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from .config import SETTINGS

TAIPEI_TZ = timezone(timedelta(hours=8))


class Replayer:
    def __init__(
        self,
        server_url: str | None = None,
        snapshot_path: Path | None = None,
        interval_s: float | None = None,
        loop: bool = True,
    ):
        self.server_url = (server_url or SETTINGS.base_url()).rstrip("/")
        self.snapshot_path = snapshot_path or SETTINGS.snapshot_path
        self.interval_s = interval_s or SETTINGS.replay_interval_s
        self.loop = loop
        self._snapshot = json.loads(Path(self.snapshot_path).read_text(encoding="utf-8"))

    # --- extension point: the defense phase adds auth/signature headers here ---
    def decorate(self, payload: dict) -> dict[str, str]:
        return {}

    def _send(self, client: httpx.Client, bus: dict) -> int:
        payload = {
            "bus_id": bus["bus_id"],
            "lat": bus["lat"],
            "lon": bus["lon"],
            "speed_kmh": bus["speed_kmh"],
            "status": bus["status"],
            "timestamp": datetime.now(TAIPEI_TZ).isoformat(timespec="seconds"),
        }
        headers = self.decorate(payload)
        resp = client.post(f"{self.server_url}/update", json=payload, headers=headers)
        return resp.status_code

    def run(self) -> None:
        frames = self._snapshot["frames"]
        route = self._snapshot["metadata"].get("route_name", "307")
        print(
            f"Replaying route {route}: {len(frames)} frames "
            f"every {self.interval_s}s -> {self.server_url}  (loop={self.loop})"
        )
        passes = 0
        with httpx.Client(timeout=5.0) as client:
            while True:
                for frame in frames:
                    accepted = 0
                    for bus in frame["buses"]:
                        try:
                            code = self._send(client, bus)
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
