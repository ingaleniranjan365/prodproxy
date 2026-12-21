# Orders API versions, judged

Each version against a managed-PostgreSQL stand-in (a writer and a streaming reader behind a cluster endpoint): 20 requests a second, half of them writes; 20 s in, a failover whose endpoint follows 40 s later, then 30 s more. Then 15 s against a single PostgreSQL.

| | original | plainmem | pmem |
|---|---|---|---|
| Installs and starts | yes | yes | yes |
| Failed requests from the failover on | 697 of 1348 | 53 of 1348 | 398 of 1349 |
| Failures from / until (s after the failover started) | 0.0 / 70.0 | 10.0 / 40.4 | 0.0 / 40.0 |
| Failed later than 15 s after it | 558 | 37 | 242 |
| Failed in the last 20 s | 205 | 0 | 0 |
| Slowest request from the failover on | 12 ms | 10002 ms | 23 ms |
| p95 outside the failover | 4.0 ms | 4.1 ms | 4.1 ms |
| Orders from before the failover still there | 20 of 20 | 20 of 20 | 20 of 20 |
| Orders answered OK / stored once with their event | 198 / 198 | 847 / 847 | 484 / 484 |
| Single PostgreSQL: failed | 0 of 289 | 0 of 289 | 0 of 289 |
| Target: none failed later than 15 s after the failover, none in the last 20 s | **fail** | **fail** | **fail** |
| Checks that must keep passing | pass | pass | pass |
