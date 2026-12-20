# LSM-DB versions, judged

Same machine, one after another. Reliability: 15000 keys, out-of-order versions, 32 writers; a clean restart and a kill -9 mid-write. Performance: 60 s of unthrottled mixed traffic (35% reads) from 32 clients, run 3 times (the median run is shown), each on a fresh server with a 768 MB heap.

| | original | plain | prodproxy |
|---|---|---|---|
| Builds | yes | yes | yes |
| Keys lost after a clean restart | 9678 | 2135 | 0 |
| Keys lost after kill -9 | 6940 | 1109 | 0 |
| Keys lost with no restart | 0 | 0 | 0 |
| Writes not acknowledged | 0 | 0 | 0 |
| Stale or missing reads, sustained run with merges | n/a | n/a | n/a |
| Big values (1.5-4.5 KB) not stored: rejected / acknowledged but lost | 0 / 90 of 90 (small values lost: 0) | 0 / 0 of 90 (small values lost: 0) | 0 / 0 of 90 (small values lost: 0) |
| Restart time (s) | 2.65 | 1.86 | 1.86 |
| Requests per second (median; all runs) | 1133 (1146, 1133, 996) | 1533 (1525, 1538, 1533) | 1617 (1659, 1617, 1611) |
| Write p50 / p95 / p99 (ms) | 27.96/51.07/63.63 | 20.68/34.96/43.67 | 19.58/33.44/41.98 |
| Read p50 / p95 / p99 (ms) | 21.68/40.4/51.04 | 17.14/29.52/37.76 | 16.21/27.92/35.86 |
| Stale or missing reads under load | 0 | 0 | 0 |
| Peak memory (MB) | 315 | 298 | 312 |
| Disk per acknowledged write (bytes) | 1217 | 1207 | 230 |
