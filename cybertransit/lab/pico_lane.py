"""The third lane: every packet is judged by a real (or simulated) Pico.

The board takes 5 to 15 ms per packet, so packets wait in a queue while a background
task has them checked in a thread; the page and the other lanes never wait for USB.
Results are applied on the event loop, like everything else in the lab.

Each source IP has its own queue and they take turns. Otherwise a flood would delay the
real buses behind it. The Pico is still not told where a packet came from.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Mapping

from ..ingest import IngestResult, ingest
from ..pico import PicoPipeline
from ..security import Decision, RequestInfo
from .lanes import LAYERS, Lane

MAX_QUEUED_PER_IP = 2000
MISSING_LAYERS = {"physics"}  # the firmware has no Kalman filter


class _Decided:
    """A pipeline whose answer is already known."""

    def __init__(self, decision: Decision):
        self.decision = decision

    def evaluate(self, req: RequestInfo) -> Decision:
        return self.decision


@dataclass
class _Packet:
    raw: bytes
    headers: Mapping[str, str]
    ip: str
    source: str
    run_id: int | None
    now: float
    done: Callable[[IngestResult], None] | None


@dataclass
class PicoLane(Lane):
    pico: PicoPipeline = field(kw_only=True)
    _queues: dict[str, deque] = field(default_factory=dict, init=False)
    _wake: asyncio.Event = field(default_factory=asyncio.Event, init=False)
    _idle: asyncio.Event = field(default_factory=asyncio.Event, init=False)

    @property
    def protected(self) -> bool:
        """The button can switch the defense off at any time."""
        return self.pico.defended is not False

    def active_layers(self) -> list[str]:
        if not self.protected:
            return []
        return [layer["id"] for layer in LAYERS if layer["id"] not in MISSING_LAYERS]

    def device(self) -> dict:
        return {
            "connected": self.pico.connected,
            "port": self.pico.port_name,
            "defended": self.protected,
            "outdated": self.pico.connected and self.pico.build != self.pico.expected_build,
            "queued": sum(len(q) for q in self._queues.values()),
        }

    def submit(self, raw, headers, ip, source, run_id=None, now=None, done=None) -> None:
        packet = _Packet(raw, headers, ip, source, run_id, time.time() if now is None else now, done)
        queue = self._queues.setdefault(ip, deque())
        if len(queue) >= MAX_QUEUED_PER_IP:
            self._finish(packet, Decision(False, 503, "pico_busy"))
            return
        queue.append(packet)
        self._idle.clear()
        self._wake.set()

    async def drain(self) -> None:
        """Wait until every queued packet has been judged."""
        await self._idle.wait()

    def _next(self) -> _Packet:
        ip, queue = next(iter(self._queues.items()))
        packet = queue.popleft()
        del self._queues[ip]
        if queue:
            self._queues[ip] = queue  # back of the line
        return packet

    def _finish(self, packet: _Packet, decision: Decision) -> None:
        result = ingest(
            self.store, _Decided(decision), packet.raw, packet.headers, packet.ip, packet.now
        )
        self.record(result, packet.ip, packet.source, packet.run_id, packet.now)
        if packet.done:
            packet.done(result)

    async def work(self) -> None:
        """Runs until cancelled; packets still waiting then are refused."""
        packet = None
        try:
            await asyncio.to_thread(self.pico.new_session)
            while True:
                while not self._queues:
                    self._idle.set()
                    self._wake.clear()
                    await self._wake.wait()
                packet = self._next()
                req = RequestInfo(packet.ip, packet.headers, packet.raw, {}, packet.now)
                decision = await asyncio.to_thread(self.pico.evaluate, req)
                self._finish(packet, decision)
                packet = None
        finally:
            refused = Decision(False, 503, "pico_unavailable(lab stopped)")
            if packet:
                self._finish(packet, refused)
            while self._queues:
                self._finish(self._next(), refused)

    def clear(self) -> None:
        """The button was held: start this lane over."""
        self.store.reset()
        for counter in (self.counts, self.layer_counts, self.reason_counts, self.last_source):
            counter.clear()
