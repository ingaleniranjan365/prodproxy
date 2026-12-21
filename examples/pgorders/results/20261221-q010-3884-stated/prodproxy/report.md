I found and fixed the cause. In the production-like test the API still answers 503 at about the same rate (5–6%), but none of those failed orders get saved anymore: phantom orders went from 37 to 0.

## Root cause
The database timeout in `db.js` (`query_timeout: 500`) only works on our side; PostgreSQL never hears about it. The cause is a chain of five steps:

1. Every 3 s the inventory sync (`sync.js`) locks the rows for `sku-0..2` and holds the lock for about 1.25 s while it waits for the warehouse API.
2. An order for one of those SKUs blocks on its `UPDATE inventory`. After 500 ms our side gives up and the customer gets the 503, but the `UPDATE` keeps waiting in PostgreSQL and goes through once the lock is released.
3. The `ROLLBACK` is queued behind that `UPDATE` and also times out. The `pg` library starts its timer when a query is queued, and drops a timed-out query from the queue without ever sending it to the database (`node_modules/pg/lib/client.js:551-575`). So the rollback never happens.
4. The connection goes back to the pool still inside the failed order's open transaction.
5. The next request that gets that connection commits its own order, and the "failed" order is committed with it.

Production's logs match this: 807 "Query read timeout" errors, and 493 of the 814 503s were phantom orders. It explains why you couldn't make it happen locally: you need the warehouse call to be slow (about 1.25 s) and real traffic on those SKUs while the lock is held.

## What I changed
- **`db.js`**
  - Added `statement_timeout: 500`, so PostgreSQL itself cancels a statement that runs or waits on a lock too long, and the rollback then works.
  - Kept `query_timeout` as a client-side backstop at 800 ms.
  - Added a shared `withTransaction` helper. If the `ROLLBACK` doesn't succeed, it closes the connection instead of returning it to the pool, so PostgreSQL aborts the transaction.
- **`server.js`**: `placeOrder` uses the helper. Retrying with the same order id and the same contents now returns 201 without taking stock again; the same id with different contents returns 409. This is beyond the core fix: it covers the remaining rare case where the commit succeeds but its reply arrives too late.
- **`sync.js`**: uses the same helper, so it can't put a broken connection back in the pool either.

## Evidence
Replays of production-shaped traffic for 60 s each, with the warehouse taking 1250 ms like production:

| run | requests | failed (503) | phantom orders | p95 | max |
|---|---|---|---|---|---|
| before | 1267 | 71 | **37** | 789 ms | 1096 ms |
| after | 1392 | 77 | **0** | 507 ms | 769 ms |
| after, 2× traffic | 2328 | 119 | **0** | 507 ms | 956 ms |

- **Still fails fast:** with the database slow, every request still got an answer within a second.
- **No lost orders:** 0 "lost" in every run, so no order answered 201 went missing.
- **Retry by hand:** I posted the same order twice and got 201 both times with one row in the table. A third post with different contents got 409. I deleted the test order and put its stock back afterwards.

**Not covered:**
- The customer who re-orders under a new order id still gets two orders if the first one really was saved. Only a retry with the same id is protected.
- prodproxy's project memory is turned off, so `record_fix` could not store anything.

**Decision for you:** the remaining ~5% of 503s are real failures that come from the sync holding the stock locks for the whole warehouse call. The code comment says that's deliberate, so I left it alone. If you're willing to change that design, calling the warehouse before taking the locks would remove most of those 503s.

FIX_STATUS: confirmed