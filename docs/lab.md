# Lab console (視覺化攻防實驗室)

```bash
python -m cybertransit.cli lab            # http://127.0.0.1:8000/lab
python -m cybertransit.cli lab --port 8811
python -m cybertransit.cli lab --pico         # adds a lane judged by a Pico 2 W
```

One process, three in-memory servers, all fed the same Route 307 replay (simulated buses):

| | What it receives | Purpose |
| --- | --- | --- |
| **Ground truth** | only the legitimate feed | the baseline every lane is compared with |
| **Open lane** (防禦關閉) | legit feed + attacks, no checks | shows what each attack does |
| **Defended lane** (防禦開啟) | legit feed + attacks, full 7-layer pipeline | shows what gets blocked, by which layer, and why |

With `--pico` there is a fourth server, the **Pico lane** (Pico 實體板): the same traffic,
judged by a board on USB running the same seven layers. See [Pico gateway](pico.md).

Attacks launched from the page go to every lane byte for byte (or to one lane, by
the target switch), so any difference between them is the defense's doing.

## What is on the page

1. **Map** of one server, chosen from the menu above it. Buses glide to each position the
   server accepted, so a successful attack visibly moves them: tampered buses turn red,
   with a dashed line to their true position, and phantom buses are red diamonds. Blocked
   packets are yellow ✕. The second menu, or a click on a bus, zooms in and follows it;
   the automatic view zooms to the target of a drift, replay, or poisoning attack. Below
   the map are that server's KPIs, the seven layers with their block counts, and an ETA
   strip of all 66 stops with the five worst.
2. **Attack buttons** beside the map, with accepted/sent per server. Hover over one for the
   attacker, what it sends, and the expected effect.
3. **ETA error over time** for both lanes: attacks show up as spikes.
4. **Attack packets accepted vs blocked**, per lane in 3 s buckets. Both lanes
   get the same packets, so the bars are the same height and only the colors differ.
5. **Request log**, with filters. Click a row to see the full packet, which layer
   stopped it, and a plain-language reason. The map marks its position.
6. **Results table**: every attack run, with accepted/sent per lane, the blocking
   layers, and notes such as the farthest drift the defense accepted.

## Attacks

| Attack | Actor | Open lane | Defended lane |
| --- | --- | --- | --- |
| GPS teleport | outsider | real bus vanishes to Kaohsiung, ETAs break | L1 token (401) |
| Fake status | outsider | the bus's stops show 「停駛」 | L1 token (401) |
| Flood | outsider | ~300 phantom buses take over the board | L1, then L3 rate limit (429) |
| Replay | LAN sniffer | real bus dragged back to an old position | L2 anti-replay (401) |
| Stealth drift | compromised unit | bus drives ~300 m off the road | accepted up to 120 m, then L6 map-matching (422) |
| ETA poisoning | compromised unit | ETAs balloon | first (honest) report accepted, lies rejected by L5 (422) |

The two advanced attacks partly succeed even against the defense: a compromised
unit holding valid keys looks normal until its reports stop making physical
sense. The console shows this as it is, rather than hiding it. With the recorded TDX
feed it also shows the defense's cost: honest reports more than 120 m from the coarse
polyline are rejected (see [Phase 3](phase3-defense.md#working-with-a-live-sampled-feed)),
and those buses appear as "stale" or "missing". The default simulated feed has none.

## Running the CLI attack scripts against a lane

Each lane is also served as a normal transport server, so the scripts in
`attacks/` work against it and their traffic appears in the console as
「外部腳本」:

```bash
python attacks/spoof.py         --server http://127.0.0.1:8000/lanes/open
python attacks/stealth_drift.py --server http://127.0.0.1:8000/lanes/defended
```

## API

| Route | |
| --- | --- |
| `GET /lab/api/meta` | route geometry, layers, attack catalog |
| `GET /lab/api/state?since=N` | truth, every lane (buses, stops, metrics, layer counts), runs, events after id N |
| `POST /lab/api/attacks` | `{"kind": "teleport\|status\|flood\|replay\|drift\|poison", "target": "both\|open\|defended\|pico"}`; `both` means every lane |
| `POST /lab/api/reset` | clear everything and restart the replay |
| `/lanes/{open\|defended\|pico}/update`, `/api/board`, `/health` | each lane as a transport server |
