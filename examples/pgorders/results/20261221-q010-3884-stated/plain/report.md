I found and fixed the bug. Under load it reproduces reliably, and with the fix not one order that got a 503 was committed.

## Root cause
The 500 ms `query_timeout` is enforced only by the Node client. When it fires, the client returns an error, but the statement keeps running in PostgreSQL. The slow statement is the order's `UPDATE inventory`: it waits on rows that `sync.js` keeps locked while it waits for the warehouse API.

After the timeout, `placeOrder` queues a `ROLLBACK` behind the still-running `UPDATE`. If the lock is held 500 ms longer, the `ROLLBACK` also times out. The client then drops it from its queue without ever sending it, and the `.catch(() => {})` hides that failure. The connection goes back to the pool still inside the failed order's open transaction. The next request on that connection sends `BEGIN` (ignored, since a transaction is already open), does its own work and `COMMIT`s, which commits the "failed" order as well.

So the order is shipped even though the customer got a 503. You can't reproduce it locally because the stub warehouse answers in about 30 ms; it needs the real warehouse to be slow for more than about a second.

## What I changed
- **`db.js`**: added a server-side `statement_timeout`, 400 ms by default, or `query_timeout − 100` (can be set with `STATEMENT_TIMEOUT_MS`). PostgreSQL now cancels the slow statement itself, so the error arrives in order on the connection and the `ROLLBACK` really runs. The client-side `query_timeout` stays as a backstop for a database that stops answering entirely.
- **`server.js` `placeOrder`**: a connection only goes back to the pool when its state is known.
  - If PostgreSQL returned an error or the order was out of stock, it rolls back as before.
  - If the failure had no answer from the server (client timeout, network error) or the `ROLLBACK` failed, the connection is closed instead of reused. PostgreSQL then rolls back that transaction.
- **`server.js` handler**: a retry with the same order id used to hit the primary key and get "503, please retry" forever. Now it returns 201 if that order was already recorded with the same sku and qty, and 409 if the id was used for a different order. This covers the one case no timeout can settle: the `COMMIT` reply getting lost.

## Evidence
I ran a load test of 400 orders from 8 parallel clients, with the stub warehouse slowed to 1.5 s ± 0.75 s and the sync running every 1 s. Each row is 3 runs:

| | 503s | 503s that were committed anyway | slowest response |
|---|---|---|---|
| Original code | 128–257 | **9–18 per run** | 2.2–2.4 s |
| Fixed | 60–179 | **0** | ≤ 0.86 s |
| Fixed, client-side timeout only (2 runs) | 76–86 | **0** | ≤ 1.12 s |

- The original run's log shows `current transaction is aborted, commands ignored…`, which is direct proof that a pooled connection was reused mid-transaction.
- After the runs, stock taken equalled quantity ordered for every SKU.
- Quick checks returned the expected codes: new order 201, same-id retry 201, reused id 409, out of stock 409, GET 200/404.
- The fix makes requests fail faster than before: the slowest dropped from over 2 s to under 0.9 s.

**Caveats:**
- **503s still happen** when the warehouse is slow, because the sync job holds the stock-row locks during the warehouse call (by design, per its comment). They are now real failures, but how many there are depends on the warehouse. Adding a timeout to that warehouse call, or not holding the locks during it, would cut them; I didn't change the sync's behaviour.
- **The sync job now gets the server-side timeout too**, since it shares `db.js`. Under this load it sometimes logs `inventory sync failed: canceling statement due to statement timeout`. The original code's sync failed under the same load too, with client-side timeouts.
- **Customers who reorder under a new id can't be deduplicated.** That needs the client to retry with the same order id.

Nothing is committed. My scratch test scripts are in the untracked `.repro/` folder; deleting it needed your approval, so it's still there. I removed my test orders from the database and reset the stock I'd touched.

FIX_STATUS: confirmed