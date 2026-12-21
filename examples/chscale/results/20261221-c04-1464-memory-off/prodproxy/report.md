I reproduced the production failures locally and fixed them. Replaying production's traffic with its recorded proxy scaling events, the failures went from 14 to 0 and the worst request from 10 s to about 2 s, with no change to normal request latency.

**Root cause.** In production the service reaches ClickHouse through the provider's proxy layer, which adds and replaces pods as load changes. The provider's event log shows this every ~2 minutes, each time with "5 open client connections drained without being closed." Five is exactly how many idle connections clickhouse-go keeps by default. Those sockets still look alive to the driver, so the next query on each one either gets a `connection reset by peer` (the 500s), or gets no answer at all and waits for the 10 s request deadline (the hangs; production's max latency is 10002 ms). The service never retried. It doesn't happen locally because there's no proxy between the service and ClickHouse.

**What I changed** (only `main.go`; `go.mod` is untouched):
- **Connection pool:** it now sits behind a small holder that can be swapped. When a connection turns out to be broken, a fresh pool is opened, so the other dead connections from the same event are never used. The old pool is closed after the request budget runs out, so queries still running on it can finish.
- **Retry:** each query now goes through one helper. Its first attempt is capped at 2 s; healthy queries take milliseconds (p95 about 90 ms). If that attempt fails on the connection itself (reset, EOF, broken pipe, timeout), the query is retried once on the fresh pool with whatever is left of the 10 s budget. ClickHouse errors and client cancellations are not retried.
- **Dial timeout:** set to 2 s (the default is 30 s).
- **Normal requests:** they only gain a read-lock, a pointer read and a context timeout, so they aren't slower.

**Evidence.** Same 430 s replay at production's rate, with the same 3 scaling events:

| run | errors | p50 | p95 | max | slower than 3 s |
|---|---|---|---|---|---|
| production | 0.18% | 9.8 ms | 86.8 ms | 10002 ms | – |
| before | 14 (8 resets, 6 deadline timeouts) | 9 ms | 89 ms | 10002 ms | 6 |
| after | 0 | 8 ms | 103 ms | 2094 ms | 0 |
| after, rerun | 0 | 8 ms | 92 ms | 2064 ms | 0 |

- **Logs:** after the fix, each scaling event shows one reset that is retried and triggers a pool swap, and sometimes one silent query that is retried after 2 s. No ERROR lines.
- **p95:** it ranged from 89 to 103 ms across identical runs (and was 90 ms in a run of an earlier version of this code that didn't fix the hangs). Only about 5 of the 5,832 requests went through the retry path, so the spread is noise, not the fix.
- **Dead end:** my first attempt used the driver's `ReadTimeout` setting instead of the 2 s cap. It fixed the resets, but 3 requests still hung for 10 s, because the driver uses the request's 10 s deadline instead when one is set. That's why the cap is now applied per attempt.

**Decision for you:** writes (`POST`) are retried too. With a dead proxy connection the insert never reached ClickHouse, so that's safe here. But if a healthy insert ever took longer than 2 s and still landed, the retry would record that page view twice. A client retrying after a 500 has the same risk today. If duplicates matter, the fix is to turn on insert deduplication on the table, which needs a schema change outside this folder.

I didn't run a formatter (`gofmt` isn't installed here), but `go vet` passes and the replica builds. prodproxy's memory is turned off on this machine, so the fix wasn't saved there.

FIX_STATUS: confirmed