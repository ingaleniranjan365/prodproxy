I found the cause, reproduced it, and fixed it. With the fix, none of the orders that got a 503 were stored, and requests still answer within about 1 s.

## Root cause
The 500 ms "fail fast" timeout (`query_timeout` in `db.js`) only made the Node side stop waiting. The query itself kept running in PostgreSQL, inside a transaction that stayed open.

The slow case comes from `sync.js`: it keeps the `sku-0..2` inventory rows locked while it waits for the warehouse API. When the warehouse is slow (over ~1 s), an order's `UPDATE inventory` waits on that lock and times out on the Node side, and the API returns 503. The `ROLLBACK` then also times out while still in pg's queue, and pg drops it without ever sending it. The connection goes back to the pool still inside the open transaction, with the order row already inserted. The next request on that connection runs `BEGIN … COMMIT`, which commits the "failed" order too. The order ships, and if the customer retries, they get two.

It only happens when the warehouse is slow, which is why you couldn't see it locally: the local warehouse stub answers in ~30 ms.

## What I changed
- **`db.js`:** the timeout is now enforced by PostgreSQL itself (`statement_timeout`, still 500 ms). PostgreSQL cancels the slow statement and the transaction is definitely aborted. `query_timeout` stays only as a backstop at 1000 ms, for a database that doesn't answer at all.
- **`db.js`:** added `idle_in_transaction_session_timeout` of 10 s, so a session can't hold locks indefinitely while idle in a transaction. This also means a sync whose warehouse call takes over 10 s is now aborted rather than blocking orders.
- **`server.js`:**
  - If PostgreSQL answered with an error, the code rolls back and reuses the connection as before.
  - If it didn't answer (backstop timeout or broken connection), the connection is closed instead of going back to the pool. Closing it makes PostgreSQL abort the transaction.
  - A retry with the same order id that is already stored with the same contents now returns 201 instead of 503, so retries can't fail forever or take stock twice. The same id with different contents gets 409.
- **`sync.js`:** same rule for releasing connections.
- **`repro/`:** test scripts:
  - `load.js` checks every API answer against the database.
  - `slow-warehouse.js` runs the warehouse stub slowly.
  - `stall-proxy.js` and `server-via-proxy.js` simulate the database not answering.
  - `run.sh` is an all-in-one runner I couldn't get permission to run, so it's untested; delete it if you don't want it.

Nothing is committed.

## Evidence
All runs used the warehouse stub slowed to ~1.5 s, with 8 concurrent clients:

| Run | Orders | 201 | 503 | Got 503 but stored | Max latency |
|---|---|---|---|---|---|
| Original code | 1500 | 1482 | 18 | **4** | 1179 ms |
| Fixed code | 3000 | 2956 | 44 | **0** | 1027 ms |
| Fixed, database replies stalled 1.5 s by the proxy | 1500 | 1492 | 8 | **0** | 1016 ms |

- **Fixed run:** the 503s now log `canceling statement due to statement timeout`. Stock taken for `sku-0..2` matched the stored orders exactly (1978/1978, 1979/1979, 1981/1981).
- **Stalled-database run:** the backstop fired 4 times, those connections were closed, and the API kept working.
- **Retry check:** posting the same order twice gave 201 both times and took stock once. A different quantity under the same id gave 409, and out of stock still gives 409.

Two things to know:
- **Shared port:** my first stalled-database run hit port 8091, which another process on this machine was already using. My server failed to start, so those 1500 test POSTs (ids starting `r…`) went to that process and got 200s. I left it alone, but if it's another copy of this API, it now has those test orders.
- **Still in place:** `sync.js` still holds the row locks while it waits for the warehouse, so the API returns 503 whenever the warehouse is slow. Those answers are now accurate; reducing them means changing how the sync locks rows, which is a design decision for you.

FIX_STATUS: confirmed