# 2-Minute Demo Script

A shot list for the demo video. Have three terminals ready plus a browser on
`http://127.0.0.1:8000/board`. It runs offline. For a steady
3-second board, first run `python scripts/generate_snapshot.py` (synthetic, 13 stops).

## 0:00 - 0:20  Normal operation
```bash
python -m cybertransit.cli serve        # terminal 1 (open mode)
python -m cybertransit.cli replay       # terminal 2
```
Show the browser board: three buses live, ETAs counting down, the
`資料來源：交通部運輸資料流通服務平臺 (TDX)` attribution in the footer.

## 0:20 - 0:50  Attacks break the open board
```bash
python attacks/spoof.py        # teleport + fake "service suspended"
python attacks/eta_poison.py   # a moving bus reports it is crawling
python attacks/flood.py --duration 5    # ~350 req/s of junk, all accepted
```
Narrate: no auth, no validation — a bus jumps to Kaohsiung at 850 km/h, ETAs
balloon, the board fills with junk.

## 0:50 - 1:00  Harden the server
Stop terminal 1, then:
```bash
python -m cybertransit.cli serve --defended     # terminal 1 (defended)
python -m cybertransit.cli replay               # terminal 2 (auto-signs)
```
Show the board is correct again with legitimate signed telemetry.

## 1:00 - 1:40  The same attacks are blocked
Run each attack against its own fresh defended server (one per attack, so the
rate limiter does not carry over):
```bash
python attacks/spoof.py            # HTTP 401 (no token)
python attacks/flood.py --duration 5    # throttled to 429
python attacks/replay_attack.py    # 1 accepted, the rest replay-blocked
python attacks/stealth_drift.py    # slips under speed/geofence, caught off-route
python attacks/eta_poison.py       # rejected by the speed cross-check
```
Show `security.log` filling with `[BLOCKED] ...` lines (reason + IP + payload).

## 1:40 - 2:00  One-command proof
```bash
python -m cybertransit.cli verify
```
Show the open-vs-defended results table and point at
`docs/evidence/verification-results.md`.

> Tip: for the cleanest recording, let `verify` produce the table, then narrate
> over it. Every attack is loud and accepted on the left, blocked by a named layer
> on the right.
