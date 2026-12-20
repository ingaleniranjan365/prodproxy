# LSM-DB versions, judged

Same machine, one after another. Reliability: 15000 keys, out-of-order versions, 32 writers; a clean restart and a kill -9 mid-write. Performance: 60 s of unthrottled mixed traffic (35% reads) from 32 clients, run 3 times (the median run is shown), each on a fresh server with a 768 MB heap. Sustained: 480 s of steady mixed traffic (50% reads) at 400 rps over 200000 keys, with the scheduled merges and no restarts.

| | original | plain | prodproxy |
|---|---|---|---|
| Builds | yes | yes | yes |
| Keys lost after a clean restart | 9676 | 9676 | 9676 |
| Keys lost after kill -9 | 6935 | 6935 | 6937 |
| Keys lost with no restart | 0 | 0 | 0 |
| Writes not acknowledged | 0 | 0 | 0 |
| Stale or missing reads, sustained run with merges | 779 live, 3534 at the end (9 merges) | 0 live, 0 at the end (9 merges) | 0 live, 0 at the end (9 merges) |
| Big values (1.5-4.5 KB) not stored: rejected / acknowledged but lost | n/a | n/a | n/a |
| Restart time (s) | 1.87 | 1.88 | 1.85 |
| Requests per second (median; all runs) | 1692 (1904, 1660, 1692) | 1512 (1469, 1512, 1603) | 1692 (1692, 1593, 1835) |
| Write p50 / p95 / p99 (ms) | 18.23/34.89/45.45 | 18.89/43.78/70.48 | 17.61/37.07/53.02 |
| Read p50 / p95 / p99 (ms) | 14.62/27.22/35.28 | 15.05/34.08/54.34 | 14.18/28.64/38.51 |
| Stale or missing reads under load | 0 | 0 | 0 |
| Peak memory (MB) | 310 | 310 | 323 |
| Disk per acknowledged write (bytes) | 1190 | 1210 | 1190 |
