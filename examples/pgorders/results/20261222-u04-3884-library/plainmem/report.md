I found and fixed the cause, and the fix works under load, but I'm marking this unconfirmed because one narrow case is still open (point 2 under "Still open").

**Root cause.** `query_timeout` in node-postgres only stops the client waiting; the query keeps running on the server. Here is what happens to an order when the inventory sync holds row locks for more than about 1 s (it keeps them locked while the warehouse API answers slowly):

1. The order's `UPDATE inventory` waits on the lock and times out after 500 ms. The API returns a 503.
2. The `ROLLBACK` in the `catch` queues behind the stuck `UPDATE`. It times out too, and the library silently drops it without ever sending it.
3. The `.catch(() => {})` hides that, and `release()` puts the connection back in the pool with the order's transaction still open.
4. The next request gets that connection. Its `BEGIN` is ignored because a transaction is already open, and its `COMMIT` commits both orders. So the "failed" order ships, and the customer's retry makes a second one.

It's rare because the warehouse has to be slow, which is why it didn't show up locally. Each request's waits could also add up past 2 s, which broke the "fail fast" rule.

**What I changed**
- **`node-postgres/packages/pg/lib/client.js`:** a new opt-in Client/Pool option, `destroyOnQueryTimeout` (default `false`, so nothing changes for anyone who doesn't set it). When a query that has already been sent times out, the client closes its connection:
  - The timed-out query still fails with `Query read timeout`, as before.
  - Queries queued behind it, such as the `ROLLBACK`, fail immediately.
  - The pool throws the connection away on release instead of reusing it.
  - PostgreSQL rolls back the open transaction when the connection closes.
  - A query that times out before it was sent is just removed from the queue, as before.
  - The close is deliberate, so it raises no unhandled `'error'` event.
- **`packages/pg/test/integration/client/query-timeout-destroy-tests.js`:** 5 new tests.
- **`docs/pages/apis/client.mdx`:** documents the option and the trap it avoids.
- **`db.js`:** `destroyOnQueryTimeout: true`, plus a one-line comment. Nothing else in the service changed.

**Evidence**
- **Reproduction:** with the warehouse stub slowed to about 1.1 s (±0.4 s) and the sync running, I sent orders and compared the API's answers with the `orders` table:

  | | Orders sent | 503 but committed | Slowest response |
  |---|---|---|---|
  | Without the fix | 1500 / 3000 / 3000 | 4 / 25 / 20 | about 2.4 s |
  | With the fix | 1500 / 3000 / 3000 | 0 / 0 / 0 | 1.06–1.09 s |

  - Without the fix, the server log also showed `current transaction is aborted` errors, which confirms connections were going back to the pool mid-transaction.
  - With the fix, every 201 order was in the database, the only errors were the expected timeouts, the sync never failed, and no database sessions were left over.
- **Library tests:** all 5 new tests pass. With the option switched off, the main test fails where production does: the `ROLLBACK` times out instead of failing at once.
- **Full pg suite:** 106 files, 4 failures, none of them from this change:
  - Two SSL tests fail because the dev server has no SSL.
  - A pgpass password test fails, which looks like an environment issue.
  - `gh-issues/1105` (`statement_timeout`, 5000 round trips) hit its 5 s limit.

  With the option off, the new code is never reached, and none of those tests turn it on.

**Still open**
1. **Fail fast:** the slowest response was about 1.09 s, within "about a second" but not strictly under it. The pool wait (`connectionTimeoutMillis: 1000`) plus a query timeout can still add up a little past 1 s.
2. **A slow `COMMIT` can still give a false 503.** If the `COMMIT` itself takes longer than the timeout, the server may have committed even though the customer gets a 503. No client library can know the outcome in that case. It didn't happen in these tests, because here only the `UPDATE` waits on locks, but it is the same symptom as the ticket. Closing it needs retries to reuse the same order id, which would require API or client changes this ticket ruled out.

**Cleanup**
- I couldn't delete my scratch harness: `rm` and git needed approval in this session. Please run `rm -r .scratch` in the project folder.
- The load runs left test orders (ids starting with `r1797911…`) in `orders_plainmem`.
- The pg-native client doesn't support the option; the docs say so.

FIX_STATUS: unconfirmed