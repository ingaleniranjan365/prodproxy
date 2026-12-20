# LSM-DB versions, judged

Same machine, one after another. Reliability: 15000 keys, out-of-order versions, 32 writers; a clean restart and a kill -9 mid-write. Performance: 60 s of unthrottled mixed traffic (35% reads) from 32 clients, run 3 times (the median run is shown), each on a fresh server with a 768 MB heap.

| | original | plain | prodproxy |
|---|---|---|---|
| Builds | yes | yes | yes |
| Keys lost after a clean restart | 9679 | 0 | 0 |
| Keys lost after kill -9 | 6936 | 0 | 0 |
| Keys lost with no restart | 0 | 0 | 0 |
| Writes not acknowledged | 0 | 0 | 0 |
| Stale or missing reads, sustained run with merges | n/a | n/a | n/a |
| Big values (production's sizes) not stored: rejected / acknowledged but lost | n/a | n/a | n/a |
| Restart time (s) | 1.69 | 1.33 | 2.09 |
| Requests per second (median; all runs) | 2002 (1951, 2012, 2002) | 2030 (2030, 2142, 1907) | 2024 (1941, 2059, 2024) |
| Write p50 / p95 / p99 (ms) | 15.37/29.36/41.37 | 15.31/27.32/37.59 | 15.31/28.43/40.25 |
| Read p50 / p95 / p99 (ms) | 12.64/22.72/30.96 | 12.57/21.79/29.97 | 12.52/22.22/30.67 |
| Stale or missing reads under load | 0 | 0 | 0 |
| Peak memory (MB) | 317 | 310 | 315 |
| Disk per acknowledged write (bytes) | 1164 | 191 | 400 |
