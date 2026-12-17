# Phase 4 — Verification & Demo

The final phase proves the defenses work by rerunning every attack against both an
open and a hardened server, and packages the evidence.

## One command

```bash
python -m cybertransit.cli verify        # or: python scripts/run_verification.py
```

The harness (`scripts/run_verification.py`):

1. starts a **fresh** server per scenario (all lab clients share `127.0.0.1`, so a
   flood's rate-limit state must not carry into the next attack),
2. runs each attack against an open server and a defended server,
3. seeds a legitimate signed report before the ETA-poison run so the dynamic speed
   check has a reference (modelling a device that was honest, then compromised),
4. writes per-attack output and a results table to [`evidence/`](evidence/).

## Output

- [`evidence/verification-results.md`](evidence/verification-results.md) — the
  open-vs-defended table and a sample of `security.log`.
- `evidence/<attack>-open.txt` / `evidence/<attack>-defended.txt` — captured runs.

## Result summary

| Attack | Open | Defended | Layer |
| --- | --- | --- | --- |
| spoof | accepted | 401 | API token |
| flood | all accepted | 429 throttled | rate limit |
| replay | all accepted | 1 then replay-blocked | anti-replay |
| stealth drift | accepted | 422 off-route | map-matching |
| eta poison | ETA inflated | 422, ETA honest | speed cross-check |

## Demo video

See [demo-script.md](demo-script.md) for the 2-minute shot list.
