#!/usr/bin/env python3
"""Fetch a fresh LIVE Route 307 snapshot from the TDX open-data platform.

Requires free TDX OAuth2 credentials in the environment (or a local .env):

    TDX_CLIENT_ID=...
    TDX_CLIENT_SECRET=...

The script authenticates with the client-credentials grant, pulls the Route 307
stop geometry once, then polls real-time bus positions several times to build a
replayable multi-frame snapshot in the same schema as the bundled generator.

Run:  python scripts/fetch_snapshot.py [--frames 30] [--interval 3] [--direction 0]

Attribution: 資料來源：交通部運輸資料流通服務平臺 (TDX)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402

from cybertransit import ATTRIBUTION  # noqa: E402
from cybertransit.config import SETTINGS  # noqa: E402

try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # pragma: no cover
    pass

TAIPEI_TZ = timezone(timedelta(hours=8))
AUTH_URL = "https://tdx.transportdata.tw/auth/realms/TDXConnect/protocol/openid-connect/token"
BASE = "https://tdx.transportdata.tw/api/basic/v2/Bus"
CITY = "Taipei"
ROUTE = "307"


def get_token(client_id: str, client_secret: str) -> str:
    resp = httpx.post(
        AUTH_URL,
        data={
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": client_secret,
        },
        timeout=15.0,
    )
    resp.raise_for_status()
    return resp.json()["access_token"]


def _auth_get(token: str, url: str, params: dict, max_retries: int = 5) -> list:
    headers = {"authorization": f"Bearer {token}"}
    for attempt in range(max_retries):
        resp = httpx.get(url, params=params, headers=headers, timeout=20.0)
        if resp.status_code == 429:
            # TDX rate limit: honour Retry-After, else back off exponentially.
            retry_after = resp.headers.get("Retry-After")
            wait = float(retry_after) if retry_after else float(2**attempt)
            wait = min(wait, 30.0)
            print(
                f"  TDX rate limit (429); waiting {wait:.0f}s "
                f"(attempt {attempt + 1}/{max_retries})",
                file=sys.stderr,
            )
            time.sleep(wait)
            continue
        resp.raise_for_status()
        return resp.json()
    raise SystemExit(
        "TDX kept returning 429 (rate limited). The free tier has strict per-second "
        "and daily quotas that repeated runs can exhaust.\n"
        "Options: wait a few minutes and retry, lower --frames, or just use the "
        "bundled snapshot (the lab runs fully offline):\n"
        "    python scripts/generate_snapshot.py"
    )


def fetch_stops(token: str, direction: int) -> list[dict]:
    url = f"{BASE}/StopOfRoute/City/{CITY}"
    rows = _auth_get(
        token,
        url,
        {"$filter": f"RouteName/Zh_tw eq '{ROUTE}'", "$format": "JSON"},
    )
    for group in rows:
        if group.get("Direction") == direction:
            stops = []
            for i, s in enumerate(group.get("Stops", [])):
                pos = s.get("StopPosition", {})
                stops.append(
                    {
                        "sequence": s.get("StopSequence", i + 1),
                        "stop_id": s.get("StopID", f"TPE-307-{i + 1:02d}"),
                        "name_zh": s.get("StopName", {}).get("Zh_tw", ""),
                        "name_en": s.get("StopName", {}).get("En", ""),
                        "lat": pos.get("PositionLat"),
                        "lon": pos.get("PositionLon"),
                    }
                )
            return stops
    raise RuntimeError(f"No stops found for route {ROUTE} direction {direction}")


def fetch_positions(token: str, direction: int) -> list[dict]:
    url = f"{BASE}/RealTimeByFrequency/City/{CITY}"
    rows = _auth_get(
        token,
        url,
        {"$filter": f"RouteName/Zh_tw eq '{ROUTE}'", "$format": "JSON"},
    )
    buses = []
    for r in rows:
        if r.get("Direction") != direction:
            continue
        pos = r.get("BusPosition", {})
        buses.append(
            {
                "bus_id": r.get("PlateNumb", "unknown"),
                "lat": pos.get("PositionLat"),
                "lon": pos.get("PositionLon"),
                "speed_kmh": float(r.get("Speed", 0) or 0),
                "status": "in_service",
                "timestamp": datetime.now(TAIPEI_TZ).isoformat(timespec="seconds"),
            }
        )
    return buses


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames", type=int, default=30,
                    help="real-time polls to capture (fewer = gentler on TDX quota)")
    ap.add_argument("--interval", type=float, default=SETTINGS.replay_interval_s)
    ap.add_argument("--direction", type=int, default=0)
    args = ap.parse_args()

    cid = os.environ.get("TDX_CLIENT_ID")
    secret = os.environ.get("TDX_CLIENT_SECRET")
    if not cid or not secret:
        print(
            "TDX_CLIENT_ID / TDX_CLIENT_SECRET not set.\n"
            "Add them to a local .env (see .env.example) or use the bundled snapshot:\n"
            "    python scripts/generate_snapshot.py",
            file=sys.stderr,
        )
        raise SystemExit(2)

    print("Authenticating with TDX ...")
    token = get_token(cid, secret)
    print("Fetching Route 307 stops ...")
    stops = fetch_stops(token, args.direction)
    polyline = [[s["lat"], s["lon"]] for s in stops]

    print(f"Polling live positions: {args.frames} frames every {args.interval}s ...")
    frames = []
    start = None
    for f in range(args.frames):
        buses = fetch_positions(token, args.direction)
        # Measured, not assumed: a 429 back-off can stretch the gap to 30+ s.
        polled = time.monotonic()
        start = polled if start is None else start
        frames.append({"index": f, "offset_s": round(polled - start, 1), "buses": buses})
        print(f"  frame {f + 1}/{args.frames}: {len(buses)} buses", end="\r", flush=True)
        if f < args.frames - 1:
            time.sleep(args.interval)
    print()

    snapshot = {
        "metadata": {
            "route_name": ROUTE,
            "direction": args.direction,
            "direction_label": f"TDX live direction {args.direction}",
            "snapshot_kind": "tdx-live",
            "generated_at": datetime.now(TAIPEI_TZ).isoformat(),
            "frame_interval_s": args.interval,
            "attribution": ATTRIBUTION,
        },
        "stops": stops,
        "route_polyline": polyline,
        "frames": frames,
    }
    out = SETTINGS.snapshot_path
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote live snapshot to {out}: {len(stops)} stops, {len(frames)} frames")


if __name__ == "__main__":
    main()
