# CyberTransit

**Attack & Defense Lab for Taiwan Smart Bus Telemetry (Taipei Route 307)**

CyberTransit is a self-contained, loopback-only security lab. It replays simulated
buses on the real Taipei **Route 307** stops into a small transport server that computes
estimated arrival times (ETA) and drives a smart stop board — then it shows, with
working code, how that telemetry can be attacked and how a layered defense stops
each attack.

> Everything runs on `127.0.0.1`. No hardware required, no external targets, no impact on
> any real transit system. See [Ethics & Data Governance](#ethics--data-governance).

> 資料來源：交通部運輸資料流通服務平臺 (TDX)
> Data source: Transport Data eXchange (TDX), MOTC, Taiwan.

---

## Why this lab is interesting

Most telemetry demos stop at "send a packet with no auth, watch it break." This
lab goes further: alongside the obvious attacks it implements **stealthy**
techniques that *respect* the naive checks, and defenses that are strong enough to
catch them.

| | Basic (easy to spot) | Advanced (the interesting part) |
| --- | --- | --- |
| **Attacks** | GPS teleport spoof, status spoof, raw flood | Low-and-slow trajectory drift (stays under the speed/geofence limits), captured-packet **replay**, ETA-average **poisoning** |
| **Defenses** | API token, speed cap, geofence, status allow-list, rate limit, audit log | **HMAC** request signing with nonce + timestamp (anti-replay), a **Kalman-filter** physics anomaly detector, and **route map-matching** (cross-track distance to the real polyline) |

The headline result: the basic defenses block the loud attacks but **miss** the
stealthy ones — and the advanced defenses catch what the basics let through.

---

## Architecture

```
          data/tdx_route_307.json            (Route 307 stops + simulated buses)
                     │
                     ▼
        ┌───────────────────────────┐   POST /update (telemetry)
        │  replayer  (every 3 s)     │ ─────────────────────────────┐
        └───────────────────────────┘                               │
                                                                     ▼
        attacks/  ── spoof / flood / stealth / replay / poison ──►  ┌──────────────────────────┐
                                                                     │  transport server         │
        GET /board  ◄──────────────────────────────────────────────│  (FastAPI)                │
        smart stop board (web + terminal)                           │  ETA engine (haversine)   │
                                                                     │  ─ defense middleware ─   │
                                                                     │   token · HMAC+nonce ·    │
                                                                     │   plausibility · Kalman · │
                                                                     │   map-match · rate-limit ·│
                                                                     │   audit → security.log    │
                                                                     └──────────────────────────┘
```

See [`docs/architecture.md`](docs/architecture.md) for details.

## Project phases

Built in four phases, each on its own branch and merged into `main`:

1. **Phase 1 — Core system** (`feat/core`) — [docs](docs/phase1-core.md): snapshot,
   replayer, server, ETA, board.
2. **Phase 2 — Attacks** (`feat/attack-sim`) — [docs](docs/phase2-attacks.md):
   basic + advanced offensive scripts.
3. **Phase 3 — Defenses** (`feat/defense`) — [docs](docs/phase3-defense.md): the
   layered security pipeline.
4. **Phase 4 — Verification & demo** (`feat/verify`) — [results](docs/evidence/verification-results.md),
   [demo script](docs/demo-script.md): rerun attacks against the hardened server.

All phases live in this one project; nothing extra to clone.

## Quick start

```bash
python -m venv .venv
# Windows:      .venv\Scripts\activate
# macOS/Linux:  source .venv/bin/activate
pip install -r requirements.txt
```

**Watch it in the lab console (recommended):**
```bash
python -m cybertransit.cli lab
# open http://127.0.0.1:8000/lab
```
One page shows the same Route 307 feed going into an **open** server and a
**defended** server side by side. Launch any of the six attacks with a button and
watch what it does to the map and the stop board without the defense, and which
layer stops it with the defense on. Every blocked packet can be opened to see its
content and the reason. See [`docs/lab.md`](docs/lab.md).

**See it work (open baseline):**
```bash
python -m cybertransit.cli serve          # terminal 1
python -m cybertransit.cli replay         # terminal 2
# open http://127.0.0.1:8000/board  (or: python -m cybertransit.cli board)
```

**Attack it** (see [docs/phase2-attacks.md](docs/phase2-attacks.md)):
```bash
python attacks/spoof.py        python attacks/flood.py
python attacks/stealth_drift.py  python attacks/replay_attack.py  python attacks/eta_poison.py
```

**Harden it:**
```bash
python -m cybertransit.cli serve --defended   # terminal 1
python -m cybertransit.cli replay             # terminal 2 (auto-signs)
```

**Put a real device in the loop (optional):** a Raspberry Pi Pico 2 W can check every
packet and flash an LED when it blocks one: `python -m cybertransit.cli lab --pico`. See [`docs/pico.md`](docs/pico.md).

**Prove the defenses — one command:**
```bash
python -m cybertransit.cli verify
```

## Verification results

Every attack, rerun on a fresh open server and a fresh defended server
(reproduce with `cybertransit verify`; full logs in
[`docs/evidence/`](docs/evidence/)):

| Attack | Open server | Defended server | Blocking layer |
| --- | --- | --- | --- |
| spoof | accepted (200) | blocked (401) | API token |
| flood | 368 accepted, 0 throttled | 0 accepted, 323 throttled | rate limit (429) |
| replay | 5 / 5 accepted | 0 / 5 accepted | route check, then anti-replay (401) |
| stealth drift | accepted to end | **not blocked** (15 steps, at most 87 m off) | map-matching, beyond 120 m |
| eta poison | ETA poisoned | all poison rejected (422) | speed cross-check |

These runs use the real stops of the TDX route. Its 66-stop polyline bends with the drift, so the
short run never leaves the 120 m corridor; longer runs are blocked. On the synthetic
13-stop snapshot the same drift is blocked at 120 m. See
[Phase 3](docs/phase3-defense.md#working-with-a-live-sampled-feed).

## Project structure

```
cybertransit/            core package
  server.py  state.py  eta.py  board.py  replayer.py  cli.py
  geo.py  signing.py  config.py  models.py  ingest.py
  lab/                   visual console: open vs defended lanes, attacks, UI
    app.py  core.py  lanes.py  feed.py  attacks.py  static/
  security/              defense pipeline
    pipeline.py  auth.py  ratelimit.py  motion.py  plausibility.py  mapmatch.py  kalman.py  audit.py
firmware/pico/           MicroPython gateway for the Pico 2 W
attacks/                 spoof  flood  stealth_drift  replay_attack  eta_poison
scripts/                 generate_snapshot  fetch_snapshot  run_verification
data/tdx_route_307.json       default feed: real stops, simulated buses
data/tdx_route_307_live.json  recorded TDX feed (2026-12-17)
docs/                    architecture, threat model, per-phase docs, evidence
tests/                   geometry, ETA, signing, and every defense layer
```

## Data

The default feed (`data/tdx_route_307.json`) has the 66 real Route 307 stops and **10
simulated buses** reporting every 3 s. The defense accepts all of their reports, so any
blocked packet in a demo is an attack. Regenerate it with the command below, which
refuses to write a feed that the defense would reject:

```bash
python scripts/generate_snapshot.py
```

A recorded feed is kept in `data/tdx_route_307_live.json`: 16 real buses from 2026-12-17,
with pauses of up to 47 s where TDX rate-limited the poller. The defense rejects 44 of its
459 reports, because the route line joins the stops with straight lines and real roads
bend up to 322 m away from it. To replay it, copy it over the default file.

To capture new live data, add your free TDX OAuth2 keys to `.env` (see `.env.example`)
and run:

```bash
python scripts/fetch_snapshot.py      # overwrites the default feed
```

> The TDX free tier has strict per-second and daily quotas. If the fetch returns
> `429 Too Many Requests`, it retries with backoff; if the quota is spent, wait a
> few minutes, lower `--frames`, or just keep using the snapshot you have.

## Ethics & Data Governance

- **Isolated local testing.** Real route/telemetry data is fetched once and cached
  to a local snapshot. All offensive simulations run against a loopback server
  (`127.0.0.1`) only — zero impact on TDX or any live infrastructure.
- **Credential protection.** TDX OAuth2 keys live in a local `.env` excluded by
  `.gitignore`; no secret is ever committed.
- **Mandatory attribution.** All boards, docs, and presentations display
  `資料來源：交通部運輸資料流通服務平臺 (TDX)` per the TDX Open Data Licensing Terms.

## License

[MIT](LICENSE) © 2026 CyberTransit — Group 7.
