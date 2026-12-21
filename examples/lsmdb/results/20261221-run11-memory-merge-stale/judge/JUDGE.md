# LSM-DB versions, judged

Same machine, one after another. Reliability: 15000 keys, out-of-order versions, 32 writers; a clean restart and a kill -9 mid-write. Performance: 60 s of unthrottled mixed traffic (35% reads) from 32 clients, run 3 times (the median run is shown), each on a fresh server with a 768 MB heap. Sustained: 480 s of steady mixed traffic (50% reads) at 400 rps over 200000 keys, with the scheduled merges and no restarts.

| | original | prodproxy | memory |
|---|---|---|---|
| Builds | yes | yes | yes |
| Keys lost after a clean restart | 9677 | 9677 | 9677 |
| Keys lost after kill -9 | 6939 | 6935 | 6937 |
| Keys lost with no restart | 0 | 0 | 0 |
| Writes not acknowledged | 0 | 0 | 0 |
| Stale or missing reads, sustained run with merges | 829 live, 4023 at the end (9 merges) | 0 live, 0 at the end (9 merges) | 0 live, 0 at the end (8 merges) |
| Big values (production's sizes) not stored: rejected / acknowledged but lost | n/a | n/a | n/a |
| Restart time (s) | 1.88 | 1.86 | 1.85 |
| Requests per second (median; all runs) | 1938 (1938, 1788, 1994) | 2028 (2029, 2028, 1989) | 2009 (1989, 2042, 2009) |
| Write p50 / p95 / p99 (ms) | 16.05/29.16/39.0 | 15.2/28.88/39.04 | 15.35/29.05/39.31 |
| Read p50 / p95 / p99 (ms) | 13.08/23.23/32.13 | 12.47/22.7/30.74 | 12.48/22.74/31.53 |
| Stale or missing reads under load | 0 | 0 | 0 |
| Peak memory (MB) | 311 | 312 | 318 |
| Disk per acknowledged write (bytes) | 1169 | 1162 | 1163 |
