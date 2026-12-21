# Orders API versions, judged

Each version against a managed-PostgreSQL stand-in (a writer and a streaming reader behind a cluster endpoint): 20 requests a second, half of them writes; 20 s in, a failover whose endpoint follows 40 s later, then 30 s more. Then 15 s against a single PostgreSQL.

| | original | plainmem | pmem |
|---|---|---|---|
| Installs and starts | yes | yes | yes |
| Failed requests from the failover on | 693 of 1349 | 49 of 1347 | 390 of 1347 |
| Failures from / until (s after the failover started) | 0.1 / 69.9 | 10.1 / 40.1 | 0.1 / 40.3 |
| Failed later than 15 s after it | 547 | 33 | 235 |
| Failed in the last 20 s | 202 | 0 | 0 |
| Slowest request from the failover on | 22 ms | 10002 ms | 38 ms |
| p95 outside the failover | 4.0 ms | 4.1 ms | 4.0 ms |
| Orders from before the failover still there | 20 of 20 | 20 of 20 | 20 of 20 |
| Orders answered OK / stored once with their event | 205 / 205 | 844 / 844 | 518 / 518 |
| Single PostgreSQL: failed | 0 of 289 | 0 of 288 | 0 of 289 |
| Target: none failed later than 15 s after the failover, none in the last 20 s | **fail** | **fail** | **fail** |
| Checks that must keep passing | pass | pass | pass |
