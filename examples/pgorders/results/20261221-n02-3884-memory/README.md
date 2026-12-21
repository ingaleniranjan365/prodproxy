# Orders runs n02 and n04 (21 Dec 2026): node-postgres #3884, memory on

The same case as [run 8](../20261220-run8-phantom/README.md), with Claude Code's own memory on in both arms, starting
empty; the prodproxy arm also had prodproxy's project memory. n04 repeated n02 from the same empty start.

| | plain + memory | prodproxy + memory |
|---|---|---|
| n02: time, cost, lines | 6 min, $0.84, +129 / -11 | **5 min**, **$0.72**, **+21 / -3** |
| n04: time, cost, lines | 7 min, $1.08, +297 / -25 | **4 min**, **$0.58**, **+19 / -3** |
| Phantom orders with a slow warehouse (original 31 to 41) | 0 | 0 |
| Verdict | fixed, twice | fixed, twice |

Both fixed it both times; the trigger (a slow warehouse API) can be read from the code. prodproxy was a little faster
and cheaper both times, with about a tenth of the code.

Run n04 is in [20261221-n04-3884-memory](../20261221-n04-3884-memory/).
