"""Lab lanes: the same telemetry, judged with and without the defense.

A *lane* is one transport server held in memory: a :class:`StateStore`, an
optional :class:`SecurityPipeline`, and a log of every request it judged. The lab
console runs two lanes side by side (open and defended) plus a *ground truth*
store that only ever sees the legitimate feed, so any difference between a lane
and the truth is damage done by an attack.
"""

from __future__ import annotations

import itertools
import time
from collections import Counter, deque
from dataclasses import dataclass, field
from typing import Callable, Mapping

from ..config import SETTINGS, Settings
from ..ingest import IngestResult, ingest
from ..security import SecurityPipeline
from ..state import RouteModel, StateStore

# The defense layers, in the order the pipeline evaluates them.
LAYERS: list[dict] = [
    {"id": "auth", "name": "身分驗證", "en": "API token", "detail": "請求必須帶有效的 X-API-Token"},
    {"id": "sig", "name": "簽章 / 防重放", "en": "HMAC + nonce", "detail": "HMAC 簽章、15 秒時效、nonce 只能用一次"},
    {"id": "rate", "name": "速率限制", "en": "Rate limit", "detail": "依來源 IP、車輛、閘道分別限流"},
    {"id": "static", "name": "靜態合理性", "en": "Plausibility", "detail": "狀態白名單、90 km/h 速限、台北地理圍籬"},
    {"id": "dynamic", "name": "速度交叉比對", "en": "Speed cross-check", "detail": "回報速度 vs 由位移推算的速度"},
    {"id": "route", "name": "路線比對", "en": "Map-matching", "detail": f"偏離 307 路線超過 {SETTINGS.max_offroute_m:.0f} m"},
    {"id": "physics", "name": "物理模型", "en": "Kalman filter", "detail": "Kalman 預測位置的 NIS 門檻"},
]

_REASON_LAYER = {
    "missing_or_invalid_token": "auth",
    "missing_signature": "sig",
    "bad_timestamp": "sig",
    "stale_signature": "sig",
    "bad_signature": "sig",
    "replayed_nonce": "sig",
    "rate_limited": "rate",
    "bus_rate_limited": "rate",
    "gateway_rate_limited": "rate",
    "status_not_allowed": "static",
    "reported_speed_over_limit": "static",
    "outside_geofence": "static",
    "implied_speed_over_limit": "dynamic",
    "speed_mismatch": "dynamic",
    "speed_lie_trend": "dynamic",
    "off_route": "route",
    "physics_anomaly": "physics",
    "pico_unavailable": "link",
    "pico_busy": "link",
    "clock_not_set": "link",
    "nonce_cache_full": "rate",
    "bus_table_full": "rate",
    "invalid_json": "schema",
    "schema_invalid": "schema",
}

_EXPLAIN = {
    "missing_or_invalid_token": "沒有合法 API Token：外部人士無法冒充車機",
    "missing_signature": "缺少 HMAC 簽章標頭",
    "bad_timestamp": "簽章時間戳格式錯誤",
    "stale_signature": "簽章已超過 15 秒時效：這是舊封包被重放",
    "bad_signature": "HMAC 簽章不符：內容被竄改或偽造",
    "replayed_nonce": "nonce 已用過：同一個封包被送第二次",
    "rate_limited": "同一來源 IP 未通過驗證的請求太多，直接限流 (429)",
    "bus_rate_limited": "同一台車回報過於頻繁",
    "gateway_rate_limited": "同一閘道的回報總量過多",
    "status_not_allowed": "狀態值不在允許清單內",
    "reported_speed_over_limit": "回報速度超過市區 90 km/h 上限",
    "outside_geofence": "座標在台北服務範圍外",
    "implied_speed_over_limit": "兩次位置之間的移動速度不可能達成",
    "speed_mismatch": "回報速度與實際位移速度嚴重不符 (假裝慢行)",
    "speed_lie_trend": "長期回報速度與位移不符",
    "off_route": f"位置偏離 307 路線超過 {SETTINGS.max_offroute_m:.0f} m",
    "physics_anomaly": "位置不符合車輛運動模型 (Kalman 異常)",
    "nonce_cache_full": "短時間內簽章封包太多，Pico 的 nonce 紀錄已滿",
    "bus_table_full": "追蹤中的車輛已達 Pico 上限，拒絕新的車號",
    "clock_not_set": "Pico 還沒對時，無法判斷簽章是否過期",
    "pico_busy": "等待 Pico 檢查的封包太多，先拒絕",
    "pico_unavailable": "Pico 沒有回應，為了安全先拒絕",
    "invalid_json": "封包不是合法 JSON",
    "schema_invalid": "欄位格式不正確",
}


