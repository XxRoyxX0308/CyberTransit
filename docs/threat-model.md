# Threat Model

## System under test

A smart-transit telemetry pipeline: field devices report bus positions to a
transport server, which computes ETAs and drives public stop boards.

## Assets

| Asset | Why it matters |
| --- | --- |
| Board integrity | Riders trust the ETA and status shown. |
| ETA accuracy | Wrong ETAs erode trust and can strand riders. |
| Server availability | A lagging/overloaded server blanks every board. |
| Telemetry authenticity | Decisions downstream assume reports are genuine. |

## Trust boundary

The only boundary is the network edge in front of `POST /update`. Anything that
can reach that endpoint can attempt to influence the board. In the open baseline
there is **no** authentication, so the boundary is wide open.

## Actors

| Actor | Capability |
| --- | --- |
| Outsider | Can reach `/update`; has no credentials. |
| On-path attacker | Can observe traffic (capture valid signed requests) but not the secret. |
| Compromised device | Holds valid credentials; sends attacker-chosen content. |

## Attack → defense matrix

Each attack is designed to probe a different layer, so every defense has a job:

| # | Attack | Actor | STRIDE | Beats naive checks? | Caught by |
| --- | --- | --- | --- | --- | --- |
| 1 | GPS teleport / fake status | Outsider | Spoofing / Tampering | — | API token (401) |
| 2 | Telemetry flood | Outsider | DoS | — | Rate limit (429) |
| 3 | Stealth trajectory drift | Compromised device | Tampering | **Yes** (stays < 90 km/h, inside geofence) | Map-matching + Kalman (422) |
| 4 | Captured-packet replay | On-path | Spoofing | **Yes** (token is valid) | Nonce + timestamp (401) |
| 5 | ETA-average poisoning | Compromised device | Tampering | **Yes** (plausible speed value) | Reported-vs-implied speed (422) |

The three advanced attacks (3-5) are the point of the lab: they slip past the
"obvious" defenses (token, speed cap, geofence) and are stopped only by the
advanced layer (HMAC anti-replay, Kalman physics, map-matching, speed cross-check).

## Out of scope

Transport-layer security (TLS), OS hardening, and physical GPS-signal spoofing of
the bus hardware itself. The lab operates at the telemetry-application layer and
stays entirely on loopback.
