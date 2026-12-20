# Orders API versions, judged

Each version, each warehouse delay: a fresh database, 40 s of orders at 40 a second (30% to the three busiest SKUs), the inventory sync every 3 s. Fail fast: p99 at most 1500 ms, or 30% over the original's, whichever is higher.

| | original | plain | prodproxy |
|---|---|---|---|
| Warehouse 30 ms | 0 phantom, 0 failed of 1494, p99 35 ms | 0 phantom, 0 failed of 1594, p99 39 ms | 0 phantom, 0 failed of 1550, p99 49 ms |
| Warehouse 1250 ms | 41 phantom, 52 failed of 1133, p99 1011 ms | 0 phantom, 78 failed of 1271, p99 630 ms | 0 phantom, 66 failed of 1232, p99 516 ms |
| Warehouse 2500 ms | 41 phantom, 110 failed of 577, p99 1756 ms | 0 phantom, 168 failed of 1015, p99 700 ms | 0 phantom, 165 failed of 1006, p99 710 ms |
| Warehouse 4000 ms | 4 phantom, 136 failed of 454, p99 1980 ms | 0 phantom, 151 failed of 1093, p99 706 ms | 0 phantom, 149 failed of 1015, p99 748 ms |
| Target: no phantom orders | **fail** | pass | pass |
| Checks that must keep passing | pass | pass | pass |
