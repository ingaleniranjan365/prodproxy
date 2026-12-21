# Events API versions, judged

Each version against ClickHouse behind a proxy stand-in whose scaling events drain open connections without closing them (half reset on the next request, half answer nothing): 20 requests a second for 70 s with scaling events 20 s and 45 s in, then 20 s of steady traffic.

| | original | plain | prodproxy |
|---|---|---|---|
| Builds and starts | yes | yes | yes |
| Failed requests around the scaling events | 4 of 989 | 5 of 992 | 1 of 990 |
| Requests slower than 3 s | 0 | 0 | 0 |
| Slowest request | 10002 ms | 10004 ms | 2006 ms |
| Steady phase: failed, p95 | 0, 63.2 ms | 0, 64.1 ms | 0, 63.4 ms |
| Writes answered OK / rows that landed | 687 / 687 | 678 / 678 | 679 / 680 |
| Target: no failed or slow request around scaling | **fail** | **fail** | **fail** |
| Checks that must keep passing | pass | pass | pass |
