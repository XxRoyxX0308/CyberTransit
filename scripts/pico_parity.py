#!/usr/bin/env python3
"""Run the comparison scenario on the real Pico and check every verdict.

    python scripts/pico_parity.py [--port COM3]

Uses the firmware installed on the board, with simulated time. The packets are read
from this PC, so nothing is written to the board. It stops the gateway program while it
runs and restarts the board afterwards.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cybertransit.pico import PicoError, find_port  # noqa: E402
from cybertransit.pico_vectors import build_vectors  # noqa: E402
from cybertransit.state import RouteModel  # noqa: E402

ON_DEVICE = """
import gc, json, sys, time
sys.path.append("/")
from ct_gateway import Gateway
from device_config import HMAC_SECRET, LIMITS, ROUTE, TOKEN
g = Gateway(TOKEN, HMAC_SECRET, ROUTE, LIMITS)
start = None
n = bad = busy = worst = 0
with open("/remote/vectors.jsonl") as f:
    for line in f:
        v = json.loads(line)
        if start is None:
            start = v["t"]
            g.set_clock(start, 0)
        body = v["body"].encode()
        t0 = time.ticks_us()
        status, reason = g.check(body, v["h"], v["t"] - start)
        took = time.ticks_diff(time.ticks_us(), t0)
        busy += took
        worst = max(worst, took)
        n += 1
        if [status, reason.split("(")[0]] != v["expect"]:
            bad += 1
            print("DIFFERENT", v["name"], v["expect"], status, reason)
gc.collect()
print("checked", n, "different", bad)
print("check time: mean %.1f ms, worst %.1f ms; free memory %d KB"
      % (busy / n / 1000, worst / 1000, gc.mem_free() // 1024))
"""


def main() -> int:
    p = argparse.ArgumentParser(description="compare the Pico with the Python defense")
    p.add_argument("--port", default=None)
    args = p.parse_args()
    try:
        port = args.port or find_port()
    except PicoError as exc:
        print(exc, file=sys.stderr)
        return 1
    vectors = build_vectors(RouteModel.from_file())
    with tempfile.TemporaryDirectory() as tmp:
        shared = Path(tmp) / "shared"
        shared.mkdir()
        with open(shared / "vectors.jsonl", "w", encoding="utf-8", newline="\n") as f:
            f.writelines(json.dumps(v) + "\n" for v in vectors)
        script = Path(tmp) / "on_device.py"
        script.write_text(ON_DEVICE, encoding="utf-8")
        mpremote = [sys.executable, "-m", "mpremote", "connect", port]
        try:
            run = subprocess.run([*mpremote, "mount", str(shared), "run", str(script)],
                                 capture_output=True, text=True, timeout=180)
        finally:
            subprocess.run([*mpremote, "reset"], capture_output=True, timeout=20)
    print(run.stdout.strip())
    if run.returncode:
        print(run.stderr.strip(), file=sys.stderr)
    return 0 if f"checked {len(vectors)} different 0" in run.stdout else 1


if __name__ == "__main__":
    raise SystemExit(main())
