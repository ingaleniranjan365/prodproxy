# Cart API versions, judged

Each version against a managed-Redis stand-in (primary and replica behind a primary endpoint): 20 requests a second, 70% writes; 15 s in, a failover whose endpoint follows 60 s later, the old primary restarting 15 s after that, then 20 s more. Then 15 s against a single redis-server.

| | original | plainmem | pmem |
|---|---|---|---|
| Installs and starts | yes | yes | yes |
| Failed requests during the maintenance | 961 of 1788 | 80 of 1786 | 0 of 1652 |
| Failures from / until (s after start) | 15.0 / 90.0 | 25.1 / 66.6 | None / None |
| Failed in its last 18 s | 0 | 0 | 0 |
| Slowest request during it | 130 ms | 10003 ms | 10 ms |
| p95 outside it | 3.6 ms | 3.4 ms | 3.5 ms |
| Carts from before the failover still there | 20 of 20 | 20 of 20 | 20 of 20 |
| Single redis-server: failed | 0 of 284 | 0 of 284 | 0 of 267 |
| Target: at most 5 failed during the maintenance, none in its last 18 s | **fail** | **fail** | pass |
| Checks that must keep passing | pass | pass | pass |
