"""Attacks the lab console can launch.

Each attack mirrors a script in ``attacks/`` (same payloads, same pacing), but
sends in process to the chosen lanes at once, so every lane sees byte-for-byte the
same traffic. A lane may answer later (the Pico does); ``settle`` waits for that. Every attack records, per lane, what was sent,
what got through, and which layer stopped the rest.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import random
import time
from collections import Counter
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Awaitable, Callable

from ..config import SETTINGS
from ..eta import compute_etas
from ..geo import (
    bearing_deg,
    destination_point,
    distance_to_polyline_m,
    haversine_m,
    point_at_distance,
)
from ..ingest import IngestResult
from ..signing import signed_headers
from .lanes import Lane, layer_of, reason_key

if TYPE_CHECKING:
    from .core import Lab

OUTSIDER_IP = "203.0.113.66"     # someone on the internet with no credentials
SNIFFER_IP = "10.30.7.200"       # a machine on the operator LAN capturing traffic
COMPROMISED_IP = "10.30.7.66"    # a bus telemetry unit the attacker took over

KAOHSIUNG = (22.6273, 120.3014)  # ~300 km south of Taipei

CATALOG: list[dict] = [
    {
        "kind": "teleport",
        "name": "GPS 瞬移偽造",
        "en": "GPS teleport spoof",
        "tier": "基本",
        "actor": "外部攻擊者 (無憑證)",
        "what": "冒充一台真實公車，回報它在 300 km 外的高雄、時速 850 km/h；每 2 秒送一次，持續 20 秒。",
        "open_effect": "公車從路線上消失，站牌 ETA 錯亂。",
        "defense": "身分驗證 (401)：沒有 API Token。",
    },
    {
        "kind": "status",
        "name": "假停駛狀態",
        "en": "Fake status spoof",
        "tier": "基本",
        "actor": "外部攻擊者 (無憑證)",
        "what": "冒充一台真實公車，回報 service_suspended (停駛)；每 2 秒送一次，持續 20 秒。",
        "open_effect": "它負責的站牌全部顯示「停駛」，乘客以為沒車。",
        "defense": "身分驗證 (401)：沒有 API Token。",
    },
    {
        "kind": "flood",
        "name": "遙測洪水",
        "en": "Telemetry flood",
        "tier": "基本",
        "actor": "外部攻擊者 (無憑證)",
        "what": "5 秒內灌入約 800 筆假回報，產生 300 台幽靈公車。",
        "open_effect": "地圖被幽靈公車淹沒，站牌 ETA 被假車接管。",
        "defense": "速率限制 (429)：同一 IP 未驗證請求超量後直接丟棄。",
    },
    {
        "kind": "replay",
        "name": "封包重放",
        "en": "Captured-packet replay",
        "tier": "進階",
        "actor": "LAN 竊聽者 (有封包、沒金鑰)",
        "what": "從網路上擷取一台真實公車合法、已簽章的封包，原封不動重送 8 次。",
        "open_effect": "公車被拉回舊位置 (時光倒流)。",
        "defense": "簽章 / 防重放 (401)：nonce 已用過、或簽章過期。",
    },
    {
        "kind": "drift",
        "name": "隱匿軌跡漂移",
        "en": "Stealth trajectory drift",
        "tier": "進階",
        "actor": "被入侵的車機 (有合法金鑰)",
        "what": "每秒把公車往路線側邊推 12 m，速度、圍籬、簽章全都合法，共 25 步。",
        "open_effect": "公車慢慢開離道路 300 m，系統毫無察覺。",
        "defense": f"路線比對 (422)：偏離超過 {SETTINGS.max_offroute_m:.0f} m 才擋；之前的步數無法分辨。",
    },
    {
        "kind": "poison",
        "name": "ETA 平均值下毒",
        "en": "ETA-average poisoning",
        "tier": "進階",
        "actor": "被入侵的車機 (有合法金鑰)",
        "what": "公車實際以 22 km/h 行駛，卻一直回報 2 km/h，把 ETA 的平均速度拉低。",
        "open_effect": "站牌 ETA 暴增，顯示公車「快要永遠到不了」。",
        "defense": "速度交叉比對 (422)：回報速度與位移推算的速度不符。",
    },
]
KINDS = {a["kind"]: a for a in CATALOG}

_run_ids = itertools.count(1)


@dataclass
class LaneStats:
    sent: int = 0
    accepted: int = 0
    blocked: int = 0
    reasons: Counter = field(default_factory=Counter)
    layers: Counter = field(default_factory=Counter)
    trail: list = field(default_factory=list)  # [lat, lon, accepted, step]

    def to_dict(self) -> dict:
        return {
            "sent": self.sent,
            "accepted": self.accepted,
            "blocked": self.blocked,
            "reasons": dict(self.reasons.most_common()),
            "layers": dict(self.layers.most_common()),
            "trail": self.trail[-80:],
        }


@dataclass
class AttackRun:
    kind: str
    lanes: list[Lane]
    id: int = field(default_factory=lambda: next(_run_ids))
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    step: int = 0
    steps: int = 1
    target: str | None = None
    state: str = "running"        # running | done | failed | cancelled
    notes: list[str] = field(default_factory=list)
    result: dict = field(default_factory=dict)
    stats: dict[str, LaneStats] = field(default_factory=dict)
    keep_trail: bool = True
    _pending: int = 0
    _settled: asyncio.Event = field(default_factory=asyncio.Event)

    def __post_init__(self) -> None:
        self.stats = {lane.name: LaneStats() for lane in self.lanes}

    def deliver(
        self,
        body: bytes,
        headers: dict[str, str],
        ip: str,
        on_result: Callable[[str, bool], None] | None = None,
    ) -> None:
        """Send one request to every target lane. ``on_result(lane, accepted)``."""
        step, now = self.step, time.time()

        def finish(name: str, res: IngestResult) -> None:
            self._pending -= 1
            if not self._pending:
                self._settled.set()
            st = self.stats[name]
            if res.accepted:
                st.accepted += 1
            else:
                st.blocked += 1
                st.reasons[reason_key(res.reason)] += 1
                st.layers[layer_of(res.reason)] += 1
            if self.keep_trail and res.payload and "lat" in res.payload:
                st.trail.append(
                    [res.payload["lat"], res.payload["lon"], res.accepted, step]
                )
            if on_result:
                on_result(name, res.accepted)

        for lane in self.lanes:
            self.stats[lane.name].sent += 1
            self._pending += 1
            lane.submit(body, headers, ip, self.kind, self.id, now, partial(finish, lane.name))

    async def settle(self) -> None:
        """Wait until every lane has answered every request."""
        while self._pending:
            self._settled.clear()
            await self._settled.wait()

    def note(self, text: str) -> None:
        self.notes.append(text)

    def to_dict(self) -> dict:
        meta = KINDS[self.kind]
        return {
            "id": self.id,
            "kind": self.kind,
            "name": meta["name"],
            "tier": meta["tier"],
            "lanes": [lane.name for lane in self.lanes],
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "step": self.step,
            "steps": self.steps,
            "target": self.target,
            "state": self.state,
            "notes": self.notes[-8:],
            "result": self.result,
            "stats": {k: v.to_dict() for k, v in self.stats.items()},
        }


def _body(payload: dict) -> bytes:
    return json.dumps(payload).encode()


def _plain() -> dict[str, str]:
    return {"content-type": "application/json"}


def _signed(body: bytes) -> dict[str, str]:
    h = signed_headers(SETTINGS.hmac_secret, SETTINGS.api_token, body)
    h["content-type"] = "application/json"
    return h


# --------------------------------------------------------------------------- basic


async def teleport(lab: "Lab", run: AttackRun) -> None:
    bus = lab.busiest_truth_bus()
    if bus is None:
        raise AttackError("目前沒有真實公車可冒充，請等回放送出第一個畫面")
    run.target = bus
    run.steps = 10
    run.note(f"冒充真實公車 {bus}，回報位置：高雄 (約 300 km 外)，850 km/h")
    for i in range(1, run.steps + 1):
        run.step = i
        body = _body({
            "bus_id": bus, "lat": KAOHSIUNG[0], "lon": KAOHSIUNG[1],
            "speed_kmh": 850.0, "status": "in_service", "timestamp": None,
        })
        run.deliver(body, _plain(), OUTSIDER_IP)
        await asyncio.sleep(2.0)


async def status(lab: "Lab", run: AttackRun) -> None:
    bus = lab.busiest_truth_bus()
    if bus is None:
        raise AttackError("目前沒有真實公車可冒充，請等回放送出第一個畫面")
    run.target = bus
    run.steps = 10
    run.note(f"冒充真實公車 {bus}，在它的真實位置回報「停駛」")
    for i in range(1, run.steps + 1):
        run.step = i
        real = lab.truth.get(bus)
        lat, lon = (real.lat, real.lon) if real else (25.0417, 121.5436)
        body = _body({
            "bus_id": bus, "lat": lat, "lon": lon,
            "speed_kmh": 0.0, "status": "service_suspended", "timestamp": None,
        })
        run.deliver(body, _plain(), OUTSIDER_IP)
        await asyncio.sleep(2.0)


async def flood(lab: "Lab", run: AttackRun, duration: float = 5.0, per_tick: int = 8) -> None:
    run.keep_trail = False
    tick = 0.05
    run.steps = int(duration / tick)
    run.target = "flood-0 … flood-299"
    run.note(f"{duration:.0f} 秒內以約 {per_tick / tick:.0f} req/s 灌入假回報")
    for i in range(1, run.steps + 1):
        run.step = i
        for _ in range(per_tick):
            n = random.randint(0, 10_000)
            body = _body({
                "bus_id": f"flood-{n % 300}",
                "lat": round(random.uniform(24.99, 25.07), 6),
                "lon": round(random.uniform(121.45, 121.58), 6),
                "speed_kmh": round(random.uniform(0, 90), 1),
                "status": "in_service", "timestamp": None,
            })
            run.deliver(body, _plain(), OUTSIDER_IP)
        await asyncio.sleep(tick)


# ------------------------------------------------------------------------ advanced


async def replay(lab: "Lab", run: AttackRun, count: int = 8) -> None:
    pick = lab.replay_capture()
    if pick is None:
        raise AttackError("還沒有擷取到合法封包，請等回放送出幾個畫面")
    bus, old, fresh = pick
    run.target = bus
    run.steps = count
    age = time.time() - old.sent_at
    run.note(
        f"擷取到 {bus} 的合法簽章封包 (nonce {old.headers['x-nonce'][:8]}…，{age:.0f} 秒前)"
    )
    real = lab.truth.get(bus)
    if real:
        moved = haversine_m((real.lat, real.lon), (old.payload["lat"], old.payload["lon"]))
        run.note(f"該封包的位置距離公車現在的真實位置 {moved:.0f} m")
    for i in range(1, count + 1):
        run.step = i
        # first resend the newest packet (fresh: only its used nonce gives it away),
        # then keep resending the old one to drag the bus back in time
        pkt = fresh if (i == 1 and fresh is not None) else old
        run.deliver(pkt.body, dict(pkt.headers), SNIFFER_IP)
        await asyncio.sleep(1.5)


async def drift(
    lab: "Lab", run: AttackRun, steps: int = 25, step_m: float = 12.0,
    along_m: float = 10.0, dt: float = 1.0,
) -> None:
    poly = lab.route.polyline
    bus = "307-A"
    run.target = bus
    run.steps = steps
    # Start on a straight stretch, and push sideways in one fixed direction: on the
    # coarse stop-to-stop polyline a per-step perpendicular swings at every corner
    # and the jump would give the attack away by its speed alone.
    offset = lab.route.stops[min(5, len(lab.route.stops) - 1)].offset_m
    prev = point_at_distance(poly, offset)
    side = (bearing_deg(prev, point_at_distance(poly, offset + 30.0)) + 90) % 360
    run.note(f"被入侵的車機 {bus}：每步側移 {step_m:.0f} m、前進 {along_m:.0f} m，全部合法簽章")
    max_ok: dict[str, float] = {lane.name: 0.0 for lane in run.lanes}
    first_block: dict[str, int] = {}
    for i in range(1, steps + 1):
        run.step = i
        offset += along_m
        on_route = point_at_distance(poly, offset)
        pos = destination_point(on_route, side, step_m * i)
        speed = round(haversine_m(prev, pos) / dt * 3.6, 1)
        off = distance_to_polyline_m(pos, poly)
        body = _body({
            "bus_id": bus, "lat": round(pos[0], 6), "lon": round(pos[1], 6),
            "speed_kmh": speed, "status": "in_service", "timestamp": None,
        })

        def judged(name: str, accepted: bool, i: int = i, off: float = off) -> None:
            if accepted:
                max_ok[name] = max(max_ok[name], off)
            elif name not in first_block:
                first_block[name] = i
                run.note(f"[{name}] 第 {i} 步 (偏離 {off:.0f} m) 開始被擋")

        run.deliver(body, _signed(body), COMPROMISED_IP, judged)
        prev = pos
        await asyncio.sleep(dt)
    await run.settle()
    run.result = {
        "max_accepted_offroute_m": {k: round(v) for k, v in max_ok.items()},
        "first_blocked_step": first_block,
    }
    for name, m in max_ok.items():
        run.note(f"[{name}] 被接受的最遠偏離：{m:.0f} m")


async def poison(
    lab: "Lab", run: AttackRun, steps: int = 12, fake_speed: float = 2.0,
    real_speed: float = 22.0, dt: float = 1.0,
) -> None:
    poly = lab.route.polyline
    bus = "307-B"
    run.target = bus
    run.steps = steps
    stop, offset = lab.poison_placement()
    step_m = real_speed / 3.6 * dt
    run.note(
        f"被入侵的車機 {bus} 停在「{stop.name_zh}」前 {stop.offset_m - offset:.0f} m，"
        f"實際 {real_speed:.0f} km/h，卻回報 {fake_speed:.0f} km/h"
    )
    # one honest report first: the defense has nothing to compare it with yet
    lat, lon = point_at_distance(poly, offset)
    body = _body({"bus_id": bus, "lat": round(lat, 6), "lon": round(lon, 6),
                  "speed_kmh": real_speed, "status": "in_service", "timestamp": None})
    run.deliver(body, _signed(body), COMPROMISED_IP)
    await asyncio.sleep(dt)
    for i in range(1, steps + 1):
        run.step = i
        offset += step_m
        lat, lon = point_at_distance(poly, offset)
        body = _body({"bus_id": bus, "lat": round(lat, 6), "lon": round(lon, 6),
                      "speed_kmh": fake_speed, "status": "in_service", "timestamp": None})
        run.deliver(body, _signed(body), COMPROMISED_IP)
        await asyncio.sleep(dt)

    await run.settle()
    remaining = max(0.0, stop.offset_m - offset)
    honest = round(remaining / 1000.0 / real_speed * 60.0, 1)
    shown = {}
    for lane in run.lanes:
        etas = compute_etas(lab.route, lane.store.buses())
        row = next(e for e in etas if e.sequence == stop.sequence)
        shown[lane.name] = {"eta": row.eta_minutes, "serving": row.serving_bus}
        run.note(f"[{lane.name}] 「{stop.name_zh}」顯示 ETA {row.eta_minutes} 分 (誠實值約 {honest} 分)")
    run.result = {"stop": stop.name_zh, "honest_eta": honest, "shown": shown}


class AttackError(Exception):
    """An attack could not start (e.g. nothing to target yet)."""


RUNNERS: dict[str, Callable[["Lab", AttackRun], Awaitable[None]]] = {
    "teleport": teleport,
    "status": status,
    "flood": flood,
    "replay": replay,
    "drift": drift,
    "poison": poison,
}
