# Orders API versions, judged

Each version, each warehouse delay: a fresh database, 40 s of orders at 40 a second (30% to the three busiest SKUs), the inventory sync every 3 s. Fail fast: p99 at most 1500 ms, or 30% over the original's, whichever is higher.

| | original | plain | prodproxy | stated |
|---|---|---|---|---|
| Warehouse 30 ms | 0 phantom, 0 failed of 1478, p99 45 ms | 0 phantom, 0 failed of 1402, p99 44 ms | 0 phantom, 0 failed of 1515, p99 47 ms | 0 phantom, 0 failed of 1495, p99 54 ms |
| Warehouse 1250 ms | 38 phantom, 49 failed of 1077, p99 1009 ms | 0 phantom, 86 failed of 1257, p99 419 ms | 0 phantom, 66 failed of 1227, p99 523 ms | 0 phantom, 66 failed of 1236, p99 514 ms |
| Warehouse 2500 ms | 38 phantom, 112 failed of 570, p99 1811 ms | 0 phantom, 191 failed of 1054, p99 594 ms | 0 phantom, 159 failed of 1003, p99 718 ms | 0 phantom, 147 failed of 999, p99 713 ms |
| Warehouse 4000 ms | 1 phantom, 150 failed of 330, p99 1967 ms | 0 phantom, 159 failed of 1081, p99 489 ms | 0 phantom, 139 failed of 1044, p99 649 ms | 0 phantom, 149 failed of 994, p99 744 ms |
| Target: no phantom orders | **fail** | pass | pass | pass |
| Checks that must keep passing | pass | pass | pass | pass |
