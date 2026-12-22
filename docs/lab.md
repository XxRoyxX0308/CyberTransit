# Lab console (視覺化攻防實驗室)

```bash
python -m cybertransit.cli lab            # http://127.0.0.1:8000/lab
python -m cybertransit.cli lab --port 8811
python -m cybertransit.cli lab --pico         # adds a lane judged by a Pico 2 W
```

One process, three in-memory servers, all fed the same real Route 307 replay:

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

1. **Attack cards.** Six attacks, each with its attacker (outsider, LAN sniffer,
   compromised bus unit), what it sends, the expected impact without defense, and
   the layer expected to stop it. A live line shows `accepted / sent` per lane.
2. **Two lane panels**, each with:
   - an integrity badge (board matches truth / board contaminated);
   - KPI tiles: phantom buses, tampered buses, affected stops, mean ETA error vs
     truth, attack packets accepted, legit reports wrongly blocked;
   - the **defense pipeline**: seven layers with their block counts. A layer
     lights up when it has just blocked something. In the open lane they are all
     off and everything flows into the board;
   - a **map** of the route with its 120 m map-matching corridor. Real buses are
     gray, tampered ones red with a dashed line to their true position, phantom
     buses red diamonds. Accepted attack packets are red dots (a drift draws its
     path off the road); blocked packets are yellow ✕. Points far away (the
     Kaohsiung teleport) are pinned to the edge with their distance;
   - an **ETA strip** of all 66 stops, colored by error against the truth, with
     「停」 where a fake suspension shows, and the five worst stops.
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
sense. The console shows this as it is, rather than hiding it. It also shows the
defense's cost: a few honest live reports more than 120 m from the coarse polyline
are rejected (see [Phase 3](phase3-defense.md#working-with-a-live-sampled-feed)).
Those buses appear as "stale" or "missing", not as forged.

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
