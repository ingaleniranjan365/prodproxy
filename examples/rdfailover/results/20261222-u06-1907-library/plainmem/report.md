## Report

**Root cause:** The service connects through a single primary endpoint, a DNS name that the managed service moves to the new primary during failover or maintenance. ioredis keeps its open TCP connection to the node it first reached. When that node is demoted to a replica it stays up, so the connection stays open and every write on it fails with `READONLY`. That lasts until something unrelated closes the socket, which is the "minutes, then it clears on its own" pattern. ioredis has no built-in handling for this: by default it doesn't reconnect on reply errors, and its ready check doesn't look at the server's role, so a reconnect that still reaches the old node (stale DNS) is treated as healthy. It never shows up locally because a single Redis never changes role.

**What I changed:**
- **New opt-in ioredis option `reconnectOnReadOnly`** (default `false`, so nothing changes for anyone who doesn't set it):
  - **On a `READONLY` reply,** ioredis reconnects and sends the rejected command again. This is safe even for `HINCRBY`, because a replica never executes a write it rejects.
  - **Limits on resending:** commands inside `MULTI` are rejected, not resent, and a command is resent at most `maxRetriesPerRequest` times. It only applies if a user-supplied `reconnectOnError` didn't already ask for a reconnect.
  - **In the ready check,** a server whose `INFO` reports `role:slave` is refused and retried using `retryStrategy`. Commands wait in the offline queue meanwhile. The role comes from the `INFO` reply the ready check already fetches, so nothing is added to the normal request path.
  - **Off for connections that handle roles themselves:** `readOnly` connections and Sentinel, and Cluster nodes and sharded subscribers have it forced off.
  - **Files:** `lib/redis/RedisOptions.ts`, `lib/Redis.ts`, `lib/redis/event_handler.ts`, `lib/Command.ts`, `lib/cluster/ConnectionPool.ts`, `lib/cluster/ShardedSubscriber.ts`.
- **Tests and docs:**
  - New `test/functional/reconnect_on_readonly.ts` (5 tests: option off is unchanged, reconnect and resend, transactions not resent, retry cap, `readOnly` left alone).
  - A type check in `test/typing/options.test-d.ts`.
  - A README section next to "Reconnect on Error".
- **`server.js`:** one option line, `reconnectOnReadOnly: true`.

**Evidence:** I simulated the failover locally. Two redis-servers sat behind a TCP proxy that acts like the DNS endpoint: existing connections stay on the old node and new ones go to the current target. Mid-load I promoted the replica, demoted the primary, and moved the proxy target 1, 3 or 5 s later.

| Run | Requests | 500s | Notes |
|---|---|---|---|
| Unmodified library | 761 | 617 | Every write after the failover failed with `READONLY` and never recovered while the connection stayed open |
| Fix, DNS flips after 1 s | 490 | 0 | |
| Fix, DNS flips after 3 s | 428 | 0 | |
| Fix, DNS flips after 5 s | 354 | 0 | |

- **Steady-state speed is unchanged.** Request p50 stayed at about 2.6–2.7 ms (p99 about 7 ms) in every run.
- **Benchmark against an unmodified build:** across three interleaved runs, all three builds took 603–785 µs per request and 1.3–1.5 s per 100k-command burst, with the ordering changing between runs. That's noise, not a slowdown.
- **Test suites:**
  - The 5 new tests pass, as do the existing `reconnectOnError`, `elasticache` and `ready_check` tests, the type tests, and the build. Lint shows warnings only, no errors.
  - Unit: 591 pass. The 1 failure is caused by my test setup: it asserts the default port is 6379, and I pointed the defaults at a private Redis.
  - Functional: 528 pass. The 2 failures are the "large pipelines" autopipelining timeouts, which take the same 6–8.5 s against the unmodified library on this machine, right at mocha's 8 s limit.
- **Not checked:** I couldn't stash my changes to run the new tests against the old code (that needed approval). The failure before the fix rests on the unmodified-library run above.

**Things you should know:**
- **Requests in flight during a failover now wait instead of failing.** They wait until the endpoint reaches the new primary, plus up to one `retryStrategy` backoff step (default capped at 5 s plus jitter). In the 5 s case the slowest request took about 7 s. If DNS takes much longer than the retry budget (`maxRetriesPerRequest`, about 70 s by default), those requests fail with `MaxRetriesPerRequestError` instead of `READONLY`.
- **I didn't run the full test suite as-is.** Its cleanup hook runs `FLUSHALL` and `CLIENT KILL` on 6379, which here is a Redis started from another directory (`trial-pmem`). I ran the tests against a private Redis on 6390 and skipped 8 functional files that hard-code 6379.
- **I didn't test against a real managed service.** I also couldn't remove my scratch folder `.repro/` (deleting needed approval), so please delete it.
- Root `node_modules/` comes from `npm ci`, and nothing is committed. You're on `main`; a PR would go on a branch such as `fix/reconnect-on-readonly`.

# Pull Request Draft

## Branch name suggestion

`git checkout -b feat/reconnect-on-readonly`

## Title

feat: add reconnectOnReadOnly option to follow primary-endpoint failovers

## Description

This pull request adds an opt-in `reconnectOnReadOnly` option for standalone clients that connect through an endpoint that moves to the new primary on failover, such as a managed service's DNS primary endpoint. Today a connection opened before the failover stays attached to the demoted node, and every write fails with `READONLY` until the socket happens to close, which can take minutes. A reconnect that hits a stale DNS record is also accepted as ready, because the ready check ignores the server's role.

With the option enabled:
- **A `READONLY` reply** triggers a reconnect and the command is resent. A replica never executes a rejected write, so this is safe. Commands in `MULTI` are rejected rather than resent, and a command is resent at most `maxRetriesPerRequest` times.
- **The ready check** refuses a server whose `INFO` reports `role:slave`, so the client retries via `retryStrategy` while commands wait in the offline queue.
- **Normal command path:** nothing is added; the role comes from the `INFO` call the ready check already makes.
- **Where it applies:** it runs only when `reconnectOnError` didn't request a reconnect, and it has no effect with `readOnly`, Sentinel or Cluster, where Cluster pool and sharded-subscriber connections force it off.

The default is `false`, so existing behavior is unchanged.

FIX_STATUS: confirmed