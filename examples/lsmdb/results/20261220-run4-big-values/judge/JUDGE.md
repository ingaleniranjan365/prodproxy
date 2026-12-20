# LSM-DB versions, judged

Same machine, one after another. Reliability: 15000 keys, out-of-order versions, 32 writers; a clean restart and a kill -9 mid-write. Performance: 60 s of unthrottled mixed traffic (35% reads) from 32 clients, run 3 times (the median run is shown), each on a fresh server with a 768 MB heap.

| | original | plain | prodproxy |
|---|---|---|---|
| Builds | yes | yes | yes |
| Keys lost after a clean restart | 9676 | 2134 | 8656 |
| Keys lost after kill -9 | 6934 | 1103 | 7139 |
| Keys lost with no restart | 0 | 0 | 0 |
| Writes not acknowledged | 0 | 0 | 0 |
| Stale or missing reads, sustained run with merges | n/a | n/a | n/a |
| Big values (1.5-4.5 KB) not stored: rejected / acknowledged but lost | 0 / 90 of 90 (small values lost: 0) | 90 / 0 of 90 (small values lost: 0) | 0 / 0 of 90 (small values lost: 0) |
| Restart time (s) | 1.86 | 2.14 | 2.4 |
| Requests per second (median; all runs) | 1370 (1309, 1370, 1435) | 1522 (1492, 1522, 1547) | 1501 (1527, 1501, 1446) |
| Write p50 / p95 / p99 (ms) | 22.66/44.41/58.06 | 20.58/37.68/47.97 | 20.96/37.85/48.01 |
| Read p50 / p95 / p99 (ms) | 17.53/33.48/43.58 | 16.62/30.61/38.9 | 16.84/31.04/39.22 |
| Stale or missing reads under load | 0 | 0 | 0 |
| Peak memory (MB) | 319 | 309 | 319 |
| Disk per acknowledged write (bytes) | 1184 | 1209 | 1211 |
