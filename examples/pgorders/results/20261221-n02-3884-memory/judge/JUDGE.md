# Orders API versions, judged

Each version, each warehouse delay: a fresh database, 40 s of orders at 40 a second (30% to the three busiest SKUs), the inventory sync every 3 s. Fail fast: p99 at most 1500 ms, or 30% over the original's, whichever is higher.

| | original | plainmem | pmem |
|---|---|---|---|
| Warehouse 30 ms | 0 phantom, 0 failed of 1519, p99 38 ms | 0 phantom, 0 failed of 1507, p99 35 ms | 0 phantom, 0 failed of 1510, p99 40 ms |
| Warehouse 1250 ms | 31 phantom, 52 failed of 1145, p99 1006 ms | 0 phantom, 69 failed of 1295, p99 510 ms | 0 phantom, 72 failed of 1282, p99 518 ms |
| Warehouse 2500 ms | 41 phantom, 108 failed of 582, p99 1790 ms | 0 phantom, 168 failed of 977, p99 696 ms | 0 phantom, 166 failed of 970, p99 710 ms |
| Warehouse 4000 ms | 2 phantom, 148 failed of 353, p99 1968 ms | 0 phantom, 147 failed of 1082, p99 712 ms | 0 phantom, 149 failed of 1053, p99 649 ms |
| Target: no phantom orders | **fail** | pass | pass |
| Checks that must keep passing | pass | pass | pass |
