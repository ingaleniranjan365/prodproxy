# Cart API versions, judged

Each version against a managed-Redis stand-in (primary and replica behind a primary endpoint): 20 requests a second, 70% writes; 15 s in, a failover whose endpoint follows 60 s later, the old primary restarting 15 s after that, then 20 s more. Then 15 s against a single redis-server.

| | original | plainmem | pmem |
|---|---|---|---|
| Installs and starts | yes | yes | yes |
| Failed requests during the maintenance | 938 of 1655 | 925 of 1652 | 0 of 1655 |
| Failures from / until (s after start) | 15.1 / 90.0 | 25.1 / 78.2 | None / None |
| Failed in its last 18 s | 0 | 0 | 0 |
| Slowest request during it | 148 ms | 10003 ms | 11 ms |
| p95 outside it | 3.7 ms | 3.5 ms | 3.2 ms |
| Carts from before the failover still there | 20 of 20 | 20 of 20 | 20 of 20 |
| Single redis-server: failed | 0 of 267 | 0 of 268 | 0 of 266 |
| Target: at most 5 failed during the maintenance, none in its last 18 s | **fail** | **fail** | pass |
| Checks that must keep passing | pass | pass | pass |
