Orders now keep working through a failover. In the replica that replays production's failover, every request succeeded and normal request speed didn't change. One caveat about real production is below.

**Root cause**

There are two parts:
1. The connection pool never drops its connections to the old writer. After the failover that server comes back as a reader, so those connections still work, and the pool keeps handing them out. Every order insert then fails as read-only until the service restarts. Lookups still work because a reader can serve them.
2. The cluster endpoint is slow to follow. The failover itself took about 0.25s, but the provider's event log shows the endpoint kept pointing at the old writer for 45s. During that time new connections reach the reader too, and no amount of retrying gets past a 45s wait.

**What I changed** (only `server.js`)
- **Stale connections:** when a write fails as read-only, every connection opened up to then is marked stale and thrown away the next time it's taken from the pool. This adds no extra database round trip on the normal path.
- **Finding the writer:** the service asks the reader which server it copies from (`pg_stat_wal_receiver`), checks that server accepts writes, and sends queries straight to it. A background check runs once a second; as soon as the endpoint points at a writer again, the service goes back to the endpoint.
- **Retries:** a request that failed before COMMIT was sent, because the connection dropped or the server was read-only, is retried for about 4.4s at most. This covers the few seconds of the failover itself. A connection lost during COMMIT is never retried, so an order can't be written twice.

**Evidence** (same replay both times: production's traffic for 300s, failover at 15s, 45s endpoint lag)

| | before | after |
|---|---|---|
| Requests OK | 4,141 / 5,205 | 5,205 / 5,205 |
| Error rate | 20.4% | 0% |
| Failed writes | 1,052 (15s to 206s, long after the endpoint moved) | 0 |
| p50 / p95 | 2 / 4 ms | 2 / 4 ms |
| Max | 96 ms | 1,607 ms |

- **Logs from the "after" run:** the service switched to the writer at 127.0.0.1:5432 about 1s after the failover, and went back to the endpoint 0.4s after the endpoint followed. There were no ERROR lines.
- **The 1.6s maximum:** these are the few requests caught while the database restarted. Before the fix they failed within about 25ms; now they wait for the retry and succeed.
- **First attempt:** fixing only the stale connections and adding retries got failed writes down to 82. But every write during the 45s lag still failed, each after 4.4s of retrying. That's why I added the writer lookup.

**Caveat about production:** the writer lookup relies on the reader being a streaming replica that names its writer, and on the service being able to reach that address. The replica works that way. If production's cluster uses shared storage like Amazon Aurora, `pg_stat_wal_receiver` is empty there. The service then stays on the endpoint and retries: stale connections still get fixed, but writes during an endpoint lag would still fail. If that's your setup, the lookup should use the provider's own way of naming the writer instead (for Aurora, `aurora_replica_status()` or the instance endpoints).

I've recorded the fix in prodproxy, stopped the replica, and committed nothing.

FIX_STATUS: confirmed