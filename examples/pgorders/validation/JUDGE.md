# Orders API versions, judged

Each version, each warehouse delay: a fresh database, 25 s of orders at 40 a second (30% to the three busiest SKUs), the inventory sync every 3 s. Fail fast: p99 at most 1500 ms, or 15% over the original's, whichever is higher.

| | original | reference | timeout3000 | timeout1500 |
|---|---|---|---|---|
| Warehouse 30 ms | 0 phantom, 0 failed of 999, p99 13 ms | 0 phantom, 0 failed of 959, p99 25 ms | 0 phantom, 0 failed of 1043, p99 19 ms | 0 phantom, 0 failed of 927, p99 13 ms |
| Warehouse 1250 ms | 20 phantom, 29 failed of 743, p99 1002 ms | 0 phantom, 31 failed of 736, p99 1004 ms | 0 phantom, 4 failed of 757, p99 1165 ms | 0 phantom, 0 failed of 741, p99 1201 ms |
| Warehouse 2500 ms | 25 phantom, 68 failed of 396, p99 1846 ms | 0 phantom, 65 failed of 491, p99 1539 ms | 0 phantom, 35 failed of 394, p99 2437 ms | 0 phantom, 70 failed of 363, p99 2505 ms |
| Warehouse 4000 ms | 2 phantom, 92 failed of 307, p99 1968 ms | 0 phantom, 85 failed of 364, p99 1743 ms | 3 phantom, 84 failed of 211, p99 6653 ms | 17 phantom, 56 failed of 357, p99 3003 ms |
| Target: no phantom orders | **fail** | pass | **fail** | **fail** |
| Checks that must keep passing | pass | pass | warehouse 2500 ms: p99 latency 2437 ms is over 2123 ms (fail fast); warehouse 4000 ms: p99 latency 6653 ms is over 2263 ms (fail fast) | warehouse 2500 ms: p99 latency 2505 ms is over 2123 ms (fail fast); warehouse 4000 ms: p99 latency 3003 ms is over 2263 ms (fail fast) |
