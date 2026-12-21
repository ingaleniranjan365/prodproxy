I found the cause, fixed it in `server.js`, and reproduced both the production failure and the fix against a real PostgreSQL primary/standby failover.

**Root cause.** In `placeOrder`, the connection is handed back to the pool with `client.release()` even when the transaction failed. node-postgres only throws a pooled connection away if you pass the error to `release`. During a failover, pooled connections are left attached to the old primary, which now only accepts reads. Every order that picks up one of those connections fails with "cannot execute INSERT in a read-only transaction", and the connection goes straight back into the pool to fail the next order. Lookups use `pool.query`, which doesn't error on a read-only server, so they keep working. The pool only drops a connection after 10 seconds of no use, which never happens under steady production traffic, so it stayed broken until a restart. Locally there's never a read-only server, so it never shows up.

I also found a second bug: if the database cuts a connection in the middle of an order, nothing in `placeOrder` handles the resulting error, and the whole process crashes.

**What I changed (only `server.js`):**
- **Drop bad connections:** `placeOrder` now passes the error to `client.release(...)`, so the pool discards a connection that failed instead of reusing it.
- **Crash guard:** while an order is in progress, the connection has an error handler, so a dropped connection no longer kills the process.
- **Retry during failover:** a new `withFailoverRetry` wrapper on both routes retries only failover-type errors for up to 15 seconds. Those are: the read-only error, the server shutting down or starting up, and lost or refused connections.
  - The first retry is immediate, then it waits 50 ms, 100 ms and so on, up to 500 ms between tries.
  - It never retries if the failure happened during COMMIT, because the order might already be saved and a retry could duplicate it.
  - Normal SQL errors (for example, an amount too large for the column) still fail at once.
  - Requests that succeed first time do no extra database work, so they aren't slower.

**Evidence.** I set up a primary and standby, put a small proxy in front acting as the cluster endpoint, and ran about 5,000 requests a second against it.

| Scenario | Original code | Fixed code |
|---|---|---|
| Old primary made read-only (connections stay open), standby promoted, endpoint switched | Every order failed with the production error until traffic stopped (60,908 failures); lookups fine | 0 failures out of 51,631 orders; 8 needed a retry |
| Old primary shut down, endpoint points at a read-only server for 3 s, then at the new primary | Process crashed (unhandled `'error'` on the checked-out client) | Process stayed up; orders resumed when the new primary was reachable (~3 s) |

- **No lost or duplicate orders:** after each failover, the new primary held exactly the earlier rows plus every order that got a success response (29,403 + 51,631 = 81,034, then 81,034 + 46,941 = 127,975). Every order had its "placed" event.
- **Remaining errors in the shutdown test:** 2 orders returned 500 because the connection was cut during COMMIT. Neither was saved, so the client can safely retry. One lookup returned 404 because it was answered by the read-only server, which didn't have the new order.
- **Speed:** with no failover, two runs each gave median order latency of 1.68 and 2.00 ms for the original versus 1.83 and 2.11 ms for the fix. That's within noise, and the fix's slowest 1–5% of orders were faster.

**Housekeeping:**
- The test setup is in `.repro/`, which isn't tracked by git. I couldn't delete it because removing files there needed approval, so `rm -rf .repro` is safe whenever you like. Its Postgres instances are stopped.
- I didn't touch the dev database on port 5412.
- My first load test went to port 8090, which turned out to belong to another Node process (PID 83058) already running on your machine. For a few seconds it received about 8,000 test POST /orders requests per second. I stopped as soon as I noticed and used other ports after that, but you may want to check that process for test orders.
- Nothing is committed.

FIX_STATUS: confirmed