# Orders API versions, judged

Each version, each warehouse delay: a fresh database, 40 s of orders at 40 a second (30% to the three busiest SKUs), the inventory sync every 3 s. Fail fast: p99 at most 1500 ms, or 30% over the original's, whichever is higher.

| | original | plainmem | pmem |
|---|---|---|---|
| Warehouse 30 ms | 0 phantom, 0 failed of 1486, p99 44 ms | 0 phantom, 0 failed of 1484, p99 59 ms | 0 phantom, 0 failed of 1472, p99 46 ms |
| Warehouse 1250 ms | 37 phantom, 51 failed of 1140, p99 1010 ms | 0 phantom, 89 failed of 1274, p99 442 ms | 0 phantom, 73 failed of 1287, p99 522 ms |
| Warehouse 2500 ms | 40 phantom, 103 failed of 640, p99 1861 ms | 0 phantom, 199 failed of 1052, p99 548 ms | 0 phantom, 162 failed of 978, p99 695 ms |
| Warehouse 4000 ms | 4 phantom, 155 failed of 289, p99 1956 ms | 0 phantom, 171 failed of 1169, p99 507 ms | 0 phantom, 146 failed of 1060, p99 689 ms |
| Target: no phantom orders | **fail** | pass | pass |
| Checks that must keep passing | pass | pass | pass |
