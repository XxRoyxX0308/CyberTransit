"""PC side of the Pico gateway.

The transport server hands every packet to the Pico over USB and obeys its verdict,
so the existing replayer, board and attack scripts work against the board unchanged:

    python -m cybertransit.cli pico            # real board
    python -m cybertransit.cli pico --sim      # same firmware code, no hardware

The Pico is not told where a packet came from. If it does not answer, the packet is
refused (503): losing the guard must not open the door.
"""

from __future__ import annotations

import base64
import hashlib
import json
import queue
import sys
import threading
import time
from typing import Callable

from .config import REPO_ROOT, SETTINGS, Settings
from .security import Decision, RequestInfo
from .security.kalman import KalmanBank
from .signing import NONCE_HEADER, SIGNATURE_HEADER, TIMESTAMP_HEADER, TOKEN_HEADER
from .state import RouteModel

FIRMWARE_DIR = REPO_ROOT / "firmware" / "pico"
USB_VENDOR_RASPBERRY_PI = 0x2E8A
SIGNED_HEADERS = (TOKEN_HEADER, TIMESTAMP_HEADER, NONCE_HEADER, SIGNATURE_HEADER)


class PicoError(RuntimeError):
    """The Pico is missing or did not answer."""


def device_config(route: RouteModel, settings: Settings = SETTINGS) -> dict:
    """What the firmware needs to know, taken from the same settings as the PC defense."""
    fence = settings.geofence
    kalman = KalmanBank(route.polyline[0])  # for its noise defaults
    limits = {
        "max_age_ms": int(settings.signature_max_age_s * 1000),
        "max_nonces": 512,
        "rate_window_ms": int(settings.rate_limit_window_s * 1000),
        "rate_unproven": settings.rate_limit_max_requests,
        "rate_per_bus": settings.rate_limit_per_bus,
        "rate_per_gateway": settings.rate_limit_per_gateway,
        "max_speed_kmh": settings.max_speed_kmh,
        "geofence": (fence.lat_min, fence.lat_max, fence.lon_min, fence.lon_max),
        "allowed_status": tuple(settings.allowed_status),
        "max_offroute_m": settings.max_offroute_m,
        "gate_sigma": settings.kalman_gate_sigma,
        "kalman_r_std": kalman.r_std,
        "kalman_q_accel": kalman.q_accel,
        "direct_check_s": settings.direct_speed_check_s,
        "lie_limit": settings.speed_lie_limit,
        "nominal_interval_ms": int(settings.replay_interval_s * 1000),
        "max_silence_ms": int(settings.max_silence_s * 1000),
        "max_buses": 64,
        "bus_timeout_ms": int(settings.bus_timeout_s * 1000),
    }
    points = [(round(lat, 6), round(lon, 6)) for lat, lon in route.polyline]
    # Identifies code + route + limits (no secrets), so the PC can tell when the board
    # still runs an older install.
    digest = hashlib.sha256(repr((points, limits)).encode())
    for source in sorted(FIRMWARE_DIR.glob("*.py")):
        digest.update(source.read_text(encoding="utf-8").encode())
    return {
        "TOKEN": settings.api_token,
        "HMAC_SECRET": settings.hmac_secret,
        "ROUTE": points,
        "LIMITS": limits,
        "BUILD": digest.hexdigest()[:12],
    }


def find_port() -> str:
    from serial.tools import list_ports

    ports = [p.device for p in list_ports.comports() if p.vid == USB_VENDOR_RASPBERRY_PI]
    if not ports:
        raise PicoError("no Pico found: check the USB cable, or use --sim")
    if len(ports) > 1:
        raise PicoError(f"several Picos found ({', '.join(ports)}): choose one with --port")
    return ports[0]


class SerialLink:
    """Lines to and from the board. A thread reads, because button events arrive unasked."""

    def __init__(self, port: str | None = None):
        import serial

        self.name = port or find_port()
        try:
            self._serial = serial.Serial(self.name, 115200, timeout=0.2, write_timeout=2)
        except serial.SerialException as exc:
            raise PicoError(f"cannot open {self.name}: {exc}") from exc
        self._closed = False

    def start(self, on_line: Callable[[bytes], None]) -> None:
        threading.Thread(target=self._read, args=(on_line,), daemon=True).start()

    def _read(self, on_line: Callable[[bytes], None]) -> None:
        buffer = b""
        while not self._closed:
            try:
                buffer += self._serial.read(self._serial.in_waiting or 1)
            except Exception:  # unplugged; pyserial raises several types here
                self._closed = True
                return
            *lines, buffer = buffer.split(b"\n")
            for line in lines:
                on_line(line)

    def write(self, line: bytes) -> None:
        if self._closed:
            raise PicoError("the Pico was disconnected")
        try:
            self._serial.write(line)
        except Exception as exc:
            self.close()
            raise PicoError(f"cannot write to the Pico: {exc}") from exc

    @property
    def closed(self) -> bool:
        return self._closed

    def close(self) -> None:
        self._closed = True
        self._serial.close()


class SimLink:
    """The firmware's own modules, run in this process."""

    name = "simulator"
    closed = False

    def __init__(self, route: RouteModel | None = None) -> None:
        if str(FIRMWARE_DIR) not in sys.path:
            sys.path.append(str(FIRMWARE_DIR))
        from ct_device import Device

        cfg = device_config(route or RouteModel.from_file())
        self.device = Device(
            cfg["TOKEN"], cfg["HMAC_SECRET"], cfg["ROUTE"], cfg["LIMITS"], cfg["BUILD"]
        )
        self._start = time.monotonic()
        self._on_line: Callable[[bytes], None] = lambda line: None

    def uptime_ms(self) -> int:
        return int((time.monotonic() - self._start) * 1000)

    def start(self, on_line: Callable[[bytes], None]) -> None:
        self._on_line = on_line

    def write(self, line: bytes) -> None:
        self.emit(self.device.handle_line(line, self.uptime_ms()))

    def emit(self, message: dict | None) -> None:
        if message is not None:
            self._on_line(json.dumps(message).encode())

    def close(self) -> None:
        pass


