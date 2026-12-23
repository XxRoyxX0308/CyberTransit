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
| 1 | API token | `security/auth.py` | unauthenticated clients | 401, then 429 |
| 2 | Signature + anti-replay (HMAC, timestamp, nonce) | `security/auth.py` | forged / replayed requests | 401, then 429 |
| 3 | Rate limit (per bus, per gateway) | `security/ratelimit.py` | floods with valid credentials | 429 |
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
normalised innovation squared (Mahalanobis distance in sigmas). On the
bundled snapshot, legitimate motion peaks at **1.9σ** while a 70 m lateral hop (still under
90 km/h and within 120 m of the road) measures **6.4σ** — caught at the 4σ gate.

### Route map-matching (`mapmatch.py`)
A real Route 307 bus is always within GPS error of the route polyline. Reports
beyond 120 m cross-track are rejected — this is what stops the slow stealth drift
that every speed/geofence check waves through.

## Working with a live, sampled feed

The recorded TDX capture (`data/tdx_route_307_live.json`) has 16 buses behind one IP, repeats old positions, and pauses for
up to 47 s when TDX rate-limits the poller. Three changes let honest buses through
without opening a gap:

- **Rate limit by identity.** Requests that fail authentication share a budget of 30
  per 10 s per IP. Authenticated ones get 20 per bus, with a ceiling of 150 per IP so
  a stolen credential cannot flood by inventing bus IDs.
- **Motion timing (`motion.py`).** Each move gets a shortest and longest possible
  duration, counting repeats and silence. A jump is rejected only if it is too fast
  even in the longest case. On a steady feed both are equal and nothing is relaxed.
- **Accumulated speed lies.** When fixes are far apart, one speed mismatch proves
  nothing (a bus can drive, then stop). A CUSUM score rejects a bus that keeps lying.
  A lie caught directly marks the bus as distrusted until honest reports clear it.

The replayer also paces frames by their recorded times. The capture spans 338 s, not
the 87 s its frame numbers suggest, so a fixed 3 s pace moved buses about 4x too fast.

| Normal traffic, simulated through the pipeline | Before | After |
| --- | --- | --- |
| Bundled snapshot, first pass | 270 / 270 | 270 / 270 |
| Bundled snapshot, second pass | 19 / 270 | 270 / 270 |
| Live TDX snapshot | 80 / 459 | 415 / 459 |

Known limits: the 44 live reports still rejected are more than 120 m from the route,
because the polyline only joins the stops with straight lines. For the same reason a
short drift (15 steps, up to 87 m) can stay inside the 120 m corridor on that route.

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
