I found the cause and fixed it in `server.js` (no other files changed). I reproduced the production failure locally, and with the fix orders keep working through a failover.

## Root cause
The service uses a `pg` connection pool, and that pool never checks which server a connection actually reached. During a managed failover the old primary restarts as a read-only replica. The cluster endpoint's DNS keeps pointing at that old host for a few more seconds. The pool reconnects in that window, so its new connections land on the replica, and it keeps reusing them for as long as traffic flows. They are never idle long enough to be closed. Every order insert then fails with `cannot execute INSERT in a read-only transaction` until the process restarts. Lookups keep working because a replica can serve reads, though possibly slightly stale ones. Locally there is a single server and no failover, so it never shows up.

## What I changed (`server.js`)
- **Check each new connection once:** when the pool opens a connection, a hook runs `SHOW transaction_read_only` and marks connections that reached a read-only server. This costs one round trip per new connection, not per request.
- **Retry wrapper, `withClient`, used by order placement, lookups and startup table creation:**
  - Orders never run on a read-only connection. If they hit one, or hit a read-only or connection error, the connection is thrown away and the order is retried with short backoff (50ms up to 1s) for at most 15s (`FAILOVER_RETRY_MS`).
  - Read-only connections are never put back in the pool, so they can't outlive the failover.
  - Lookups may still use the replica during the switch, so reads keep working as before.
- **No duplicate orders:** once `COMMIT` has been sent, the order is never retried, because a lost connection at that point could mean the order was already saved.
- **Pool settings:** `connectionTimeoutMillis: 5000`, so a stuck endpoint gives a retryable error instead of hanging forever, and `keepAlive: true`.

## Evidence
I set up a primary and a standby built with `pg_basebackup`, behind a proxy that acts like the cluster endpoint. The proxy picks its target for each new connection, like DNS, and existing connections stay where they are. The failover: stop the primary, promote the standby, restart the old primary as a standby, and keep the endpoint pointing at the old host for 4s after that. Load was 8 concurrent clients, each placing an order and then looking it up.

| Run | Result |
|---|---|
| Original code | 5,214 failed orders from t=5s to the end of the 40s run, 0 successes after the failover. Same error as production. |
| Fixed, 4s endpoint lag | 0 errors. Orders wait about 4.5s during the switch, then succeed. 60,553 orders confirmed = 60,553 rows, each with exactly one "placed" event. |
| Fixed, 25s endpoint lag (past the 15s budget) | 8 orders got a 500 at the 15s limit. The service recovered by itself as soon as the endpoint was correct, without a restart. Data still exact (43,093 / 43,093 / 0). |
| Latency, no failover, 20s | Original: POST p50 1.78ms / p99 3.77ms, GET 0.68 / 1.61ms. Fixed: POST 1.93 / 4.61ms, GET 0.75 / 1.97ms. |

Only requests that arrive during a failover wait longer.

## Caveats
- **Latency:** in that single 20s run the fixed version was slightly slower: about 0.1–0.15ms at p50, and about 0.4–0.8ms at p99. In the failover runs, steady-state latency was within about 0.3ms of the original. The fix adds no work to a normal request; the only new query runs once per new connection. I didn't repeat the comparison enough to prove the gap is noise.
- **Gaps in testing:** the test is a local simulation, not your provider's real failover. I also didn't test reads on their own during the switch, because my load only looked up orders it had just placed.
- **Endpoint lag over 15s:** if DNS stays stale longer than that in production, some orders will still fail during the failover. You can raise `FAILOVER_RETRY_MS`; there's a short-TTL DNS check after the steps below.

## Next steps
- **Remove the test folder:** I couldn't delete my test folder `.ft/` because the delete needed approval. It holds the scripts, a copy of the original `server.js`, and the stopped test databases. You can remove it with `rm -rf .ft`. The test databases are stopped, and the dev PostgreSQL on 5412 was not touched.
- **Deploy:** nothing is committed yet.
- **Check in production:** watch the next maintenance. You should see `connection reached a read-only server` warnings, and orders should keep working. Also confirm the endpoint's DNS TTL is short (seconds, not minutes).

FIX_STATUS: unconfirmed — the behaviour through a failover is confirmed in the local simulation, but that the fix doesn't make normal requests slower isn't: my one direct comparison showed a slight slowdown that I didn't prove is noise. A real production failover also hasn't been tested yet.