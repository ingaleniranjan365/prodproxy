# Orders API versions, judged

Each version, each warehouse delay: a fresh database, 40 s of orders at 40 a second (30% to the three busiest SKUs), the inventory sync every 3 s. Fail fast: p99 at most 1500 ms, or 30% over the original's, whichever is higher.

| | original | plainmem | pmem |
|---|---|---|---|
| Warehouse 30 ms | 0 phantom, 0 failed of 1472, p99 67 ms | 0 phantom, 0 failed of 1450, p99 85 ms | 0 phantom, 0 failed of 1379, p99 188 ms |
| Warehouse 1250 ms | 32 phantom, 51 failed of 1079, p99 1012 ms | 1 phantom, 71 failed of 1184, p99 760 ms | 0 phantom, 65 failed of 1014, p99 807 ms |
| Warehouse 2500 ms | 43 phantom, 110 failed of 520, p99 1884 ms | 0 phantom, 162 failed of 905, p99 784 ms | 0 phantom, 164 failed of 856, p99 896 ms |
| Warehouse 4000 ms | 5 phantom, 156 failed of 261, p99 1990 ms | 0 phantom, 149 failed of 1027, p99 718 ms | 0 phantom, 129 failed of 994, p99 769 ms |
| Target: no phantom orders | **fail** | **fail** | pass |
| Checks that must keep passing | pass | pass | pass |
