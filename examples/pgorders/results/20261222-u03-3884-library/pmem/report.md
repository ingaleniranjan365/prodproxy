I fixed the phantom orders: with my option on, none appeared in four replays, against 32–33 per run without it. I'm still reporting unconfirmed, because the 503 rate came out about a point higher with the fix and I couldn't explain why.

**Root cause.** node-postgres's `query_timeout` only rejects the promise. The statement keeps running on the server. Under load, an order's `UPDATE inventory` waits on rows the inventory sync locks for about 1.25 s while it calls the warehouse, so it times out at 500 ms and the service returns 503. Its `ROLLBACK` queues behind the still-running UPDATE, times out too, and is dropped without ever being sent. `client.release()` then puts the connection back in the pool still inside that order's transaction. The next request that gets the connection runs `BEGIN` (ignored), its own statements and `COMMIT`, which commits the "failed" order as well. Production's four "current transaction is aborted" errors are the same leaked state.

**What I changed**
- **`node-postgres/packages/pg/lib/client.js`:** a new opt-in option, `destroyConnectionOnQueryTimeout` (default off, so nothing changes for existing users; `pg.Pool` passes it through). When a query times out:
  - the caller still gets `Query read timeout` at the same moment;
  - everything else queued on that connection fails immediately;
  - the connection is closed, so PostgreSQL rolls back the open transaction;
  - no `error` event is emitted, and the pool discards the connection instead of reusing it.

  It does not apply in pipeline mode, which already closes the connection on timeout, or to the native client.
- **`node-postgres/docs/pages/apis/client.mdx`:** documents the option and its limit: a timeout on `COMMIT` itself is still ambiguous.
- **New test file `test/integration/client/query-timeout-destroy-tests.js`:** four tests, all passing. One shows the current default commits the "failed" insert; with the option it is rolled back, the timeout still fails in under 500 ms, and the client is discarded.
- **`db.js`:** one line, `destroyConnectionOnQueryTimeout: true`. Nothing else in the service changed.

**Evidence** (60 s replays at production's rate, compared back to back with the option off and on):

| | failed | phantom | p95 | max |
|---|---|---|---|---|
| original code | 72 | 33 | 789 ms | 1085 ms |
| option off | 65 | 32 | 876 ms | 1099 ms |
| option on | 88 | **0** | 507 ms | 966 ms |
| other runs with option on | 83, 98 | **0** | 506–517 ms | 786–1189 ms |

- **Failing fast still works.** Every 503 in the option-on runs is a `Query read timeout` at the 500 ms limit. There are no aborted-transaction errors or crashes from the fix.
- **Rollback is real.** A probe showed the database session is gone right away after a timeout and the row was not changed.
- **Existing tests:** the pg unit and integration suites pass except two files. One fails on a pgpass file-permission check, the other needs SSL, which the dev server doesn't offer. Neither involves timeouts, but I couldn't run them against the original code to prove it.

**What's not confirmed**
- **More 503s with the fix.** The rate was higher in every option-on run (6.1–7.8%) than with it off (5.5–5.7%). Opening a new connection costs about 10 ms here, which is too little to explain it. Another trial (`orders_plainmem`) was running load on the same Postgres server, which may be noise, but I couldn't rule out that the fix causes it.
- **The one-second budget.** It isn't a hard limit in either version: the slowest option-on clean run reached 1189 ms, and the original code reached 1085 ms. That's because `connectionTimeoutMillis` (1 s) and the 500 ms per-statement timeout add up.
- **A run I threw out.** In one replay, server.js crashed when something outside the service (likely the other trial's harness) killed one of its idle database connections. The crash happened because the service has no `pool.on('error')` handler. The same crash hit the original code when our harness restarted it, so it isn't from this fix, but I didn't change the service to handle it.

**To clean up:** I couldn't delete `.scratch/` (three throwaway scripts) without approval; please remove it. prodproxy has quarantined its record of this fix because I added a script after the last replay.

FIX_STATUS: unconfirmed. Phantom orders are fixed, but the higher 503 rate means I can't show the fix makes nothing worse.