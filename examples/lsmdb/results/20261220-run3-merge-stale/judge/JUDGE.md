# LSM-DB versions, judged

Same machine, one after another. Reliability: 15000 keys, out-of-order versions, 32 writers; a clean restart and a kill -9 mid-write. Performance: 60 s of unthrottled mixed traffic (35% reads) from 32 clients on a fresh server with a 768 MB heap. Sustained: 480 s of steady mixed traffic (50% reads) at 400 rps over 200000 keys, with the scheduled merges and no restarts.

| | original | plain | prodproxy |
|---|---|---|---|
| Builds | yes | yes | yes |
| Keys lost after a clean restart | 9677 | 9677 | 9678 |
| Keys lost after kill -9 | 6940 | 6938 | 6937 |
| Keys lost with no restart | 0 | 0 | 0 |
| Writes not acknowledged | 0 | 0 | 0 |
| Stale or missing reads, sustained run with merges | 807 live, 3536 at the end (9 merges) | 0 live, 0 at the end (9 merges) | 0 live, 0 at the end (8 merges) |
| Restart time (s) | 2.14 | 1.88 | 1.84 |
| Requests per second | 1446 | 2018 | 1611 |
| Write p50 / p95 / p99 (ms) | 21.54/39.39/51.09 | 15.03/27.71/39.34 | 18.34/35.54/49.5 |
| Read p50 / p95 / p99 (ms) | 17.53/31.85/41.27 | 12.35/21.88/30.12 | 14.91/28.44/38.4 |
| Stale or missing reads under load | 0 | 0 | 0 |
| Peak memory (MB) | 316 | 310 | 320 |
| Disk per acknowledged write (bytes) | 1218 | 1163 | 1198 |
