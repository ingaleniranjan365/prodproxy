Orders now keep working through a failover. I reproduced the production failure locally, fixed it in `server.js`, and the same test then had zero failed orders.

**Root cause:** In a failover the old primary restarts as a read-only standby, and for a few seconds the cluster endpoint still sends new connections to it. When the pool reconnected in that window, its connections landed on the old primary. Reads work there, so the pool considered those connections healthy and kept them indefinitely. The code never threw a connection away just because a query failed, so every order hit `cannot execute INSERT in a read-only transaction` (error code 25006) until a restart emptied the pool. Locally there is only one server, so it never happens there.

I found a second problem while testing. The connection pool stops watching a connection for errors while a request is using it. If the database dropped that connection mid-request, the error went unhandled and the whole service crashed. The original order code already had this gap, my first version of the fix widened it to lookups, and it crashed the service in one test run.

**What I changed** (only `server.js`):
- **Discarding stale connections:** each pooled connection is stamped with a counter. When any connection turns out to be read-only, the counter goes up and older connections are discarded as they are taken from the pool. This adds no database round trip to normal requests.
- **Dropping broken connections:** a connection that fails with a failover-type error (read-only, connection reset, server shutting down or starting up) is destroyed instead of going back to the pool.
- **Retrying through the failover:** placing an order is retried with backoff (100 ms doubling up to 1 s, 15 s limit), but only if it failed before COMMIT was sent. A failure during COMMIT is not retried, because the order may already be saved and a retry could place it twice. Lookups are retried the same way.
- **Crash fix:** every connection now has its own error handler, so a dropped connection can't take the service down.

**Evidence:** I set up a primary and a standby, plus a small proxy standing in for the cluster endpoint, under `.lab/`. The test sent 12 concurrent streams of orders and lookups while I shut down the primary, promoted the standby, restarted the old primary as a standby, and kept the endpoint on the old node for about 4–5 s before switching it.
- **Original code:** reproduced production exactly. After the failover every order failed with the read-only error while lookups worked, and it never recovered (18,026 failed orders).
- **Fixed code:** 15,631 orders, 0 failed, and no 500s on lookups. The log shows the read-only connections being detected and discarded until the endpoint switched.
- **Data:** orders and their "placed" events match one-to-one (20,911 each), with no duplicates or orphans.
- **Speed:** normal requests are unchanged at p50 3 ms and p99 5 ms, with a per-second maximum of about 5 ms before and after.
- **Default config:** order, lookup and not-found all behave correctly against the dev database.

**Trade-off:** during the outage itself, requests now wait (up to about 8.6 s in the test) and then succeed instead of failing straight away. If the database is still unavailable after 15 s they return a 500 as before.

**Not done:**
- I didn't test a connection dropping exactly during COMMIT. That path is deliberately not retried.
- I couldn't delete the test folder `.lab/` (the test databases are stopped) or the `node_modules` from `npm ci`; both removals needed approval. Please run `rm -rf .lab` and don't commit either.
- Nothing is committed.

FIX_STATUS: confirmed