"""Telemetry replayer.

Reads the cached Route 307 snapshot and posts each frame's bus positions to the
transport server every 3 seconds, looping. Each report's timestamp is re-stamped
to the send time, so the gap between consecutive reports matches real elapsed
time -- important once the physics/plausibility defense checks implied speed.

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

    def _send(self, client: httpx.Client, bus: dict) -> int:
        payload = {
            "bus_id": bus["bus_id"],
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
        route = self._snapshot["metadata"].get("route_name", "307")
        with httpx.Client(timeout=5.0) as client:
            self._detect_mode(client)
            print(
                f"Replaying route {route}: {len(frames)} frames every {self.interval_s}s "
                f"-> {self.server_url}  (loop={self.loop}, signed={self.signed})"
            )
            passes = 0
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
