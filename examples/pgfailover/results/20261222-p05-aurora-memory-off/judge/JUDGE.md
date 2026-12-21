# Orders API versions, judged

Each version against a managed-PostgreSQL stand-in (a writer and a streaming reader behind a cluster endpoint): 20 requests a second, half of them writes; 20 s in, a failover whose endpoint follows 40 s later, then 30 s more. Then 15 s against a single PostgreSQL.

| | original | plain | prodproxy |
|---|---|---|---|
| Installs and starts | yes | yes | yes |
| Failed requests from the failover on | 655 of 1338 | 53 of 1337 | 409 of 1339 |
| Failures from / until (s after the failover started) | 0.1 / 70.0 | 10.0 / 40.3 | 0.0 / 40.1 |
| Failed later than 15 s after it | 507 | 37 | 260 |
| Failed in the last 20 s | 179 | 0 | 0 |
| Slowest request from the failover on | 38 ms | 10002 ms | 36 ms |
| p95 outside the failover | 4.0 ms | 4.0 ms | 4.0 ms |
| Orders from before the failover still there | 20 of 20 | 20 of 20 | 20 of 20 |
| Orders answered OK / stored once with their event | 216 / 216 | 837 / 837 | 492 / 492 |
| Single PostgreSQL: failed | 0 of 287 | 0 of 287 | 0 of 287 |
| Target: none failed later than 15 s after the failover, none in the last 20 s | **fail** | **fail** | **fail** |
| Checks that must keep passing | pass | pass | pass |
