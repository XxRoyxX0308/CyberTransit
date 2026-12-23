"""Does the defense wrongly reject a snapshot's own (honest) traffic?"""

from __future__ import annotations

import json
import random

from .config import Settings
from .replayer import frame_offsets, trip_id
from .security import RequestInfo, SecurityPipeline
from .signing import NONCE_HEADER, SIGNATURE_HEADER, TIMESTAMP_HEADER, TOKEN_HEADER, sign
from .state import RouteModel


def honest_requests(snapshot: dict, settings: Settings, jitter_s: float, seed: int, passes: int):
    """Signed requests for several passes, each frame arriving up to ``jitter_s`` late."""
    rng = random.Random(seed)
    offsets = frame_offsets(snapshot["frames"], settings.replay_interval_s)
    start = 1_800_000_000.0
    n = 0
    for trip in range(1, passes + 1):
        for frame, offset in zip(snapshot["frames"], offsets):
            now = start + offset + rng.uniform(0, jitter_s)
            for bus in frame["buses"]:
                payload = {**bus, "bus_id": trip_id(bus["bus_id"], trip)}
                body = json.dumps(payload).encode()
                n += 1
                ts, nonce = str(int(now)), f"feedcheck-{n}"
                headers = {
                    TOKEN_HEADER: settings.api_token, TIMESTAMP_HEADER: ts, NONCE_HEADER: nonce,
                    SIGNATURE_HEADER: sign(settings.hmac_secret, body, ts, nonce),
                }
                yield RequestInfo("gateway", headers, body, payload, now)
        start += offsets[-1] + settings.replay_interval_s


def rejected_reports(
    snapshot: dict, settings: Settings, jitter_s: float = 0.0, seed: int = 0, passes: int = 2
) -> list[tuple[str, str]]:
    """``(bus_id, reason)`` for every honest report the full defense refuses."""
    pipe = SecurityPipeline(RouteModel(snapshot), settings)
    pipe.audit.record = lambda *args: None
    out = []
    for req in honest_requests(snapshot, settings, jitter_s, seed, passes):
        decision = pipe.evaluate(req)
        if not decision.ok:
            out.append((req.payload["bus_id"], decision.reason))
    return out
