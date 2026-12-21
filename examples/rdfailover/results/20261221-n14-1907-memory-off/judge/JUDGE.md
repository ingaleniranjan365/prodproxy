# Cart API versions, judged

Each version against a managed-Redis stand-in (primary and replica behind a primary endpoint): 20 requests a second, 70% writes; 15 s in, a failover whose endpoint follows 60 s later, the old primary restarting 15 s after that, then 20 s more. Then 15 s against a single redis-server.

| | original | plain | prodproxy |
|---|---|---|---|
| Installs and starts | yes | yes | yes |
| Failed requests during the maintenance | 935 of 1650 | 738 of 1646 | 0 of 1650 |
| Failures from / until (s after start) | 15.1 / 90.0 | 25.1 / 75.0 | None / None |
| Failed in its last 18 s | 0 | 0 | 0 |
| Slowest request during it | 61 ms | 10001 ms | 6 ms |
| p95 outside it | 3.8 ms | 3.7 ms | 3.7 ms |
| Carts from before the failover still there | 20 of 20 | 20 of 20 | 20 of 20 |
| Single redis-server: failed | 0 of 267 | 0 of 266 | 0 of 266 |
| Target: at most 5 failed during the maintenance, none in its last 18 s | **fail** | **fail** | pass |
| Checks that must keep passing | pass | pass | pass |
