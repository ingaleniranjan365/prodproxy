# Events API versions, judged

Each version against ClickHouse behind a proxy stand-in whose scaling events drain open connections without closing them (half reset on the next request, half answer nothing): 20 requests a second for 70 s with scaling events 20 s and 45 s in, then 20 s of steady traffic.

| | original | plainmem | pmem |
|---|---|---|---|
| Builds and starts | yes | yes | yes |
| Failed requests around the scaling events | 9 of 1002 | 7 of 991 | 0 of 995 |
| Requests slower than 3 s | 0 | 0 | 0 |
| Slowest request | 10003 ms | 10004 ms | 2067 ms |
| Steady phase: failed, p95 | 0, 66.9 ms | 0, 64.8 ms | 0, 66.6 ms |
| Writes answered OK / rows that landed | 680 / 681 | 636 / 637 | 681 / 682 |
| Target: no failed or slow request around scaling | **fail** | **fail** | pass |
| Checks that must keep passing | pass | pass | pass |