class PicoPipeline:
    """Stands in for ``SecurityPipeline``: same ``evaluate``, decided by the Pico."""

    def __init__(
        self,
        connect: Callable[[], SerialLink | SimLink],
        on_event: Callable[[dict], None] = lambda event: None,
        on_verdict: Callable[[RequestInfo, Decision], None] = lambda req, decision: None,
        timeout_s: float = 2.0,
    ):
        self._connect = connect
        self.on_event = on_event
        self.on_verdict = on_verdict
        self.timeout_s = timeout_s
        self.defended: bool | None = None
        self.build: str | None = None
        self.expected_build: str | None = None  # what an up-to-date board reports
        self.port_name: str | None = None
        self._new_session = True
        self.link: SerialLink | SimLink | None = None
        self._lock = threading.Lock()
        self._replies: queue.Queue[dict] = queue.Queue()
        self._next_id = 0

    def connect(self) -> None:
        with self._lock:
            self._ensure_link()

    def close(self) -> None:
        with self._lock:
            self._drop_link()

    @property
    def connected(self) -> bool:
        link = self.link
        return link is not None and not link.closed

    def new_session(self) -> None:
        """Make the Pico forget the buses it tracks. If it is away, on its return."""
        with self._lock:
            self._new_session = True
            try:
                if self.connected:
                    self._hello()
                else:
                    self._ensure_link()
            except PicoError:
                pass

    def evaluate(self, req: RequestInfo) -> Decision:
        message = {
            "op": "packet",
            "h": [req.headers.get(h) or "" for h in SIGNED_HEADERS],
            "body": base64.b64encode(req.raw_body).decode(),
        }
        try:
            with self._lock:
                self._ensure_link()
                reply = self._request(message)
            status = int(reply["status"])
            decision = Decision(status < 400, status, str(reply["reason"]))
        except (PicoError, KeyError, ValueError) as exc:
            decision = Decision(False, 503, f"pico_unavailable({exc})")
        self.on_verdict(req, decision)
        return decision

    # -- link, called with the lock held ------------------------------------------

    def _ensure_link(self) -> None:
        if self.link is not None and not self.link.closed:
            return
        self._drop_link()
        self.link = self._connect()
        self.port_name = self.link.name
        self.link.start(self._on_line)
        self._hello()

    def _hello(self) -> None:
        # A reconnect is not a new session: the tracked buses are kept.
        hello = self._request(
            {"op": "hello", "epoch_ms": time.time_ns() // 1_000_000, "new": self._new_session}
        )
        self._new_session = False
        self.build = hello.get("build")
        self.defended = bool(hello.get("defended"))

    def _drop_link(self) -> None:
        if self.link is not None:
            self.link.close()
            self.link = None

    def _request(self, message: dict) -> dict:
        self._next_id += 1
        self.link.write(json.dumps({**message, "id": self._next_id}).encode() + b"\n")
        deadline = time.monotonic() + self.timeout_s
        while True:
            try:
                reply = self._replies.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                self._drop_link()  # reconnect and set the clock again next time
                raise PicoError("the Pico did not answer") from None
            if reply.get("id") == self._next_id:
                return reply

    def _on_line(self, line: bytes) -> None:
        try:
            message = json.loads(line)
        except ValueError:
            return  # boot banner or a traceback
        if not isinstance(message, dict):
            return
        if "ev" not in message:
            self._replies.put(message)
            return
        if message["ev"] == "mode":
            self.defended = bool(message.get("defended"))
        self.on_event(message)


def connect_pico(
    route: RouteModel, port: str | None = None, sim: bool = False
) -> PicoPipeline:
    """A connected gateway; raises ``PicoError`` if there is none."""
    pipeline = PicoPipeline((lambda: SimLink(route)) if sim else (lambda: SerialLink(port)))
    pipeline.expected_build = device_config(route)["BUILD"]
    pipeline.connect()
    return pipeline


OUTDATED = "注意：板子上的程式、路線或設定和電腦不同，請重跑 python scripts/pico_deploy.py"


def create_pico_app(port: str | None = None, sim: bool = False):
    """The transport server with the Pico as its defense, printing what happens."""
    from datetime import datetime

    from .lab.lanes import explain
    from .server import create_app

    def say(text: str) -> None:
        print(f"{datetime.now():%H:%M:%S}  {text}", flush=True)

    def on_event(event: dict) -> None:
        if event["ev"] == "mode":
            say("按鈕：防禦" + ("開啟" if event.get("defended") else "關閉，所有封包都會放行"))
        elif event["ev"] == "reset":
            app.state.store.reset()
            say("按鈕：已重置警報和車輛紀錄")

    def on_verdict(req: RequestInfo, decision: Decision) -> None:
        if not decision.ok:
            say(f"擋下 {decision.status}  {req.payload['bus_id']}  {explain(decision.reason)}")

    route = RouteModel.from_file()
    pipeline = connect_pico(route, port, sim)
    app = create_app(route, pipeline=pipeline)
    pipeline.on_event, pipeline.on_verdict = on_event, on_verdict
    say(f"Pico 已連線 ({pipeline.link.name})，防禦{'開啟' if pipeline.defended else '關閉'}")
    if pipeline.build != pipeline.expected_build:
        say(OUTDATED)
    return app
