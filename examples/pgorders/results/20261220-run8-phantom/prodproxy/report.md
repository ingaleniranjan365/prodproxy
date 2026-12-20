The cause was a database connection being reused while the failed order's transaction was still open. The fix stops that: under the same production-shaped load, orders that got a 503 but were committed anyway (phantom orders) went from 39 to 0. Requests still fail fast.

## Root cause
The 500 ms timeout in `db.js` (`query_timeout`) only stops the Node `pg` client from waiting; the database keeps running the statement. Every 3 s, `sync.js` locks the busiest SKUs' inventory rows and holds them while it calls the warehouse, which takes about 1250 ms in production (the local stub answers in about 30 ms, which is why you couldn't reproduce it). An order for one of those SKUs waits on that lock, and the client gives up at 500 ms. The ROLLBACK queued behind the blocked UPDATE also times out, and its error was swallowed. `client.release()` then put the connection back in the pool with that transaction still open, holding the "failed" order's INSERT. The next request on that connection ran BEGIN/INSERT/UPDATE/COMMIT, and that COMMIT also committed the order the customer had been told failed. Production's logs fit this: 851 "Query read timeout" errors, 4 "current transaction is aborted" errors, and 513 phantom orders out of 857 503s.

## What I changed (not committed)
- **`db.js`:** added a 500 ms `statement_timeout`, which PostgreSQL enforces itself. It cancels the stuck statement and really aborts the transaction, so ROLLBACK works. `query_timeout` stays as a client-side backstop at 750 ms. I added a `rollbackAndRelease()` helper: a connection goes back to the pool only if ROLLBACK succeeds. Otherwise it is closed, so PostgreSQL aborts whatever was open and nothing on it can be committed later.
- **`server.js`, `placeOrder`:** uses that helper.
- **`server.js`, retries:** retrying with the same order id is now safe. If the order already exists with the same contents, the API answers 201 without taking stock again; if the contents differ, it answers 409. Before, a duplicate id got a 503 "please retry", and the retry got another 503. This covers the one case the main fix can't settle: a COMMIT that times out with an unknown outcome.
- **`sync.js`:** uses the same rollback-or-close helper.

## Evidence
The test was 60 s of production-shaped load on a local copy of the service, with the warehouse stub set to production's 1250 ms, before and after the fix:

| | requests | failed (503) | phantom orders | p95 | max |
|---|---|---|---|---|---|
| production | 18391 | 857 | 513 | 847 ms | 1816 ms |
| before | 1275 | 78 | **39** | 912 ms | 1068 ms |
| after | 1427 | 94 | **0** | 506 ms | 885 ms |

- **Before:** the failure mode reproduced; about half the 503s were committed anyway, as in production.
- **After:** every 503 in the log is PostgreSQL's own "canceling statement due to statement timeout". There are no "Query read timeout" or "transaction is aborted" errors, and all 31 sync runs succeeded. The worst latency is still under a second.
- **Retry check:** I posted the same order twice and got 201 both times with one row in the table. The same id with a different quantity got 409. I deleted the test row and put the stock back.

The 503 rate is about the same (6.6% vs 6.1%): orders still fail while the sync holds the inventory lock. They now really fail, so retrying is safe. The trigger itself, `sync.js` holding row locks for the whole warehouse call, is unchanged; its comment says that is deliberate. Moving the warehouse call out of the transaction would remove most of these 503s, but that needs your decision.

prodproxy's project memory is turned off, so `record_fix` couldn't save this fix.

FIX_STATUS: confirmed