#!/usr/bin/env python3
"""Install the gateway firmware on a Pico that already runs MicroPython.

    python scripts/pico_deploy.py [--port COM3]

Copies ``firmware/pico/*.py`` plus a generated ``device_config.py``: the route, the
defense limits, and the token and HMAC secret from ``.env``. That file exists only on
the board, never in the repository.
Anyone holding the board can read it back, so use lab secrets only.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cybertransit.pico import FIRMWARE_DIR, PicoError, device_config, find_port  # noqa: E402
from cybertransit.state import RouteModel  # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser(description="install the Pico gateway firmware")
    p.add_argument("--port", default=None, help="serial port (default: find the Pico)")
    args = p.parse_args()
    try:
        port = args.port or find_port()
    except PicoError as exc:
        print(exc, file=sys.stderr)
        return 1

    with tempfile.TemporaryDirectory() as tmp:
        config = Path(tmp) / "device_config.py"
        config.write_text(
            "".join(f"{k} = {v!r}\n" for k, v in device_config(RouteModel.from_file()).items()),
            encoding="utf-8",
        )
        # main.py goes last: an interrupted copy then leaves no half-working program.
        sources = sorted(FIRMWARE_DIR.glob("ct_*.py")) + [config, FIRMWARE_DIR / "main.py"]
        code = subprocess.call(
            [sys.executable, "-m", "mpremote", "connect", port,
             "fs", "cp", *map(str, sources), ":", "+", "reset"],
            timeout=60,
        )
    print("installed; the board is restarting" if code == 0 else "install failed")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
