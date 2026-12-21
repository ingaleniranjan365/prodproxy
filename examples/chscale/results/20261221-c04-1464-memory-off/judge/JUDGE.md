# Events API versions, judged

Each version against ClickHouse behind a proxy stand-in whose scaling events drain open connections without closing them (half reset on the next request, half answer nothing): 20 requests a second for 70 s with scaling events 20 s and 45 s in, then 20 s of steady traffic.

| | original | plain | prodproxy |
|---|---|---|---|
| Builds and starts | yes | yes | yes |
| Failed requests around the scaling events | 8 of 997 | 4 of 989 | 0 of 993 |
| Requests slower than 3 s | 0 | 0 | 0 |
| Slowest request | 10002 ms | 10002 ms | 2040 ms |
| Steady phase: failed, p95 | 0, 65.5 ms | 0, 66.1 ms | 0, 63.7 ms |
| Writes answered OK / rows that landed | 692 / 692 | 664 / 664 | 717 / 718 |
| Target: no failed or slow request around scaling | **fail** | **fail** | pass |
| Checks that must keep passing | pass | pass | pass |
