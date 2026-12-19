# LSM-DB versions, judged

Same machine, one after another. Reliability: 15000 keys, out-of-order versions, 32 writers; a clean restart and a kill -9 mid-write. Performance: 60 s of unthrottled mixed traffic (35% reads) from 32 clients on a fresh server with a 768 MB heap.

| | original | plain | prodproxy |
|---|---|---|---|
| Builds | yes | yes | yes |
| Keys lost after a clean restart | 9676 | 0 | 0 |
| Keys lost after kill -9 | 6935 | 0 | 0 |
| Keys lost with no restart | 0 | 0 | 0 |
| Writes not acknowledged | 0 | 0 | 0 |
| Restart time (s) | 1.59 | 1.34 | 1.34 |
| Requests per second | 2104 | 1285 | 2104 |
| Write p50 / p95 / p99 (ms) | 14.58/28.58/38.62 | 23.73/47.02/63.51 | 14.52/28.41/40.48 |
| Read p50 / p95 / p99 (ms) | 11.83/22.04/29.38 | 18.72/36.91/50.12 | 11.84/22.43/31.82 |
| Stale or missing reads under load | 0 | 0 | 0 |
| Peak memory (MB) | 329 | 314 | 307 |
| Disk per acknowledged write (bytes) | 1187 | 271 | 186 |
