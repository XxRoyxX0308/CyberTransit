"""Unified command-line entry point.

    python -m cybertransit.cli serve   [--defended] [--host H] [--port P]
    python -m cybertransit.cli replay  [--once] [--server URL]
    python -m cybertransit.cli board   [--server URL]
    python -m cybertransit.cli lab     [--pico [COM3|sim]] [--host H] [--port P]   (visual console)
    python -m cybertransit.cli pico    [--port COM3 | --sim]   (a Pico 2 W does the checking)
"""

from __future__ import annotations

import argparse
import os
import sys
import time

from .config import SETTINGS


def _cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    os.environ["CYBERTRANSIT_DEFENSE"] = "on" if args.defended else "off"
    mode = "DEFENDED" if args.defended else "OPEN (vulnerable baseline)"
    print(f"CyberTransit transport server [{mode}]  http://{args.host}:{args.port}")
    uvicorn.run(
        "cybertransit.server:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        log_level="warning",
    )
    return 0


def _cmd_lab(args: argparse.Namespace) -> int:
    import uvicorn

    from .lab import Lab
    from .lab.app import create_lab_app
    from .pico import OUTDATED, PicoError, connect_pico
    from .state import RouteModel

    route = RouteModel.from_file()
    pico = None
    if args.pico:
        sim = args.pico == "sim"
        try:
            pico = connect_pico(route, None if args.pico in ("auto", "sim") else args.pico, sim)
        except PicoError as exc:
            print(f"Pico: {exc}", file=sys.stderr)
            return 1
        if pico.build != pico.expected_build:
            print(OUTDATED)

    print(f"CyberTransit lab console  http://{args.host}:{args.port}/lab")
    print("  open lane     : defense OFF   (scripts: --server http://HOST:PORT/lanes/open)")
    print("  defended lane : defense ON    (scripts: --server http://HOST:PORT/lanes/defended)")
    if pico:
        print(f"  pico lane     : {pico.port_name}   (scripts: --server http://HOST:PORT/lanes/pico)")
    uvicorn.run(
        create_lab_app(Lab(route, pico)),
        host=args.host,
        port=args.port,
        log_level="warning",
    )
    return 0


def _cmd_pico(args: argparse.Namespace) -> int:
    import uvicorn

    from .pico import PicoError, create_pico_app

    try:
        app = create_pico_app(args.serial_port, args.sim)
    except PicoError as exc:
        print(f"Pico: {exc}", file=sys.stderr)
        return 1
    print(f"CyberTransit transport server [PICO]  http://{args.host}:{args.http_port}/board")
    uvicorn.run(app, host=args.host, port=args.http_port, log_level="warning")
    return 0


def _cmd_replay(args: argparse.Namespace) -> int:
    from .replayer import Replayer

    Replayer(server_url=args.server, loop=not args.once).run()
    return 0


def _cmd_board(args: argparse.Namespace) -> int:
    import httpx

    from .board import render_board_text
    from .models import BoardResponse

    url = (args.server or SETTINGS.base_url()).rstrip("/") + "/api/board"
    print(f"Polling {url}  (Ctrl+C to stop)\n")
    try:
        with httpx.Client(timeout=3.0) as client:
            while True:
                try:
                    data = client.get(url).json()
                    board = BoardResponse(**data)
                    sys.stdout.write("\x1b[2J\x1b[H")  # clear screen
                    print(render_board_text(board))
                except httpx.HTTPError:
                    print("waiting for server...", end="\r")
                time.sleep(1.0)
    except KeyboardInterrupt:
        print("\nstopped.")
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    import subprocess

    from .config import REPO_ROOT

    script = REPO_ROOT / "scripts" / "run_verification.py"
    return subprocess.call([sys.executable, str(script)], cwd=str(REPO_ROOT))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="cybertransit", description="CyberTransit lab CLI")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("serve", help="run the transport server")
    s.add_argument("--host", default=SETTINGS.host)
    s.add_argument("--port", type=int, default=SETTINGS.port)
    s.add_argument("--defended", action="store_true", help="enable the security pipeline")
    s.set_defaults(func=_cmd_serve)

    r = sub.add_parser("replay", help="replay the Route 307 snapshot to the server")
    r.add_argument("--server", default=None, help="server base URL")
    r.add_argument("--once", action="store_true", help="play a single pass, do not loop")
    r.set_defaults(func=_cmd_replay)

    b = sub.add_parser("board", help="terminal smart-stop board view")
    b.add_argument("--server", default=None, help="server base URL")
    b.set_defaults(func=_cmd_board)

    lab = sub.add_parser("lab", help="visual console: attacks vs open and defended lanes")
    lab.add_argument("--host", default=SETTINGS.host)
    lab.add_argument("--port", type=int, default=SETTINGS.port)
    lab.add_argument(
        "--pico", nargs="?", const="auto", default=None, metavar="PORT",
        help="add a lane judged by a Pico: --pico, --pico COM3, or --pico sim",
    )
    lab.set_defaults(func=_cmd_lab)

    pico = sub.add_parser("pico", help="transport server guarded by a Pico over USB")
    pico.add_argument("--port", dest="serial_port", default=None, help="serial port, e.g. COM3")
    pico.add_argument("--sim", action="store_true", help="simulate the Pico, no hardware")
    pico.add_argument("--host", default=SETTINGS.host)
    pico.add_argument("--http-port", type=int, default=SETTINGS.port)
    pico.set_defaults(func=_cmd_pico)

    v = sub.add_parser("verify", help="rerun all attacks on open vs defended servers")
    v.set_defaults(func=_cmd_verify)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
