# Architecture

CyberTransit models a miniature but realistic smart-transit telemetry pipeline so
that each attack and defense maps onto a real-world counterpart.

## Components

| Component | Module | Role |
| --- | --- | --- |
| Snapshot | `data/tdx_route_307.json` | Cached, offline-replayable Route 307 stops + bus motion frames. |
| Fetcher | `scripts/fetch_snapshot.py` | Pulls a fresh snapshot from live TDX (OAuth2). |
| Recorded feed | `data/tdx_route_307_live.json` | Real TDX capture; source of the stops. |
| Generator | `scripts/generate_snapshot.py` | Simulates buses on the real stops and checks that the defense accepts them. |
| Replayer | `cybertransit/replayer.py` | Posts each frame's bus positions to `POST /update` at the pace they were recorded (3 s when bundled). |
| Transport server | `cybertransit/server.py` | FastAPI app: ingests telemetry, serves the board. |
| ETA engine | `cybertransit/eta.py` | Haversine remaining distance ÷ recent average speed. |
| State store | `cybertransit/state.py` | In-memory latest/recent bus state and per-stop ETA. |
| Board | `cybertransit/board.py` | Smart stop board (HTML + terminal renderer). |
| Defense layer | `cybertransit/security/` | Token, HMAC/nonce, plausibility, Kalman, map-match, rate-limit, audit. |
| Attacks | `attacks/` | Offensive scripts, basic and advanced. |

## Telemetry schema

Each telemetry update posted to `POST /update` is a JSON object:

```json
{
  "bus_id": "307-A",
  "lat": 25.0417,
  "lon": 121.5436,
  "speed_kmh": 24.6,
  "status": "in_service",
  "timestamp": "2026-12-17T10:00:00+08:00"
}
```

In the defended configuration the request also carries security headers:

| Header | Meaning |
| --- | --- |
| `X-API-Token` | Shared secret identifying an authorized telemetry client. |
| `X-Timestamp` | Unix time the request was signed (anti-replay freshness). |
| `X-Nonce` | Unique per-request value (anti-replay uniqueness). |
| `X-Signature` | `HMAC-SHA256(secret, canonical(body, timestamp, nonce))`. |

## Request lifecycle (defended)

```
POST /update
  │
  ├─ 1. Authentication     token present & valid?            → 401 (429 if repeated)
  ├─ 2. Signature          HMAC valid, fresh, nonce unused?  → 401 (429 if repeated)
  ├─ 3. Rate limit         within the bus's own window?      → 429
  ├─ 4. Schema/status      well-formed, status allow-listed? → 422
  ├─ 5. Geofence           inside Taipei bounding box?       → 422
  ├─ 6. Map-matching       near the Route 307 polyline?      → 422 (off-route)
  ├─ 7. Physics (Kalman)   consistent with predicted state?  → 422 (anomaly)
  │
  └─ accept → update state → recompute ETA
  (every rejection is written to security.log with reason, source, payload summary)
```

## Design principles

- **One source of truth.** All thresholds live in `cybertransit/config.py`.
- **Defense as middleware.** Security checks are composable layers, not scattered
  `if` statements, so the "before/after" contrast is clean.
- **Deterministic snapshot.** The bundled dataset is reproducible, so the demo
  behaves identically on any laptop, online or offline.
