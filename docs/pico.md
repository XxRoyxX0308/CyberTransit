# Pico gateway (實體偵測閘道)

A Raspberry Pi Pico 2 W makes the accept/reject decision for every packet. The PC runs
the usual transport server but hands each packet to the board over USB and obeys the
verdict, so the replayer, stop board, and attack scripts work unchanged.

```
replay / attacks ──HTTP──► server (PC) ──USB──► Pico: token → HMAC/nonce → rate
                              ▲                    │  → plausibility → speed → route
                              └── 200 / 401 ───────┘
```

## Setup

1. Wire GP15 → 220–330 Ω → LED → GND, and GP14 → button → GND.
2. Install [MicroPython for the Pico 2 W](https://micropython.org/download/RPI_PICO2_W/).
3. Install the firmware. This overwrites `main.py` on the board.

```bash
pip install -r requirements.txt
python scripts/pico_deploy.py
```

The installer also copies the route, the limits from `config.py`, and the token and
secret from `.env`. Rerun it after changing any of them; the server warns when the board
is out of date, except for a changed token or secret, which shows up as every packet
being refused with 401. The secret is stored readable on the board, so use lab secrets only.

## Run in the lab console (recommended)

```bash
python -m cybertransit.cli lab --pico        # or --pico COM3, or --pico sim (no board)
# open http://127.0.0.1:8000/lab
```

The board becomes a third lane beside the open and defended ones and receives the same
packets, so its LED reacts to the attack buttons on the page. The page shows whether the
defense is on, and a short press of the button switches it live.

Packets wait in a queue on the PC, one queue per source IP, served in turn, so a flood
does not hold up the real buses. The Pico itself is not told the source.

## Run as a plain server

```bash
python -m cybertransit.cli pico           # terminal 1 (--sim runs without a board)
python -m cybertransit.cli replay         # terminal 2
python attacks/spoof.py                   # terminal 3
python attacks/replay_attack.py --count 5
# open http://127.0.0.1:8000/board
```

| Signal | Meaning |
| --- | --- |
| Onboard LED on / off | defense on / off |
| External LED, very short blink | packet accepted |
| 2 flashes, repeating | 401: bad token, bad signature, or replay |
| 3 flashes, repeating | 422: impossible position, speed, or status; also malformed packets |
| Continuous fast flashing | 429: flood |

Short press: defense on/off. Hold 2 s: clear the alarm, the tracked buses, and the stop board. Used nonces
are kept, so a reset does not let old packets back in.

## Check it against the PC defense

```bash
python scripts/pico_parity.py     # stop the server first: it needs the USB port
```

This runs one scenario, the recorded feed mixed with attacks on every layer, on the
board and compares each verdict with the Python defense (Kalman switched off). Measured
on 2026-12-22 on a Pico 2 W with MicroPython 1.29.0:

| Packets | Different verdicts | Mean check | Worst check | Free memory |
| --- | --- | --- | --- | --- |
| 850 | 0 | 6.8 ms | 20.6 ms | 377 KB |

## Limits

- **No Kalman layer yet.** All other layers of the PC defense are on the board.
- **First report of a bus:** there is nothing to compare it with, so a false speed in it
  is accepted. Later ones are refused.
- **Stealth drift:** refused beyond 120 m off the route. A shorter drift passes, as with
  the PC defense.
- **Throughput:** a signed packet takes about 13 ms over USB and an unsigned one about
  5 ms, so roughly 80 and 200 per second. A faster flood makes packets wait: the rate
  limit protects the board's data, not the cable.
- **Precision:** positions are accurate to about 0.4 m, so a report that close to the
  120 m limit can be judged differently from the PC defense.
- **One source:** everything arrives over one cable, so the per-IP limits count all
  senders together.
- **Memory:** 64 buses and 512 nonces. When full, new ones are refused.
- **Replay:** the first copy of a captured packet passes if the original never reached
  the board. Every later copy is refused.
- **Clock:** the board has no battery clock. The PC sets it once after each power-up;
  later attempts are ignored. That first message is not authenticated.
- **USB is trusted.** Anyone with USB access can stop the program or read the secret.
- **No answer from the board** means the packet is refused (503).
