"""The lab: ground truth, the lanes, the legit feed, and running attacks.

There are two lanes, or three with a Pico attached.

Everything runs on one asyncio event loop, so the feed, the attacks and the HTTP
handlers never touch the stores at the same time.
"""

from __future__ import annotations

import asyncio
import time
from collections import Counter

from ..config import SETTINGS
from ..eta import compute_etas
from ..geo import distance_to_polyline_m, haversine_m
from ..state import BusState, RouteModel, StateStore
from .attacks import KINDS, RUNNERS, AttackError, AttackRun
from .feed import LegitFeed, Packet
from ..pico import PicoPipeline
from .lanes import LAYERS, Lane
from .pico_lane import PicoLane

TAMPER_M = 25.0  # a bus this far from its true position has been tampered with
ETA_DIFF_MIN = 1.0  # an ETA this far off the truth counts as affected


class Lab:
    def __init__(self, route: RouteModel | None = None, pico: PicoPipeline | None = None):
        self.route = route or RouteModel.from_file()
        self.pico = pico
        self.pico_task: asyncio.Task | None = None
        self.runs: list[AttackRun] = []
        self.tasks: dict[int, asyncio.Task] = {}
        self.feed_task: asyncio.Task | None = None
        self._build()

    # ----------------------------------------------------------------- lifecycle

    def _build(self) -> None:
        self.truth = StateStore(self.route)
        self.lanes = {
            "open": Lane("open", defended=False, route=self.route),
            "defended": Lane("defended", defended=True, route=self.route),
        }
        if self.pico:
            self.lanes["pico"] = PicoLane("pico", True, self.route, pico=self.pico)
        self.feed = LegitFeed(self.truth, list(self.lanes.values()))

    def start(self) -> None:
        self.start_pico()
        self.feed_task = asyncio.get_running_loop().create_task(self.feed.run())

    def start_pico(self) -> None:
        if not self.pico:
            return
        loop = asyncio.get_running_loop()
        lane = self.lanes["pico"]

        def on_event(event: dict) -> None:  # called from the USB reader thread
            if event.get("ev") == "reset":
                loop.call_soon_threadsafe(lane.clear)

        self.pico.on_event = on_event
        self.pico_task = loop.create_task(lane.work())

    async def stop(self) -> None:
        tasks = [t for t in [self.feed_task, self.pico_task, *self.tasks.values()] if t]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.tasks.clear()
        self.feed_task = self.pico_task = None

    async def reset(self) -> None:
        await self.stop()
        for run in self.runs:
            if run.state == "running":
                run.state = "cancelled"
        self.runs.clear()
        self._build()
        self.start()

    # ------------------------------------------------------------------- attacks

    def launch(self, kind: str, target: str = "both") -> AttackRun:
        if kind not in RUNNERS:
            raise AttackError(f"未知的攻擊：{kind}")
        if any(r.kind == kind and r.state == "running" for r in self.runs):
            raise AttackError(f"「{KINDS[kind]['name']}」正在執行中")
        names = list(self.lanes) if target in ("both", "all") else [target]
        if any(n not in self.lanes for n in names):
            raise AttackError(f"未知的目標：{target}")
        run = AttackRun(kind, [self.lanes[n] for n in names])
        self.runs.append(run)
        self.runs[:] = self.runs[-30:]

        async def go() -> None:
            try:
                await RUNNERS[kind](self, run)
                await run.settle()
                run.state = "done"
            except AttackError as exc:
                run.state = "failed"
                run.note(str(exc))
            except asyncio.CancelledError:
                run.state = "cancelled"
                raise
            finally:
                run.finished_at = time.time()
                self.tasks.pop(run.id, None)

        self.tasks[run.id] = asyncio.get_running_loop().create_task(go())
        return run

    def busiest_truth_bus(self) -> str | None:
        """The real bus that serves the most stops right now."""
        served = Counter(
            e.serving_bus for e in compute_etas(self.route, self.truth.buses()) if e.serving_bus
        )
        if served:
            return served.most_common(1)[0][0]
        buses = self.truth.buses()
        return buses[0].bus_id if buses else None

    def replay_capture(self) -> tuple[str, Packet, Packet | None] | None:
        """A real bus with an old captured packet far from where it is now."""
        best = None
        for bus_id, packets in self.feed.captured.items():
            real = self.truth.get(bus_id)
            if not packets or real is None:
                continue
            old = packets[0]
            moved = haversine_m((real.lat, real.lon), (old.payload["lat"], old.payload["lon"]))
            score = (moved, time.time() - old.sent_at)
            if best is None or score > best[0]:
                fresh = packets[-1] if len(packets) > 1 else None
                best = (score, bus_id, old, fresh)
        if best is None:
            return None
        return best[1], best[2], best[3]

    def poison_placement(self):
        """A stop and an along-route offset where a phantom bus becomes its server.

        Picks the stop with the longest gap back to the nearest real bus upstream,
        and parks the phantom up to 700 m before it, inside that gap.
        """
        offsets = sorted(
            b.history[-1][1] for b in self.truth.buses() if b.history
        )
        best = None
        for stop in self.route.stops[3:]:
            upstream = [o for o in offsets if o <= stop.offset_m]
            gap = stop.offset_m - (upstream[-1] if upstream else 0.0)
            if best is None or gap > best[0]:
                best = (gap, stop)
        gap, stop = best
        back = min(700.0, gap * 0.6)
        return stop, max(0.0, stop.offset_m - back)

    # --------------------------------------------------------------------- state

    def _lane_view(self, lane: Lane, truth: dict[str, BusState], truth_etas) -> dict:
        poly = self.route.polyline
        buses = lane.store.buses()
        bus_kind: dict[str, str] = {}
        bus_rows = []
        for b in buses:
            real = truth.get(b.bus_id)
            if real is None:
                kind, dev = "phantom", None
            else:
                dev = haversine_m(b.point, real.point)
                differs = dev > TAMPER_M or b.status != real.status or abs(b.speed_kmh - real.speed_kmh) > 5
                if not differs:
                    kind = "legit"
                elif lane.last_source.get(b.bus_id) == "legit":
                    kind = "stale"  # honest reports were rejected: lagging, not forged
                else:
                    kind = "tampered"
            bus_kind[b.bus_id] = kind
            bus_rows.append({
                "id": b.bus_id,
                "lat": b.lat,
                "lon": b.lon,
                "speed": b.speed_kmh,
                "status": b.status,
                "kind": kind,
                "dev_m": None if dev is None else round(dev),
                "true": None if real is None or kind == "legit" else [real.lat, real.lon],
                "offroute_m": round(distance_to_polyline_m(b.point, poly)),
            })

        status_of = {b.bus_id: b.status for b in buses}
        etas = compute_etas(self.route, buses)
        stops, errs = [], []
        affected = suspended = hijacked = 0
        for e, t in zip(etas, truth_etas):
            serving_kind = bus_kind.get(e.serving_bus) if e.serving_bus else None
            serving_status = status_of.get(e.serving_bus) if e.serving_bus else None
            diff = None
            if e.eta_minutes is not None and t.eta_minutes is not None:
                diff = round(e.eta_minutes - t.eta_minutes, 1)
                errs.append(abs(diff))
            is_susp = serving_status in ("service_suspended", "out_of_service")
            hit = (
                is_susp
                or (diff is not None and abs(diff) >= ETA_DIFF_MIN)
                or ((e.eta_minutes is None) != (t.eta_minutes is None))
                or serving_kind in ("phantom", "tampered")
            )
            affected += hit
            suspended += is_susp
            hijacked += serving_kind in ("phantom", "tampered")
            stops.append({
                "seq": e.sequence,
                "eta": e.eta_minutes,
                "truth": t.eta_minutes,
                "diff": diff,
                "serving": e.serving_bus,
                "serving_kind": serving_kind,
                "serving_status": serving_status,
                "affected": hit,
            })

        c = lane.counts
        return {
            "defended": lane.protected,
            "active_layers": lane.active_layers(),
            "device": lane.device() if isinstance(lane, PicoLane) else None,
            "buses": bus_rows,
            "stops": stops,
            "metrics": {
                "buses": len(buses),
                "truth_buses": len(truth),
                "phantom": sum(k == "phantom" for k in bus_kind.values()),
                "tampered": sum(k == "tampered" for k in bus_kind.values()),
                "stale": sum(k == "stale" for k in bus_kind.values()),
                "missing": sum(1 for bid in truth if bid not in bus_kind),
                "affected_stops": affected,
                "suspended_stops": suspended,
                "hijacked_stops": hijacked,
                "eta_err_mean": round(sum(errs) / len(errs), 2) if errs else 0.0,
                "eta_err_max": round(max(errs), 1) if errs else 0.0,
                "max_offroute_m": max((r["offroute_m"] for r in bus_rows), default=0),
            },
            "counts": {
                "legit_accepted": c[("legit", "accepted")],
                "legit_blocked": c[("legit", "blocked")],
                "attack_accepted": c[("attack", "accepted")],
                "attack_blocked": c[("attack", "blocked")],
            },
            "layers": dict(lane.layer_counts),
            "reasons": dict(lane.reason_counts.most_common()),
        }

    def state(self, since: int = 0, max_events: int = 1500) -> dict:
        truth_buses = self.truth.buses()
        truth = {b.bus_id: b for b in truth_buses}
        truth_etas = compute_etas(self.route, truth_buses)
        events = sorted(
            (e for lane in self.lanes.values() for e in lane.events_since(since)),
            key=lambda e: e.id,
        )[-max_events:]
        return {
            "now": time.time(),
            "feed": self.feed.status(),
            "truth": {
                "buses": [
                    {"id": b.bus_id, "lat": b.lat, "lon": b.lon, "status": b.status}
                    for b in truth_buses
                ],
                "etas": [e.eta_minutes for e in truth_etas],
            },
            "lanes": {
                name: self._lane_view(lane, truth, truth_etas)
                for name, lane in self.lanes.items()
            },
            "runs": [r.to_dict() for r in reversed(self.runs)],
            "events": [e.to_dict() for e in events],
            "cursor": events[-1].id if events else since,
        }

    def meta(self) -> dict:
        g = SETTINGS.geofence
        return {
            "route_name": self.route.route_name,
            "direction_label": self.route.direction_label,
            "attribution": self.route.attribution,
            "synthetic": self.route.metadata.get("snapshot_kind") == "synthetic",
            "polyline": self.route.polyline,
            "stops": [
                {"seq": s.sequence, "name_zh": s.name_zh, "name_en": s.name_en,
                 "lat": s.lat, "lon": s.lon}
                for s in self.route.stops
            ],
            "lanes": list(self.lanes),
            "layers": LAYERS,
            "attacks": list(KINDS.values()),
            "max_offroute_m": SETTINGS.max_offroute_m,
            "max_speed_kmh": SETTINGS.max_speed_kmh,
            "geofence": [g.lat_min, g.lat_max, g.lon_min, g.lon_max],
            "bus_timeout_s": SETTINGS.bus_timeout_s,
        }
