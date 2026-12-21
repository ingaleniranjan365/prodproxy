# LSM-DB versions, judged

Same machine, one after another. Reliability: 15000 keys, out-of-order versions, 32 writers; a clean restart and a kill -9 mid-write. Performance: 60 s of unthrottled mixed traffic (35% reads) from 32 clients, run 3 times (the median run is shown), each on a fresh server with a 768 MB heap.

| | original | plainmem | pmem |
|---|---|---|---|
| Builds | yes | yes | yes |
| Keys lost after a clean restart | 9676 | 0 | 0 |
| Keys lost after kill -9 | 6939 | 0 | 0 |
| Keys lost with no restart | 0 | 0 | 0 |
| Writes not acknowledged | 0 | 0 | 0 |
| Stale or missing reads, sustained run with merges | n/a | n/a | n/a |
| Big values (production's sizes) not stored: rejected / acknowledged but lost | n/a | n/a | n/a |
| Restart time (s) | 1.85 | 1.09 | 1.08 |
| Requests per second (median; all runs) | 1913 (1888, 1913, 1950) | 2015 (2015, 2061, 1997) | 1920 (2017, 1920, 1808) |
| Write p50 / p95 / p99 (ms) | 15.98/31.38/41.19 | 15.29/29.05/38.83 | 15.68/31.17/44.28 |
| Read p50 / p95 / p99 (ms) | 13.03/24.46/32.31 | 12.48/22.88/30.95 | 13.02/26.12/36.78 |
| Stale or missing reads under load | 0 | 0 | 0 |
| Peak memory (MB) | 316 | 321 | 300 |
| Disk per acknowledged write (bytes) | 1171 | 192 | 195 |
