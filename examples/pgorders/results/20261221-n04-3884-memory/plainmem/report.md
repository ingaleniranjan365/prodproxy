I found the cause and fixed it. I tested the fix against your dev database and it holds up. I haven't committed anything.

## Root cause
The database time limit (`query_timeout`, 500 ms) is enforced only on the Node side. When it fires, `pg` gives up waiting but the statement keeps running on the server, and any queued statement that also times out is silently dropped and never sent.

The trigger is the inventory sync. It holds row locks on the busiest SKUs while it waits for the warehouse API. When the warehouse is slow (more than about 1 s), this happens:
1. An order's stock UPDATE waits on that lock and times out, so the customer gets the 503.
2. Its ROLLBACK queues behind the stuck UPDATE, times out too, and is dropped.
3. The connection goes back to the pool with the transaction still open.
4. The next order that gets that connection sends COMMIT, which commits its own order and the "failed" one together.

That's why it's rare, and why it never shows up locally: the stub warehouse answers in 30 ms. The log has a matching sign: some fresh orders failed with "current transaction is aborted", which means they inherited another request's transaction.

## What I changed
- **`db.js`**:
  - The database server now enforces the time limit (`statement_timeout` = 400 ms). It cancels the slow statement itself, so ROLLBACK runs right away.
  - `query_timeout` stays at 500 ms as a backstop in case the server stops responding.
  - Added `idle_in_transaction_session_timeout` (10 s) as an extra safety net.
  - Added a `transaction(fn)` helper. It returns a connection to the pool only if the server confirmed COMMIT or ROLLBACK. Otherwise it closes the connection, so nobody can ever commit that open transaction.
- **`server.js`**: `placeOrder` uses the helper. Orders are also now safe to retry with the same id. A repeat of an order that already went through returns 201 without taking stock again; the same id with different contents returns 409. One case can't be fully settled within the time limit: a COMMIT that succeeds but answers late still gets a 503. With this change, a client that retries with the same id gets 201 instead of a duplicate. Before, that retry also returned 503, because of the duplicate-key error.
- **`sync.js`**: uses the same helper, since it had the same unsafe pattern. Its behaviour is unchanged.

## Evidence
My test scripts are in `scratch/`, which is untracked; delete it whenever you like.
- **Deterministic test** (`scratch/determ.js`): hold the sku-0 row lock for 1.5 s, send 4 sku-0 orders, then send 4 more orders on the pooled connections.
  - Original code: all 4 orders that got a 503 were committed, in 3 out of 3 runs.
  - Fixed code: none were committed, in 3 out of 3 runs.
- **Load test** (`scratch/load.js`, 400 orders per run, warehouse slowed to 1.2–2.5 s):
  - Original code: 12 of the 157 orders that got a 503 across 6 runs were actually committed. Slowest response 2.2 s.
  - Fixed code: 0 of the 248 orders that got a 503 across 6 runs were committed. Every order that got a 201 is in the database.
- **Fail-fast is better, not worse:**
  - An order stuck behind a lock now fails in about 420 ms instead of about 1020 ms.
  - Slowest response under load is about 840 ms, down from 2.2 s.
  - Orders that come in after the lock clears succeed straight away.
- **Backstop path** (`scratch/backstop.js`): with the server-side limit switched off, a statement ran past both the query and ROLLBACK time limits (fails after about 1 s, the same as the original worst case). The connection was closed, its insert never became visible, and 8 follow-up transactions committed normally.
- **Retries and stock:** retrying the same order returned 201 and took stock only once; different contents returned 409, and out-of-stock still returns 409. Afterwards, every SKU's stock plus its committed orders still adds up to the original amount, and no database sessions were left stuck mid-transaction.

**Still open:**
- **Sync locks:** the sync still holds row locks while it waits on the warehouse. That's why some orders still get (now truthful) 503s when the warehouse is slow. Locking only around the write would remove most of them, but it changes the sync's intended behaviour, so I didn't touch it.
- **Test data:** my test orders (about 5,700 rows, with matching stock taken) are still in the dev `orders_plainmem` database. I didn't delete them without asking.

FIX_STATUS: confirmed