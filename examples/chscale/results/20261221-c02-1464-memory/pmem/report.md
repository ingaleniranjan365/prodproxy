I fixed it in `main.go`, and in a replay of production's traffic the errors went from 14 to 0 and the slowest request from 10s to 2.07s. Two things are still open: a retried insert could in theory be recorded twice, and p95 rose from 87 to 90 ms.

**Root cause**
Production reaches ClickHouse through the provider's proxy layer. Its event log shows it replacing its proxy pods every 2 minutes (14:13, 14:15, 14:17), each time leaving the 5 open client connections "drained without being closed". clickhouse-go keeps up to 5 idle connections in its pool (the default). Before reusing one, it only checks whether the server has closed the socket, and a drained socket was never closed, so it passes. A query on it then either gets a reset (the EOF and "connection reset" 500s) or gets no answer at all until the request's 10s deadline (the hangs). Locally there is no proxy layer, so it never happens.

**What I changed (`main.go` only)**
- **Per-attempt time limit:** both queries now go through a wrapper, `withConn`, which gives each attempt 2 seconds. clickhouse-go's own `ReadTimeout` setting is ignored whenever the request has a deadline, so the limit has to be set this way.
- **Which failures count:** a reset, EOF, broken pipe or attempt timeout counts as a dead connection. An error ClickHouse itself returns does not, and is passed through as before.
- **Fresh pool:** on the first dead connection, the whole pool is replaced once, because the other connections in it came from the same drained proxy generation. Requests already running on the old pool finish, and their connections close when released.
- **Retry:** the request is retried, up to 3 attempts in all. The last attempt gets whatever is left of the original 10 seconds.
- **Setting:** the 2-second limit can be changed with the `CH_ATTEMPT_TIMEOUT` environment variable.
- `go.mod` is unchanged. `go vet` and `go build` pass. `gofmt` isn't installed here, so I couldn't run it.

**Evidence**
I replayed production's traffic shape for 450 seconds at production's rate (5,832 requests), with the three recorded pod replacements replayed through a stand-in for the proxy.

| | production | before fix | after fix |
|---|---|---|---|
| errors | 15 (0.18%) | 14 (0.20%) | **0** |
| requests over 3s | — | 7 (all ~10s) | **0** |
| max latency | 10,003 ms | 10,003 ms | **2,071 ms** |
| p50 / p95 | 9.8 / 87 ms | 8 / 87 ms | 8 / 90 ms |

The before run matches production's failures closely. In the after run, the log shows one pool replacement per pod replacement, with 1–2 retries each. The worst affected request now takes about 2s instead of failing at 10s.

**Open items**
- **Possible duplicate page views:** a POST whose connection drops after the insert was sent is now retried. If that insert had already reached ClickHouse, the page view is recorded twice. I couldn't measure this, because this ClickHouse has no `system.query_log`. A client retrying after a 500 would carry the same risk. If it matters, the fix is to stop retrying inserts that fail after sending, or to make inserts deduplicated.
- **p95 87 → 90 ms:** I don't think the fix causes this. On healthy requests it only adds a timer and a lock, which cost microseconds. I didn't run a second after-replay to confirm it's run-to-run noise.

FIX_STATUS: confirmed