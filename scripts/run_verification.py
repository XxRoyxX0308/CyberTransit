#!/usr/bin/env python3
"""End-to-end verification harness.

Reruns every attack against a fresh OPEN server and a fresh DEFENDED server and
tabulates the contrast, proving each defense layer does its job. Writes captured
output and a results table under ``docs/evidence/`` and prints a summary.

Each scenario gets its own fresh server because all lab clients share the
127.0.0.1 source IP, so a flood's rate-limit state would otherwise bleed into the
next attack.

Run:  python scripts/run_verification.py
"""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402

from cybertransit.config import SETTINGS  # noqa: E402
from cybertransit.geo import point_at_distance  # noqa: E402
from cybertransit.signing import signed_headers  # noqa: E402
from cybertransit.state import RouteModel  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
EVIDENCE = ROOT / "docs" / "evidence"
PY = sys.executable


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def start_server(defended: bool) -> tuple[subprocess.Popen, str]:
    port = _free_port()
    cmd = [PY, "-m", "cybertransit.cli", "serve", "--port", str(port)]
    if defended:
        cmd.append("--defended")
    proc = subprocess.Popen(cmd, cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://127.0.0.1:{port}"
    for _ in range(60):
        try:
            if httpx.get(f"{base}/health", timeout=1.0).status_code == 200:
                return proc, base
        except httpx.HTTPError:
            time.sleep(0.25)
    proc.terminate()
    raise RuntimeError(f"server (defended={defended}) failed to start")


def stop(proc: subprocess.Popen) -> None:
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()


def run_attack(script: str, base: str, extra: list[str]) -> str:
    cmd = [PY, str(ROOT / "attacks" / script), "--server", base, *extra]
    res = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=120)
    return res.stdout + res.stderr


def seed_legit_bus(base: str, offset_from_stop: int = 3, back_m: float = 700.0) -> None:
    """Send one valid signed 307-A report so the dynamic speed check has a reference."""
    route = RouteModel.from_file()
    off = max(0.0, route.stops[offset_from_stop].offset_m - back_m)
    lat, lon = point_at_distance(route.polyline, off)
    body = json.dumps(
        {"bus_id": "307-A", "lat": round(lat, 6), "lon": round(lon, 6),
         "speed_kmh": 22.0, "status": "in_service", "timestamp": None}
    ).encode()
    h = signed_headers(SETTINGS.hmac_secret, SETTINGS.api_token, body)
    h["content-type"] = "application/json"
    httpx.post(f"{base}/update", content=body, headers=h, timeout=5.0)


# (script, extra args, needs a legit prior seeded first, expected blocking layer)
SCENARIOS = [
    ("spoof.py", ["--scenario", "both"], False, "API token (401)"),
    ("flood.py", ["--duration", "2", "--concurrency", "20"], False, "rate limit (429)"),
    ("replay_attack.py", ["--count", "5"], False, "anti-replay (401)"),
    ("stealth_drift.py", ["--steps", "15", "--step-m", "12", "--dt", "0.8"], False, "map-matching (422)"),
    ("eta_poison.py", ["--steps", "6", "--fake-speed", "2", "--dt", "1.0"], True, "speed cross-check (422)"),
]


def verdict(name: str, open_out: str, def_out: str) -> tuple[str, str]:
    """Derive a short open/defended outcome from captured attack output."""
    if name == "spoof.py":
        o = "accepted (200)" if "HTTP 200" in open_out else "?"
        d = "blocked (401)" if "HTTP 401" in def_out and "HTTP 200" not in def_out else "?"
    elif name == "flood.py":
        def grab(out, key):
            for line in out.splitlines():
                if key in line:
                    return line.split(":")[-1].strip()
            return "?"
        o = f"{grab(open_out,'accepted')} accepted, {grab(open_out,'throttled 429')} throttled"
        d = f"{grab(def_out,'accepted')} accepted, {grab(def_out,'throttled 429')} throttled"
    elif name == "replay_attack.py":
        o = f"{open_out.count('-> accepted')} / 5 accepted"
        acc = def_out.count("-> accepted")
        d = f"{acc} / 5 accepted, rest replay-blocked"
    elif name == "stealth_drift.py":
        o = "accepted to end" if "422" not in open_out else "?"
        d = "blocked once off-route (422)" if "422" in def_out else "not blocked!"
    elif name == "eta_poison.py":
        o = "ETA poisoned" if "poisoned" in open_out else "accepted"
        d = "all poison rejected (422)" if "accepted 0/" in def_out else "leaked!"
    else:
        o = d = "?"
    return o, d


def main() -> None:
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    log = ROOT / "security.log"
    if log.exists():
        log.unlink()

    rows = []
    print("=" * 72)
    print("CyberTransit verification: rerunning attacks on open vs defended server")
    print("=" * 72)

    for script, extra, needs_seed, layer in SCENARIOS:
        name = script.replace(".py", "")
        print(f"\n[{name}] ...", flush=True)

        # OPEN
        proc, base = start_server(defended=False)
        try:
            if needs_seed:
                # open server ignores signatures; a plain seed is fine
                httpx.post(
                    f"{base}/update",
                    json={"bus_id": "307-A", "lat": 25.037, "lon": 121.503,
                          "speed_kmh": 22.0, "status": "in_service", "timestamp": None},
                    timeout=5.0,
                )
            open_out = run_attack(script, base, extra)
        finally:
            stop(proc)
        (EVIDENCE / f"{name}-open.txt").write_text(open_out, encoding="utf-8")

        # DEFENDED (fresh)
        proc, base = start_server(defended=True)
        try:
            if needs_seed:
                seed_legit_bus(base)
                time.sleep(1.0)
            def_out = run_attack(script, base, extra)
        finally:
            stop(proc)
        (EVIDENCE / f"{name}-defended.txt").write_text(def_out, encoding="utf-8")

        o, d = verdict(script, open_out, def_out)
        rows.append((name, layer, o, d))
        print(f"    open:     {o}")
        print(f"    defended: {d}   <- {layer}")

    # results table
    print("\n" + "=" * 72)
    print(f"{'attack':<16}{'open server':<28}{'defended server':<28}")
    print("-" * 72)
    for name, layer, o, d in rows:
        print(f"{name:<16}{o:<28}{d:<28}")

    _write_results(rows, log)
    print(f"\nEvidence written to {EVIDENCE}")


def _write_results(rows, log: Path) -> None:
    lines = [
        "# Verification Results",
        "",
        "Generated by `python scripts/run_verification.py`. Each attack was rerun",
        "against a fresh open server and a fresh defended server.",
        "",
        "| Attack | Open server | Defended server | Blocking layer |",
        "| --- | --- | --- | --- |",
    ]
    for name, layer, o, d in rows:
        lines.append(f"| {name} | {o} | {d} | {layer} |")
    lines += ["", "Per-attack captured output is in this folder as "
              "`<attack>-open.txt` and `<attack>-defended.txt`.", ""]
    if log.exists():
        tail = log.read_text(encoding="utf-8").splitlines()[-12:]
        lines += ["## Sample `security.log` (defended rejections)", "", "```"]
        lines += tail
        lines += ["```", ""]
    (EVIDENCE / "verification-results.md").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