def reason_key(reason: str) -> str:
    """``off_route(130m)`` -> ``off_route``."""
    return reason.split("(", 1)[0]


def layer_of(reason: str) -> str:
    return _REASON_LAYER.get(reason_key(reason), "other")


def explain(reason: str) -> str:
    return _EXPLAIN.get(reason_key(reason), reason)


@dataclass
class Event:
    id: int
    t: float
    lane: str
    source: str        # "legit", "external", or an attack kind
    run_id: int | None
    ip: str
    bus_id: str | None
    lat: float | None
    lon: float | None
    speed_kmh: float | None
    status_field: str | None
    http: int
    reason: str
    layer: str | None  # None when accepted
    layers_on: int     # defense layers active when it was judged

    @property
    def accepted(self) -> bool:
        return self.http < 400

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "t": self.t,
            "lane": self.lane,
            "source": self.source,
            "run_id": self.run_id,
            "ip": self.ip,
            "bus_id": self.bus_id,
            "lat": self.lat,
            "lon": self.lon,
            "speed_kmh": self.speed_kmh,
            "status": self.status_field,
            "http": self.http,
            "accepted": self.accepted,
            "reason": self.reason,
            "layer": self.layer,
            "layers_on": self.layers_on,
            "explain": None if self.accepted else explain(self.reason),
        }


_event_ids = itertools.count(1)


@dataclass
class Lane:
    """One in-memory transport server."""

    name: str
    defended: bool
    route: RouteModel
    settings: Settings = SETTINGS
    store: StateStore = field(init=False)
    pipeline: SecurityPipeline | None = field(init=False)
    events: deque = field(default_factory=lambda: deque(maxlen=4000))
    counts: Counter = field(default_factory=Counter)        # (traffic, verdict) -> n
    layer_counts: Counter = field(default_factory=Counter)  # layer -> blocked n
    reason_counts: Counter = field(default_factory=Counter) # reason key -> n
    last_source: dict = field(default_factory=dict)         # bus -> who last moved it

    def __post_init__(self) -> None:
        self.store = StateStore(self.route)
        if self.defended:
            self.pipeline = SecurityPipeline(self.route, self.settings)
            self.pipeline.audit.echo = False  # the console shows them instead
        else:
            self.pipeline = None

    def ingest(
        self,
        raw: bytes,
        headers: Mapping[str, str],
        ip: str,
        source: str,
        run_id: int | None = None,
        now: float | None = None,
    ) -> IngestResult:
        now = time.time() if now is None else now
        result = ingest(self.store, self.pipeline, raw, headers, ip, now)
        self.record(result, ip, source, run_id, now)
        return result

    def submit(
        self,
        raw: bytes,
        headers: Mapping[str, str],
        ip: str,
        source: str,
        run_id: int | None = None,
        now: float | None = None,
        done: Callable[[IngestResult], None] | None = None,
    ) -> None:
        """Like ``ingest``, but the result goes to ``done``, possibly later."""
        result = self.ingest(raw, headers, ip, source, run_id, now)
        if done:
            done(result)

    @property
    def protected(self) -> bool:
        return self.defended

    def active_layers(self) -> list[str]:
        return [layer["id"] for layer in LAYERS] if self.defended else []

    def record(
        self, result: IngestResult, ip: str, source: str, run_id: int | None, now: float
    ) -> None:
        p = result.payload if result.payload and "bus_id" in result.payload else {}
        layer = None if result.accepted else layer_of(result.reason)
        self.events.append(
            Event(
                id=next(_event_ids),
                t=now,
                lane=self.name,
                source=source,
                run_id=run_id,
                ip=ip,
                bus_id=p.get("bus_id"),
                lat=p.get("lat"),
                lon=p.get("lon"),
                speed_kmh=p.get("speed_kmh"),
                status_field=p.get("status"),
                http=result.status,
                reason=result.reason,
                layer=layer,
                layers_on=len(self.active_layers()),
            )
        )
        traffic = "legit" if source == "legit" else "attack"
        self.counts[(traffic, "accepted" if result.accepted else "blocked")] += 1
        if result.accepted:
            self.last_source[p["bus_id"]] = source
        else:
            self.layer_counts[layer] += 1
            self.reason_counts[reason_key(result.reason)] += 1

    def events_since(self, after_id: int) -> list[Event]:
        return [e for e in self.events if e.id > after_id]
