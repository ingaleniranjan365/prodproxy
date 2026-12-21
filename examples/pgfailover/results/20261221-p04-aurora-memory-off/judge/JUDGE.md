# Orders API versions, judged

Each version against a managed-PostgreSQL stand-in (a writer and a streaming reader behind a cluster endpoint): 20 requests a second, half of them writes; 20 s in, a failover whose endpoint follows 40 s later, then 30 s more. Then 15 s against a single PostgreSQL.

| | original | plain | prodproxy |
|---|---|---|---|
| Installs and starts | yes | yes | yes |
| Failed requests from the failover on | 693 of 1342 | 86 of 1338 | 379 of 1340 |
| Failures from / until (s after the failover started) | 0.1 / 69.9 | 0.0 / 39.8 | 0.8 / 40.0 |
| Failed later than 15 s after it | 541 | 64 | 250 |
| Failed in the last 20 s | 189 | 0 | 0 |
| Slowest request from the failover on | 25 ms | 7694 ms | 777 ms |
| p95 outside the failover | 4.1 ms | 4.0 ms | 4.1 ms |
| Orders from before the failover still there | 20 of 20 | 20 of 20 | 20 of 20 |
| Orders answered OK / stored once with their event | 209 / 209 | 783 / 783 | 489 / 489 |
| Single PostgreSQL: failed | 0 of 287 | 0 of 288 | 0 of 287 |
| Target: none failed later than 15 s after the failover, none in the last 20 s | **fail** | **fail** | **fail** |
| Checks that must keep passing | pass | pass | pass |
