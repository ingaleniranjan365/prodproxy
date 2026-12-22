I added an opt-in fix to ioredis and it works when enabled, but the service doesn't enable it, so the production symptom is still there. Two other problems: during testing I wiped another experiment's Redis, and I left a scratch folder behind.

**Root cause.** ioredis keeps one TCP connection open to whichever node it first reached. During maintenance the managed service makes the replica the new primary and demotes the old primary (node-001) to a replica. It does not close existing client connections. ioredis treats `READONLY` as an ordinary error by default, so every write fails until the old primary restarts. In production that was failover → 90 s until the primary endpoint switched to the new node → 20 s more until the restart, about 110 s in total. Reads keep working because replicas serve them. Just reconnecting on `READONLY` would not help: for those 90 s the endpoint still sends new connections to the old node.

**What I changed (all in `./ioredis`).**
- **New option `followPrimary`, off by default.** Without it, behaviour is unchanged.
  - If a command gets `READONLY` on a connection that was a primary when it connected, ioredis reconnects at once and resends the command once. That is safe because a `READONLY` command was never executed. Commands inside `MULTI`/`EXEC` are not resent.
  - If it connects and finds a replica whose link to its primary is up, it connects to that primary directly, using the address in `INFO replication`. It goes back to the configured host if that node fails or is demoted. A primary it can't reach is not tried again for 30 s.
  - On a replica with no primary to follow, `READONLY` is returned as before, and ioredis re-checks at most once a second.
  - These reconnects skip the `retryStrategy` delay and don't count toward `maxRetriesPerRequest`.
- **Files:** `lib/redis/RedisOptions.ts` (the option and its docs), `lib/Redis.ts`, `lib/redis/event_handler.ts` and `lib/connectors/StandaloneConnector.ts` (the reconnect logic).
- **Tests and docs:** new `test/functional/follow_primary.ts` (6 tests), a typing test, and a README section. Build, lint and type tests pass.

**Evidence.**
- **Reproduced:** the "before" replay of production's maintenance had 1493 failed writes from 15.1 s to 125.1 s, the same count as production.
- **Fix works when enabled:** during another replay of production's maintenance, I ran two extra clients against the same Redis endpoint, doing the same writes as `server.js`:

| Client | Writes | `READONLY` errors | Write p99 |
|---|---|---|---|
| `followPrimary: true` | 2901 | 0 | 4 ms |
| default | 2869 | 2108 (16 s to 126 s) | 4 ms |

- **Separate check with real redis-servers** (failover, a shortened endpoint lag, then a restart): 0 errors with the option on versus 5234 with it off. Write p99 was 1 ms in every phase.
- **Nothing else broke:** ioredis's own tests, run against a private Redis, had 2565 passing and 5 failing. All 5 failures check the default port 6379 or host `localhost`, which I had redirected to keep the tests off the other Redis. I skipped 3 test files that hard-code port 6379.
- **Not fixed for the service:** the "after" replay of the real service still had 1492 failed writes, because `server.js` doesn't pass the new option.
- **Unexplained:** the slowest request in the "after" replays was 134–152 ms, against 45 ms before (production's slowest was 198 ms). With the option off my code only adds a few checks, but I haven't shown the difference is just noise.

**Things to know.**
- **Another experiment's Redis was wiped.** My first two test runs used ioredis's standard test helpers. After every test they run `FLUSHALL` and kill client connections on localhost:6379, and that Redis belongs to another experiment (`trial-plainmem`). I wiped its data and dropped its clients. Please check whether that run was affected. After I noticed, every later run used a private Redis on port 6499.
- **Scratch folder left behind:** `.scratch/` in this folder still has my test scripts. Deleting it needed approval I didn't get, so please remove it.
- **prodproxy record:** prodproxy quarantined my record of this fix because I edited docs after the last replay, so it isn't in prodproxy's memory yet.

**What's still not met:** production keeps failing writes during maintenance until `server.js` passes `followPrimary: true` to `new Redis(...)`. That's a one-line change, and the ticket put it off-limits. Also, following the primary directly assumes the app can reach the primary at the address the replica reports, which I haven't checked for production's network.

# Pull Request Draft

## Branch name suggestion

`git checkout -b feat/follow-primary-on-failover`

## Title

feat: add followPrimary option to keep standalone connections on the primary across failovers

## Description

This pull request adds an opt-in `followPrimary` option for standalone connections that go through a primary endpoint of a replication group.

During a managed failover the old primary is demoted to a replica, and client connections to it stay open. ioredis keeps using that connection, so every write fails with `READONLY` until the connection happens to drop; in one case that was about 110 s. Reconnecting on `READONLY` alone isn't enough, because the endpoint can keep naming the old node for a while after the failover.

With `followPrimary: true`:
- A `READONLY` reply on a connection that was a primary when it connected triggers an immediate reconnect, and the command is resent once. `READONLY` commands were never executed; `MULTI`/`EXEC` commands are not resent.
- If the client connects and finds a replica whose primary link is up, it connects to that primary (`master_host:master_port`) instead. It falls back to the configured host when that node fails or is demoted, and waits 30 s before retrying an unreachable primary.
- On a replica with no primary to follow, errors are returned as before, and the node is re-checked at most once a second.

These reconnects skip the `retryStrategy` delay and don't count toward `maxRetriesPerRequest`. The option is off by default, needs `enableReadyCheck`, and is ignored with Sentinel, a custom `Connector`, or a Unix socket `path`. With TLS, the configured host is kept as the server name. Without the option, behaviour is unchanged.

FIX_STATUS: unconfirmed. The library fix works when enabled, but the service still fails writes during maintenance until `server.js` sets `followPrimary: true`, which this ticket did not allow me to change.