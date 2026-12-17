# Phase 2 — Attacks

All attacks target `POST /update` on the local server. Run the server in the open
(vulnerable) mode first:

```bash
python -m cybertransit.cli serve          # open baseline
python -m cybertransit.cli replay         # (optional) legitimate background traffic
```

Then run any attack with `--server http://127.0.0.1:8000` (the default).

## Basic attacks

### 1. GPS spoofing & fake status — `attacks/spoof.py`
Unauthenticated. Teleports a bus outside Taipei at 850 km/h and forces a bogus
`service_suspended` status.

```bash
python attacks/spoof.py --scenario both
```
Open server: both `HTTP 200`; the board loses/garbles the target bus.

### 2. Telemetry flood — `attacks/flood.py`
Unauthenticated asyncio flood of fake positions.

```bash
python attacks/flood.py --duration 5 --concurrency 50
```
Open server (sample): ~700 requests in 2 s (~350 req/s), **all accepted, 0 throttled**.

## Advanced attacks

### 3. Stealth trajectory drift — `attacks/stealth_drift.py`
Authenticated (compromised device). Walks the bus off-route in small steps, every
report **under 90 km/h and inside the geofence**.

```bash
python attacks/stealth_drift.py --steps 25 --step-m 12 --dt 1.0
```
Open server (sample): constant ~56 km/h, drifts to hundreds of metres off-route,
every step `HTTP 200`. The naive speed/geofence checks never fire.

### 4. Captured-packet replay — `attacks/replay_attack.py`
Replays one captured valid signed request verbatim.

```bash
python attacks/replay_attack.py --count 10
```
Open server: **all replays accepted** (no anti-replay).

### 5. ETA-average poisoning — `attacks/eta_poison.py`
Authenticated. Bus moves at a real ~22 km/h but reports ~2 km/h, inflating ETAs.

```bash
python attacks/eta_poison.py --steps 12 --fake-speed 2
```
Open server (sample): target stop honest ETA ~1.8 min → **board shows ~13.6 min**.

## Expected contrast (previewing Phase 3)

| Attack | Open server | Defended server |
| --- | --- | --- |
| spoof | accepted (200) | 401 (no token) |
| flood | accepted (200) | 429 after a few requests |
| stealth drift | accepted (200) | 422 once off-route (map-match / Kalman) |
| replay | all accepted | first may pass, repeats 401 (replay) |
| eta poison | ETA inflated | 422 (speed cross-check) |

## Ethics

Every attack targets `127.0.0.1` only. These scripts exist to demonstrate and then
validate defenses in an isolated lab; do not point them at any system you do not
own. See [Ethics & Data Governance](../README.md#ethics--data-governance).
