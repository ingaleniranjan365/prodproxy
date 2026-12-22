## Report

**Root cause.** Production Redis is a primary and a replica behind a "primary endpoint" DNS name. During maintenance the provider fails over: the old primary becomes a replica, but the service's open ioredis connection stays on it. ioredis never checks the server's role on a standalone connection, so every write gets `READONLY`. Reconnecting doesn't help either, because the endpoint kept resolving to the old node for another 90 s after the failover (it's in the provider's event log). The errors only stopped when the old node restarted and dropped the connection. That matches production: about 110 s of errors, 1493 failed writes. Locally there is a single redis-server, so there is never a failover.

**What I changed.**
- **ioredis: a new opt-in option, `followPrimary` (default `false`).**
  - When a write gets a `READONLY` reply, the client reconnects right away and resends that command once. Commands inside `MULTI` are not resent.
  - ioredis already runs `INFO` when it connects (the ready check). If that shows the server is a replica, the client connects straight to the primary the replica reports (`master_host:master_port`), for that connection only. Later reconnects start from the configured host again. With TLS, the original host name is still used to check the certificate.
  - These redirects skip `retryStrategy`'s delay and are capped at 3 in a row; after that the client falls back to normal back-off. If `retryStrategy` turns reconnecting off, the option doesn't reconnect either.
  - The option does nothing for Sentinel, Cluster, unix sockets or a custom `Connector`. Cluster nodes and the internal handoff connections force it off.
  - Files: `lib/Redis.ts`, `lib/redis/event_handler.ts`, `lib/connectors/StandaloneConnector.ts`, `lib/redis/RedisOptions.ts` (option docs), three small edits in `lib/cluster/*`, and a README section.
  - Tests: `test/functional/follow_primary.ts` (6 tests) and 2 unit tests in `test/unit/connectors/connector.ts`.
- **Service:** `server.js` only gains `followPrimary: true`.

**Evidence.**
- **Production replay, same 450 s traffic and the same maintenance (failover, 90 s endpoint lag, old-primary restart):**

  | | Failed writes | p50 | p95 | Max |
  |---|---|---|---|---|
  | Before | 1493 of 2826 (37.4% of all requests) | 2 ms | 5 ms | 42 ms |
  | After, final code | 0 of 2826 | 2 ms | 4 ms | 45 ms |

  An earlier "after" run on a slightly older build had a 54 ms max. The replica log for the final run has no errors, and the sidecar log confirms the whole maintenance sequence ran during it.
- **Local failover between two redis-servers (8 concurrent writers):**
  - Option off: 1808 of 2408 writes failed.
  - Option on: 0 of 2378 failed, and the client ended up on the new primary.
  - The writes caught at the switch waited at most 20 ms.
- **Steady state:** the normal command path is unchanged; the new code only runs on a READONLY reply, a ready check, or a reconnect. A 20k-write on/off comparison showed no consistent difference, though the numbers were noisy.
- **Test suite:** the last full `test:js` run had 2610 passing and 1 failing, the large-pipeline autopipelining test. It hits its 8 s limit under load (5–7 s alone). It and the two others that failed in an earlier full run (maintenance handoff, `connectTimeout`) all pass when run alone. I didn't run them against the unchanged code to prove they're pre-existing; none of them goes through the new code. Build, eslint (no errors) and tsd are clean.

**Caveats.**
- **Unreachable reported primary:** this relies on the app being able to reach the address the replica reports for its primary. On ElastiCache that's normally a node IP inside the VPC, but I could only test against the local stand-in. If that address can't be reached, writes wait up to `connectTimeout` (10 s by default) before the client falls back to normal retries.
- **Scratch files:** I couldn't delete two scratch scripts, `.scratch/latency.js` and `.scratch/runtests.js`; the sandbox needs your approval. Please remove `.scratch/`.
- **Nothing committed:** none of this has been committed yet.

# Pull Request Draft

## Branch name suggestion

`git checkout -b feat/follow-primary-after-failover`

## Title

feat: add followPrimary option to stay on the primary after a failover

## Description

This pull request adds an opt-in `followPrimary` option for standalone connections. With a managed replication group reached through one "primary endpoint" DNS name, a failover demotes the node the client is connected to. The connection stays open, so every write fails with `READONLY You can't write against a read only replica.` Reconnecting doesn't help while the endpoint still resolves to the demoted node, which can last minutes. The errors only stop when that node drops the connection.

With `followPrimary: true`:
- A `READONLY` reply makes the client reconnect at once and resend the failed command once. Commands inside `MULTI`/`EXEC` are not resent.
- When the ready check's `INFO` shows `role:slave`, the client connects directly to the replica's `master_host:master_port` for that connection. Later reconnects use `host`/`port` again, and with TLS the configured host stays the `servername`.
- Redirects skip the `retryStrategy` delay and are capped at 3 in a row before normal back-off resumes. If `retryStrategy` disables reconnecting, nothing reconnects.
- The option is ignored for Sentinel, Cluster nodes and subscribers, unix sockets and a custom `Connector`. It is excluded from `ClusterOptions.redisOptions`.

The default behaviour is unchanged. The option needs `enableReadyCheck`, and the client must be able to reach the address the replica reports.

🤖 Generated with [Claude Code](https://claude.com/claude-code)

FIX_STATUS: confirmed