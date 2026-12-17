"""Security layer for the transport server.

A composable pipeline of independent checks, each targeting a distinct class of
attack. Every rejection is written to the audit log. The pipeline is active only
when the server runs in defended mode.

Layers, in order of evaluation:

    1. rate limit          (sliding window per client)      -> 429
    2. authentication      (API token)                       -> 401
    3. signature/anti-replay (HMAC + timestamp + nonce)      -> 401
    4. static plausibility (status, speed cap, geofence)     -> 422
    5. dynamic plausibility (implied vs reported speed)      -> 422
    6. map-matching        (cross-track to route polyline)   -> 422
    7. physics             (Kalman NIS gate)                 -> 422
"""

from .pipeline import Decision, RequestInfo, SecurityPipeline

__all__ = ["Decision", "RequestInfo", "SecurityPipeline"]
