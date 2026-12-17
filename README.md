# CyberTransit

**Attack & Defense Lab for Taiwan Smart Bus Telemetry (Taipei Route 307)**

CyberTransit is a self-contained, loopback-only security lab. It replays real
Taipei **Route 307** bus telemetry into a small transport server that computes
estimated arrival times (ETA) and drives a smart stop board — then it shows, with
working code, how that telemetry can be attacked and how a layered defense stops
each attack.

> Everything runs on `127.0.0.1`. No hardware, no external targets, no impact on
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
          data/tdx_route_307.json            (real Route 307 snapshot, cached offline)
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

The repository is built in four phases, each on its own branch and merged into
`main`:

1. **Phase 1 — Core system** (`feat/core`): snapshot, replayer, server, ETA, board.
2. **Phase 2 — Attacks** (`feat/attack-sim`): basic + advanced offensive scripts.
3. **Phase 3 — Defenses** (`feat/defense`): layered security middleware.
4. **Phase 4 — Verification & demo** (`feat/verify`): re-run attacks against the
   hardened server and document the before/after evidence.

## Quick start

```bash
python -m venv .venv
# Windows:  .venv\Scripts\activate
# macOS/Linux:  source .venv/bin/activate
pip install -r requirements.txt

# 1) Run the transport server
python -m cybertransit.cli serve

# 2) In another terminal, replay real Route 307 telemetry
python -m cybertransit.cli replay

# 3) Open the smart stop board
#    http://127.0.0.1:8000/board
```

> Full attack/defense usage is documented per phase in [`docs/`](docs/) and in the
> relevant branch.

## Data

The lab ships a bundled snapshot (`data/tdx_route_307.json`) built from the real
Route 307 corridor so it runs fully offline. To refresh it from live TDX, add your
free TDX OAuth2 keys to `.env` (see `.env.example`) and run:

```bash
python scripts/fetch_snapshot.py
```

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
