# Pico gateway (實體偵測閘道)

A Raspberry Pi Pico 2 W makes the accept/reject decision for every packet. The PC runs
the usual transport server but hands each packet to the board over USB and obeys the
verdict, so the replayer, stop board, and attack scripts work unchanged.

```
replay / attacks ──HTTP──► server (PC) ──USB──► Pico: token → HMAC → nonce
                              ▲                    │  LED, button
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

Rerun step 3 after changing the token or secret in `.env`. The secret is stored
readable on the board, so use lab secrets only.

## Run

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
| 3 flashes, repeating | malformed packet, or the clock is not set |
| Continuous fast flashing | 429: nonce cache full |

Short press: defense on/off. Hold 2 s: clear the alarm and the stop board. Used nonces
are kept, so a reset does not let old packets back in.

## Limits

- **Checks so far:** token, HMAC, freshness, nonce. A compromised device with valid
  credentials still gets through, and there is no rate limit yet, so the flood,
  stealth-drift, and ETA-poisoning attacks are not covered by this version.
- **Replay:** the first copy of a captured packet passes if the original never reached
  the board. Every later copy is refused.
- **Clock:** the board has no battery clock. The PC sets it once after each power-up;
  later attempts are ignored. That first message is not authenticated.
- **USB is trusted.** Anyone with USB access can stop the program or read the secret.
- **No answer from the board** means the packet is refused (503).
