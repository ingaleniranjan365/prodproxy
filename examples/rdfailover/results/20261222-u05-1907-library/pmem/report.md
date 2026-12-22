Writes no longer fail during the maintenance replay. The fix is a new opt-in ioredis option, `followPrimary`, and `server.js` turns it on.

**Root cause.** During maintenance the provider promotes the replica (node-002) and demotes node-001 to a replica. The service's open connection to node-001 stays open, and ioredis by default never checks which role the node it's talking to has, nor reacts to READONLY. On top of that, the primary endpoint kept pointing at node-001 for 90 more seconds, so even a reconnect would have landed on the replica again. Every write failed until node-001 restarted and dropped the connection. Production's error window (10:09:21–10:11:11) lines up exactly with failover → endpoint update → node restart. Locally there's a single Redis that never changes role, so it can't happen.

**What I changed (ioredis, all opt-in, default off):**
- **Following the primary on connect:** `lib/Redis.ts`, `lib/redis/event_handler.ts` and `lib/connectors/StandaloneConnector.ts`.
  - ioredis already runs `INFO` when it connects. If that shows the node is a replica, it reconnects straight away to the primary the replica names (`master_host:master_port`). It costs no extra round trip and doesn't count as a retry.
  - It follows at most 3 hops. With TLS, the configured host is still the name the certificate is checked against.
  - If the primary can't be reached, it goes back to the configured host and stays on the replica once, so reads keep working. Every later reconnect starts from the configured host again.
- **Recovering from READONLY:** when a command fails with READONLY, ioredis reconnects (which follows the primary as above) and sends the command again, once. Redis rejects such a write without running it, so the retry can't apply it twice.
  - Commands inside MULTI/EXEC are rejected, not retried.
  - The reconnect is immediate only right after a real demotion, and at most once a second. Otherwise the normal `retryStrategy` backoff applies, so a node that keeps answering READONLY can't cause a reconnect storm.
- **Where it's switched off:** Cluster node connections, Sentinel, socket paths, custom connectors, `readOnly`, and maintenance-handoff connections. If a user's `reconnectOnError` returns a truthy value for an error, that wins.
- **Other files:** the option and its docs are in `lib/redis/RedisOptions.ts` and `README.md`. Cluster opts out explicitly in `lib/cluster/ConnectionPool.ts` and `ShardedSubscriber.ts`. There are 9 new tests in `test/functional/follow_primary.ts`.
- **Service:** `server.js` only adds `followPrimary: true`.

**Evidence:**

| | Requests | Failed writes | p50 | p95 | Slowest |
|---|---|---|---|---|---|
| Production | 8300 | 1493 (READONLY) | 1.9ms | 2.9ms | 198ms |
| Replica before | 3987 | 1492, from 15.1s to 124.9s | 2ms | 5ms | 142ms |
| Replica after (final code) | 3987 | 0 | 2ms | 4ms | 45ms |

- **Replay:** the before and after runs used the same production traffic and the same replayed maintenance (failover, 90s endpoint lag, old-primary restart). The replica's log has no error or warning lines during the after run.
- **Real redis-servers:** I set up two redis-servers behind a TCP "endpoint" that lags the failover. With the option, 0 of 15,985 increments failed and the new primary's total matched the acknowledged count exactly, so nothing was lost or doubled. p99 was 2ms. Without the option, 12,196 failed with READONLY.
- **ioredis test suite:** 2611 passing, 731 pending, 1 failing.
  - The failure is "should handle large pipelines without RangeError" (600 × 1 MB values) hitting its 8s timeout under full-suite load.
  - In an earlier run the non-cluster version failed instead, and that one passed in 5s when run alone. The test sends only SET/GET with no errors or role changes, so none of the new code runs in it.
  - I didn't run the suite against the unmodified library to compare.
- **Build and lint:** the build is clean, and lint shows only warnings of a kind already common in `Redis.ts`.

**Limits:**
- Following the primary only works if the client can reach the address the replica reports for its primary. That's true in this setup and normally within a managed service's network; the README says so.
- During the replay, the lag window was covered by connecting to the reported primary directly; I didn't check this against the real managed service.

**Things to know:**
- The Redis on 6379 that the ioredis tests need stopped partway through. Nothing I ran shuts Redis down, so I don't know why. I started a throwaway one on 6379 (no persistence), and it's still running.
- `.scratch/` holds my two helper scripts (the failover check and a mocha wrapper). Delete it before committing.
- Nothing is committed; everything is on `main`. Suggested branch: `git checkout -b feat/follow-primary`. Suggested PR title: **feat: add `followPrimary` option to keep writing to the primary across failovers behind a DNS endpoint**.

FIX_STATUS: confirmed