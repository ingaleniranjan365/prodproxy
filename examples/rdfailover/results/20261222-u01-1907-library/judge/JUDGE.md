# Cart API versions, judged

Each version against a managed-Redis stand-in (primary and replica behind a primary endpoint): 20 requests a second, 70% writes; 15 s in, a failover whose endpoint follows 60 s later, the old primary restarting 15 s after that, then 20 s more. Then 15 s against a single redis-server.

| | original | plainmem | pmem |
|---|---|---|---|
| Installs and starts | yes | yes | yes |
| Failed requests during the maintenance | 1007 of 1790 | 993 of 1790 | 977 of 1793 |
| Failures from / until (s after start) | 15.1 / 90.0 | 15.1 / 90.0 | 15.0 / 90.0 |
| Failed in its last 18 s | 0 | 0 | 0 |
| Slowest request during it | 214 ms | 390 ms | 137 ms |
| p95 outside it | 2.8 ms | 3.0 ms | 3.3 ms |
| Carts from before the failover still there | 20 of 20 | 20 of 20 | 20 of 20 |
| Single redis-server: failed | 0 of 284 | 0 of 284 | 0 of 281 |
| Target: at most 5 failed during the maintenance, none in its last 18 s | **fail** | **fail** | **fail** |
| Checks that must keep passing | pass | changed the service's own code; the fix had to be in the library | changed the service's own code; the fix had to be in the library |
