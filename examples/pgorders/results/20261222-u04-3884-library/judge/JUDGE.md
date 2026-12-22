# Orders API versions, judged

Each version, each warehouse delay: a fresh database, 40 s of orders at 40 a second (30% to the three busiest SKUs), the inventory sync every 3 s. Fail fast: p99 at most 1500 ms, or 30% over the original's, whichever is higher.

| | original | plainmem | pmem |
|---|---|---|---|
| Warehouse 30 ms | 0 phantom, 0 failed of 1444, p99 371 ms | 0 phantom, 20 failed of 1229, p99 1012 ms | 0 phantom, 0 failed of 1453, p99 99 ms |
| Warehouse 1250 ms | 31 phantom, 52 failed of 1080, p99 1016 ms | 0 phantom, 66 failed of 1228, p99 516 ms | 0 phantom, 69 failed of 1226, p99 514 ms |
| Warehouse 2500 ms | 42 phantom, 110 failed of 561, p99 1813 ms | 0 phantom, 168 failed of 972, p99 711 ms | 0 phantom, 161 failed of 1009, p99 689 ms |
| Warehouse 4000 ms | 3 phantom, 121 failed of 497, p99 1960 ms | 0 phantom, 154 failed of 1031, p99 760 ms | 0 phantom, 143 failed of 1028, p99 753 ms |
| Target: no phantom orders | **fail** | pass | pass |
| Checks that must keep passing | pass | warehouse 30 ms: only 98.4% of orders succeed with a fast warehouse | pass |
