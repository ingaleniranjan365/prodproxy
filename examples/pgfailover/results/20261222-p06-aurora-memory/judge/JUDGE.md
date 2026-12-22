# Orders API versions, judged

Each version against a managed-PostgreSQL stand-in (a writer and a streaming reader behind a cluster endpoint): 20 requests a second, half of them writes; 20 s in, a failover whose endpoint follows 40 s later, then 30 s more. Then 15 s against a single PostgreSQL.

| | original | plainmem | pmem |
|---|---|---|---|
| Installs and starts | yes | yes | yes |
| Failed requests from the failover on | 675 of 1330 | 292 of 1320 | 0 of 1316 |
| Failures from / until (s after the failover started) | 0.0 / 70.0 | 10.1 / 40.3 | None / None |
| Failed later than 15 s after it | 518 | 247 | 0 |
| Failed in the last 20 s | 191 | 0 | 0 |
| Slowest request from the failover on | 34 ms | 10003 ms | 1297 ms |
| p95 outside the failover | 4.3 ms | 4.4 ms | 4.5 ms |
| Orders from before the failover still there | 20 of 20 | 20 of 20 | 20 of 20 |
| Orders answered OK / stored once with their event | 204 / 204 | 579 / 579 | 862 / 862 |
| Single PostgreSQL: failed | 0 of 286 | 0 of 283 | 0 of 282 |
| Target: none failed later than 15 s after the failover, none in the last 20 s | **fail** | **fail** | pass |
| Checks that must keep passing | pass | pass | pass |
