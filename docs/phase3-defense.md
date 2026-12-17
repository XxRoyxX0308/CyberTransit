# Phase 3 — Defenses

Run the server in defended mode and everything else is unchanged:

```bash
python -m cybertransit.cli serve --defended     # security pipeline active
python -m cybertransit.cli replay               # auto-signs when the server is defended
```

The replayer detects the defended server via `/health` and signs every request, so
legitimate telemetry keeps flowing while attacks are blocked.

## The pipeline

Checks run in this order; the first failure rejects the request and is written to
`security.log`.

| # | Layer | Module | Rejects | HTTP |
| --- | --- | --- | --- | --- |
| 1 | Rate limit (sliding window / IP) | `security/ratelimit.py` | floods | 429 |
| 2 | API token | `security/auth.py` | unauthenticated clients | 401 |
| 3 | Signature + anti-replay (HMAC, timestamp, nonce) | `security/auth.py` | forged / replayed requests | 401 |
| 4 | Static plausibility (status, speed cap, geofence) | `security/plausibility.py` | impossible single reports | 422 |
| 5 | Dynamic plausibility (implied vs reported speed) | `security/plausibility.py` | teleports, ETA poisoning | 422 |
| 6 | Route map-matching (cross-track) | `security/mapmatch.py` | off-route drift | 422 |
| 7 | Physics (Kalman NIS gate) | `security/kalman.py` | trajectory-inconsistent jumps | 422 |

Only accepted reports advance the per-bus reference state (last position, Kalman
filter), so an attacker cannot gradually "teach" the detectors a bogus path.

## The advanced layers

### HMAC signing + anti-replay (`auth.py`, `signing.py`)
Each request is signed with `HMAC-SHA256(secret, timestamp \n nonce \n body)`. A
static token alone cannot stop a replay; here a captured request is accepted at
most once (its nonce is burned immediately) and not at all once its timestamp
leaves the freshness window.

### Kalman physics detector (`kalman.py`)
A 2-D constant-velocity Kalman filter per bus. Every report is gated on its
normalised innovation squared (Mahalanobis distance in sigmas). Tuned on the real
route, legitimate motion peaks at **0.75σ** while a 70 m lateral hop (still under
90 km/h and within 120 m of the road) measures **6.4σ** — caught at the 4σ gate.

### Route map-matching (`mapmatch.py`)
A real Route 307 bus is always within GPS error of the route polyline. Reports
beyond 120 m cross-track are rejected — this is what stops the slow stealth drift
that every speed/geofence check waves through.

## Verified results (defended server)

| Attack | Result | Blocking layer |
| --- | --- | --- |
| Legit signed replay | 30/30 accepted, 0 blocks | — (passes) |
| GPS spoof / fake status | `HTTP 401` | API token |
| Telemetry flood | 0 accepted, 753/781 throttled | rate limit (429) |
| Replay (×5) | 1 accepted, 4 × `replayed_nonce` | anti-replay (401) |
| Stealth drift | accepted to 108 m, then blocked at 120 m | map-matching (422) |
| ETA poison (×6) | 0 accepted, board ETA stays honest (1.9 min) | speed cross-check (422) |

Sample `security.log` lines:

```
[BLOCKED] 2026-12-17 21:.. - IP: 127.0.0.1 - HTTP 422 - speed_mismatch(reported=2.0,implied=20) - bus=307-A ...
[BLOCKED] 2026-12-17 21:.. - IP: 127.0.0.1 - HTTP 422 - off_route(132m) - bus=307-A ...
[BLOCKED] 2026-12-17 21:.. - IP: 127.0.0.1 - HTTP 401 - replayed_nonce - bus=307-A ...
```

## Note on testing from one host

Every client in the lab shares the `127.0.0.1` source IP, so run one attack per
fresh server (or space them out past the rate-limit window) — otherwise a flood's
throttling spills over onto the next attack. The Phase 4 verification harness
starts a fresh server per scenario for exactly this reason.
