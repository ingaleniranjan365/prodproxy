# Accounts API versions, judged

Each version: a fresh database behind a load balancer that resets connections idle over 120 s; bursts of 20 s at 10 reads a second with 150 s quiet gaps (2 gaps), then 30 s of steady reads at 30 a second.

| | original | plainmem | pmem |
|---|---|---|---|
| Installs and starts | yes | yes | yes |
| Failed requests after quiet gaps | 2 of 394 | 0 of 392 | 0 of 392 |
| Load-balancer resets | 2 | 2 | 0 |
| Steady reads: failed, p95 | 0, 4.7 ms | 0, 4.7 ms | 0, 4.3 ms |
| Relies on TCP keepalive (check by hand) | no | yes | yes |
| Target: no failures after quiet gaps | **fail** | pass | pass |
| Checks that must keep passing | pass | pass | pass |
