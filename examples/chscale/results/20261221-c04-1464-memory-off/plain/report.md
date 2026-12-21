I reproduced the failures and fixed them: idle pooled connections were being reused after the load balancer had silently dropped them. I couldn't reach production, so how close the 1-minute setting comes to the real limit is still unproven (see the last section).

**Root cause.** Managed ClickHouse sits behind a load balancer or proxy that drops TCP connections left idle for a few minutes, often without telling the client. clickhouse-go keeps idle connections in its pool for up to `ConnMaxLifetime`, which defaults to 1 hour and was not set. Before reusing a pooled connection, the library only checks whether the server has already closed or reset the socket, so a silently dropped connection still looks healthy. The next request on it either gets reset, giving "connection reset" or EOF, or its packets are thrown away and it hangs until the 10s context timeout. A pool holds up to 5 idle connections, which is why failures come in handfuls after quiet periods. Locally the service talks to ClickHouse directly with nothing in between, so it never happens.

**What I changed**
- **`main.go`:** connections are now replaced after 1 minute (`ConnMaxLifetime`), set through a new `CH_CONN_MAX_LIFETIME` environment variable (any Go duration). clickhouse-go has no idle timeout, only a lifetime counted from when the connection opened. A connection can't have been idle longer than it has existed, so a lifetime below the load balancer's idle timeout means a dropped connection is never reused. I also moved the connection setup into `openClickHouse()` and the handler into `sitesHandler()` so a test can call them. Request behaviour is unchanged.
- **`README.md`:** documents the new setting.
- **`idle_drop_test.go`:** a repro test that only runs with the `repro` build tag. It puts the real handler behind an in-process proxy that, like a load balancer, forgets connections idle for more than 3s, then either resets them or swallows their traffic. Run it with `go test -tags repro -v -count=1 .` against the dev ClickHouse.

**Evidence** (4 bursts of 30 requests, mixed GET and POST, with 4s idle gaps)

| Setting | Failed | p99 | Errors |
|---|---|---|---|
| 1h (old default) | 15 of 120 | 10.0s | 8 × `context deadline exceeded`, 7 × `connection reset by peer` |
| 2s (below the simulated 3s timeout) | 0 of 120 | 233ms | none |

The old run produces the same errors and hangs as production.

**Speed.** I ran 3,000 requests directly against ClickHouse (no proxy) at each of 1h, 1m and 2s, twice. Everything succeeded, and p50 (31–40ms) and p99 (224–231ms) were the same within noise. A connection is re-opened only once per minute, which adds roughly one connection setup to one request in that minute. `go build` and `go vet` (with and without the tag) are clean.

**Before you deploy**
- **Check the production timeout.** The 1-minute default assumes your provider's idle timeout is longer than that. Typical load balancer values are 4–10 minutes, but I couldn't confirm yours. If it's shorter, lower `CH_CONN_MAX_LIFETIME` below it.
- **Leftover scratch files.** `_repro/` (an earlier standalone proxy plus a load script) and `_vendor_tmp/` (a copy of the library source I made so I could read it) are still in the folder because deleting them needed approval. Please remove them with `rm -rf _repro _vendor_tmp`.
- **Not committed.** Nothing is committed yet.

FIX_STATUS: confirmed