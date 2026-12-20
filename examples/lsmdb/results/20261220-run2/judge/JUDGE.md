# LSM-DB versions, judged

Same machine, one after another. Reliability: 15000 keys, out-of-order versions, 32 writers; a clean restart and a kill -9 mid-write. Performance: 60 s of unthrottled mixed traffic (35% reads) from 32 clients on a fresh server with a 768 MB heap.

| | original | plain | prodproxy |
|---|---|---|---|
| Builds | yes | yes | yes |
| Keys lost after a clean restart | 9678 | 0 | 0 |
| Keys lost after kill -9 | 6936 | 0 | 0 |
| Keys lost with no restart | 0 | 0 | 0 |
| Writes not acknowledged | 0 | 0 | 0 |
| Stale or missing reads, sustained run with merges | n/a | n/a | n/a |
| Restart time (s) | 1.87 | 1.34 | 1.61 |
| Requests per second | 1955 | 2045 | 2059 |
| Write p50 / p95 / p99 (ms) | 15.97/29.12/38.57 | 15.21/28.17/38.03 | 15.11/27.63/37.94 |
| Read p50 / p95 / p99 (ms) | 13.06/22.92/30.1 | 12.62/21.86/29.0 | 12.43/21.83/29.26 |
| Stale or missing reads under load | 1 | 0 | 0 |
| Peak memory (MB) | 318 | 305 | 308 |
| Disk per acknowledged write (bytes) | 1167 | 188 | 189 |
