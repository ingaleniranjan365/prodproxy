# Orders run q010 (21 Dec 2026): node-postgres #3884, with a "stated facts" arm

The same case as [run 8](../20261220-run8-phantom/README.md), memory off, with a third arm: prodproxy without
production's signals, where the developer's knowledge of production is stated in the answers file instead of read
from production.

| | plain | prodproxy | prodproxy, stated facts only |
|---|---|---|---|
| Time, cost | 7 min, $0.86 | **5 min**, **$0.61** | 14 min, $1.44 |
| Lines changed in the service | +357 / -4 | **+51 / -23** | +335 / -24 |
| Phantom orders with a slow warehouse (original 38, 38, 1) | 0 | 0 | 0 |
| Verdict | fixed | fixed | fixed |

All three fixed it; the trigger (a slow warehouse API) can be read from the code, so this case doesn't separate the
arms on the verdict. prodproxy with production's signals was the fastest and cheapest, with the smallest change. With
stated facts only, prodproxy took twice as long and cost the most.
