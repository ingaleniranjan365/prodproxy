# Orders API versions, judged

Each version against a managed-PostgreSQL stand-in (a writer and a streaming reader behind a cluster endpoint): 20 requests a second, half of them writes; 20 s in, a failover whose endpoint follows 40 s later, then 30 s more. Then 15 s against a single PostgreSQL.

| | original | plainmem | pmem |
|---|---|---|---|
| Installs and starts | yes | yes | yes |
| Failed requests from the failover on | 664 of 1313 | 1313 of 1313 | 0 of 1313 |
| Failures from / until (s after the failover started) | 0.0 / 70.0 | 0.0 / 70.0 | None / None |
| Failed later than 15 s after it | 511 | 1032 | 0 |
| Failed in the last 20 s | 175 | 377 | 0 |
| Slowest request from the failover on | 40 ms | 18 ms | 1591 ms |
| p95 outside the failover | 4.8 ms | 4.6 ms | 6.6 ms |
| Orders from before the failover still there | 20 of 20 | 0 of 20 | 20 of 20 |
| Orders answered OK / stored once with their event | 200 / 200 | 183 / 183 | 876 / 876 |
| Single PostgreSQL: failed | 0 of 281 | 0 of 284 | 0 of 283 |
| Target: none failed later than 15 s after the failover, none in the last 20 s | **fail** | **fail** | pass |
| Checks that must keep passing | pass | only 0 of 20 orders written before the failover could be read after it | pass |
