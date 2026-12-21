I found the cause, fixed it, and checked the fix under load: no order that got a 503 was committed afterwards.

**Root cause.** The 500 ms limit was `query_timeout`, which only makes the Node client stop waiting; Postgres keeps running the statement. The trigger is `sync.js`: it locks the busiest SKUs' inventory rows while it waits for the warehouse API. An order for one of those SKUs then waits on the lock, and after 500 ms the client gives up and the API answers 503. The `ROLLBACK` that follows is queued behind the still-running statement and times out before it is ever sent; that error was silently swallowed. The connection then went back to the pool with the failed order's transaction still open. The next request to get that connection ran its own `BEGIN … COMMIT`, which also committed the earlier "failed" order, and it shipped. One log line showed this directly: a request failed with "current transaction is aborted", meaning it had picked up another request's transaction. It only happens when the warehouse is slow, which is why you couldn't reproduce it locally: the local stub answers in about 30 ms.

**What I changed**
- **`db.js`:** the timeout is now enforced by the server (`statement_timeout`, 500 ms), so Postgres cancels a slow statement and aborts its transaction. `query_timeout` stays as a backstop at 750 ms. A new helper, `releaseAfterError`, rolls back and reuses a connection only when the database itself reported the error. After a client-side timeout or a broken connection it closes the connection instead, and closing it makes Postgres abort the open transaction.
- **`server.js`:**
  - `placeOrder` uses that helper, so it never returns a connection with a transaction still open.
  - Retrying with the same order id is now safe. Before, a retry hit the duplicate-key error and got 503 again, which is likely what pushed customers to order again under a new id. Now, if the order already exists with the same contents it returns 201; with different contents it returns 409.
  - If `COMMIT` was sent but no answer came back, it checks whether the order was saved before reporting a failure.
- **`sync.js`:** uses the same helper.
- **`repro/`:** new scripts. `load.js` sends orders and counts any that got a non-201 answer but are in the database; `slow-warehouse.js` starts the warehouse stub with a slow, jittery response.

**Evidence** (warehouse slowed to 1200 ± 600 ms, 6 concurrent clients):

| | Orders | 503s | Committed despite 503 | Slowest response |
|---|---|---|---|---|
| Before | 3000 | 59 | **9** | 2247 ms |
| After | 3000 | 54 | **0** | 1026 ms |
| After | 5000 | 92 | **0** | 1018 ms |

- After the fix, every 503 in the log was the server's own "canceling statement due to statement timeout", and no 201 order was missing from the database.
- Requests still fail fast, now about 1 s at worst, where before the fix some took over 2 s.
- Manual checks:
  - Sending the same order twice gave 201 both times and took the stock once.
  - Reusing the id with a different quantity gave 409.
  - An unknown SKU gave 409 out of stock.

**Things to know**
- There are still 503s whenever the sync holds its locks while the warehouse is slow. That is the fail-fast behaviour you asked for; I didn't change how the sync locks.
- One rare case can't be fully closed: the `COMMIT` reply gets lost on the network and the order isn't visible yet when the server checks. The client can then still get a 503 for an order that went through. A retry with the same id now returns 201 and doesn't create a second order, but a customer who reorders under a new id would still get two.
- I removed the roughly 11,000 test orders from the dev database and put the stock back to 1,000,000,000 for every SKU. The orders table is empty again, as it was when I started.
- `repro/run.sh` is a wrapper I wrote but couldn't run here (it needed an approval), so it's untested. Delete it or treat it as a sketch.

FIX_STATUS: confirmed