# Phase 1 — Core System

Goal: replay real Route 307 telemetry into a transport server that computes ETAs
and drives a live smart stop board.

## Run it

```bash
# (optional) regenerate the bundled snapshot
python scripts/generate_snapshot.py

# terminal 1 — transport server (open/vulnerable baseline)
python -m cybertransit.cli serve

# terminal 2 — replay the Route 307 snapshot
python -m cybertransit.cli replay

# browser — live board
#   http://127.0.0.1:8000/board
# or a terminal board:
python -m cybertransit.cli board
```

## Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/update` | Ingest one telemetry report. |
| `GET` | `/api/board` | Board state as JSON. |
| `GET` | `/board` | Live HTML stop board (polls every 1 s). |
| `GET` | `/health` | Liveness + active bus count + defense flag. |

## Verified output

Health after replay starts:

```json
{"status": "ok", "route": "307", "defended": false, "active_buses": 3}
```

Board (first stops) with three buses live:

```
 1  Banqiao                  eta=None  bus=None      (route start, no upstream bus)
 2  Wanban Bridge            eta=6.0   bus=307-A
 3  Wanhua                   eta=4.1   bus=307-B
 4  Ximen                    eta=1.2   bus=307-C
 5  Taipei Main (Zhongxiao)  eta=4.0   bus=307-C
 6  Shandao Temple           eta=7.5   bus=307-C
```

Footer attribution on every board: `資料來源：交通部運輸資料流通服務平臺 (TDX)`.

## Notes

- The server trusts whatever it receives — no authentication or validation beyond
  the JSON schema. This is the intended vulnerable baseline for Phase 2.
- ETAs use the *reported* speed, averaged over recent reports. Phase 3 hardens
  this against the ETA-poisoning attack.
