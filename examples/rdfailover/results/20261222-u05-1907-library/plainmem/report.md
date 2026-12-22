I added an opt-in ioredis option, `reconnectOnFailover`, that fixes this in a local simulation of the failover. It is not yet verified against the real managed Redis, and that is the main open point.

## Root cause
In production the service reaches Redis through the managed service's DNS primary endpoint. During maintenance the service fails over: the old primary is demoted to a replica, but its existing TCP connections stay open. ioredis keeps its one connection and sends every write to the demoted node, so each one gets `READONLY You can't write against a read only replica.` This lasts until that socket happens to close, which is the "clears up on its own after minutes". Locally there is never a failover, so the problem never shows up.

ioredis's existing `reconnectOnError` hook isn't enough on its own. While DNS still points at the old node, it reconnects to the same replica, marks that connection ready and resets its backoff. That gave about 20 reconnect cycles in a 3-second window, with no limit.

## What I changed
**ioredis** (all in `./ioredis`, default `false`, nothing changes for users who don't turn it on):
- **Reconnect and resend on READONLY.** A `READONLY` reply makes the client reconnect and resend the command. That is safe because Redis refused the write without running it.
- **Don't accept a replica.** The connection only counts as ready if the server reports `role:master`. This reuses the `INFO` call ioredis already makes when connecting, so there's no extra round trip. A connection that lands on a replica is closed and retried with the normal backoff. Commands wait in the offline queue, limited by `maxRetriesPerRequest`.
- **Transactions stay safe.** Commands inside MULTI/EXEC (pipelined or `multi({pipeline:false})`) are rejected rather than resent outside their transaction. A WATCH lost to the reconnect makes the next EXEC fail with `WatchError`.
- **Scope.**
  - A `reconnectOnError` that returns a truthy value takes precedence.
  - The option is ignored with `readOnly` and for Sentinel connections whose role isn't master.
  - Cluster strips it from node options.
- Files: `lib/Redis.ts`, `lib/redis/event_handler.ts`, `lib/redis/RedisOptions.ts`, `lib/cluster/index.ts`, `lib/cluster/ClusterOptions.ts`, a README section, and 12 tests in `test/functional/reconnect_on_failover.ts`.

**Service:** two lines in `server.js` that turn on `reconnectOnFailover: true`.

## Evidence
- **Reproduction:** two scratch redis-servers plus a TCP proxy standing in for the primary endpoint. As with DNS, repointing the proxy only affects new connections. I demoted the primary while sending steady POST traffic through the real `server.js`.
  - **Before:** all 1,632 POSTs after the failover returned 500 READONLY, and it was still failing when the run ended, even after the endpoint had flipped.
  - **After**, with the endpoint flipping 0, 3, 5 and 20 seconds after the failover: 0 errors in every run. There was exactly one extra connect, so no reconnect storm.
- **Normal requests aren't slower:** 20k HINCRBY+EXPIRE with the option off vs on, three rounds each, against the dev Redis: about 24–28k ops/s, p50 about 1.2–1.3 ms in both. The service's p50 (2 ms) was also unchanged.
- **Checks:**
  - The 12 new tests pass, and so do the existing `reconnectOnError`, ElastiCache and Sentinel tests.
  - Lint has 0 errors, Prettier is clean, the typings check and the build pass.
  - The local dev flow (POST/GET against the dev Redis) still works.
- **Full suite:** 2,612 passing, 4 failing. I ran the failing tests against an unmodified copy of ioredis:
  - **Existing failures:** the autopipelining "large pipelines" timeouts and "endpointless MOVING" fail there too.
  - **Flaky:** `connectTimeout` passed when run alone on both copies, so it's timing. One Sentinel test failed once and passed 78/78 on rerun.

## What's still open
- **Not tested on the real managed Redis.** I couldn't run a real maintenance or failover from here. If its behaviour differs from my simulation, the fix hasn't been shown to cover it.
- **Requests during a failover wait rather than fail.** In my runs a write took up to the DNS flip time plus a little backoff (about 7 s for a 5-second lag, about 22 s for 20 s). Before the fix those requests failed immediately with a 500. Normal requests are unaffected.
- **A very long DNS flip would still produce errors.** If the endpoint took longer than about 70 seconds to flip (the default `maxRetriesPerRequest` of 20 with default backoff), queued writes would fail with `MaxRetriesPerRequestError` instead of READONLY.

FIX_STATUS: unconfirmed — the fix hasn't been run against a real production maintenance, and writes made during the failover window wait rather than fail.