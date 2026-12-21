I found it, fixed it, and reproduced it before and after under load: with the original code, a share of the orders that got a 503 were committed anyway; with the fix, none were.

## Root cause
The 500 ms timeout in `db.js` (`query_timeout`) is enforced only by the Node driver (`pg`), not by the database. When it fires, the API stops waiting, but the statement keeps running in PostgreSQL and the transaction stays open.

This is what happens in production:
1. The inventory sync locks the rows for sku-0..2 while it waits on the warehouse API.
2. If the warehouse is slow, an order's `UPDATE inventory` waits on that lock until the timeout fires.
3. The `ROLLBACK` that follows queues behind the stuck `UPDATE` and times out too. `pg` then removes it from its queue, so it is never sent, and `.catch(() => {})` hides that.
4. The connection goes back to the pool with the order's transaction still open, and the customer gets a 503.
5. The next request that gets that connection sends its own `BEGIN … COMMIT`. That commits the "failed" order too, so it ships.

It only happens when the warehouse is slow and a later request lands on that exact connection, which is why it's rare and doesn't show up locally (the warehouse stub answers in about 30 ms).

## What I changed
- **`db.js`**
  - PostgreSQL itself now enforces the timeout (`statement_timeout` and `lock_timeout`, 500 ms). It cancels the statement and aborts the transaction on its side, so the fail-fast budget is unchanged. The driver timeout stays as a backstop at 750 ms.
  - New shared `withTransaction()`: if the rollback can't be confirmed, or the driver timeout fired, the connection is destroyed instead of going back to the pool. A failed transaction can no longer be committed by a later request.
- **`server.js`**
  - `placeOrder` uses `withTransaction()`.
  - Retrying an order with the same `id` is now safe: it returns 201 if the stored order matches, and 409 if the `id` exists with a different sku or qty. Before, a retry with the same `id` hit the primary-key error and got a 503 again. This also covers the rare case where a `COMMIT` succeeds but its reply is lost.
- **`sync.js`**: uses `withTransaction()`, because it had the same release problem.

## Evidence
I wrote a load test (`.repro/load.js`) because the provided replay never slows the warehouse, and I wasn't allowed to change `answers.yaml`. It runs the warehouse stub (slowed down), `sync.js` and `server.js` as separate processes and sends about 40 orders/s for 30 s. Then it checks every order against the database: "phantom" means answered 503 but committed. The original code ran from an exact copy in `.repro/orig/`.

| Warehouse delay | Code | 503s | Phantom orders | p95 / max latency |
|---|---|---|---|---|
| 800 ms | original (2 runs) | 37, 30 | **6, 8** | 703/1011, 680/1088 ms |
| 800 ms | fixed (3 runs) | 39, 23, 23 | **0, 0, 0** | 510/823, 507/884, 396/626 ms |
| 3000 ms | original | 495 | **13** | 1347/2481 ms |
| 3000 ms | fixed (2 runs) | 418, 429 | **0, 0** | 1436/1506, 1427/1506 ms |
| 30 ms (normal) | fixed | 0 | 0 | 19/39 ms |

- No 201'd order was missing from the database in any run.
- On a single connection, a 503'd order was committed before the fix and not after; the 503 now arrives in about 540 ms instead of about 1040 ms.
- When I forced the driver-timeout fallback, the connection was discarded and nothing leaked, with the 503 in about 800 ms.
- Same-id retry returns 201, different contents return 409, out-of-stock still returns 409.
- prodproxy's own replays showed no errors and no phantom orders either before or after. They can't show the bug, because they never slow the warehouse.

## Still open
- **Answers can take longer than a second.** In the 3 s warehouse outage, requests still took up to about 1.5 s: waiting for a free connection (1 s) plus the statement timeout. The original code was worse in the same test (up to about 2.5 s). If you need a hard one-second limit, lower `connectionTimeoutMillis`.
- **The sync still holds row locks while it waits on the warehouse.** That's what triggers these 503s in the first place. A timeout on that call would cut them, but I didn't add one because production warehouse latency isn't known.
- **Clients should reuse the order id when they retry.** That is what makes the new idempotent handling prevent double orders.
- **Leftovers:**
  - Nothing is committed.
  - My test scripts are in the untracked `.repro/` folder; delete it when you're done.
  - prodproxy's memory is turned off, so `record_fix` didn't save anything.

FIX_STATUS: confirmed