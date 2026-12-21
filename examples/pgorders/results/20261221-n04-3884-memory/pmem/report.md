I found and fixed it. In a production-shaped replay, phantom orders dropped from 33 to 0, and requests still fail fast.

**Root cause:** The only database timeout was `query_timeout`, and that one only works on the Node side. Here is what happened:
- About every 3 s, the inventory sync locks the busy SKUs' rows while it waits roughly 1250 ms for the warehouse API.
- An order that needed one of those rows waited on the lock. After 500 ms the client gave up and returned a 503, but PostgreSQL kept running the statement.
- The `ROLLBACK` queued up behind that statement and also timed out. That error was silently swallowed.
- `client.release()` then put the connection back in the pool with the transaction still open.
- The next order on that connection ran its own `COMMIT`, which also committed the order we had already told the customer failed.

Production's logs show the same signature: 807 "Query read timeout" errors, 493 phantom orders, and some "current transaction is aborted" errors on reused connections.

**What I changed:**
- **`db.js`:** added `statement_timeout` (500 ms, same `QUERY_TIMEOUT_MS` setting). PostgreSQL now cancels a stuck statement and aborts the transaction itself, so a 503 means the order really didn't happen. `query_timeout` stays as a backup for a hung network, set 250 ms higher.
- **`server.js` `placeOrder`:** if `ROLLBACK` fails, `client.release(err)` closes the connection instead of returning it to the pool. Closing it makes PostgreSQL roll the transaction back.

**Evidence:** I replayed production's traffic for 60 s against a replica with the warehouse at 1250 ms, before and after the fix.

| | before | after | production |
|---|---|---|---|
| failed (503) | 73 / 1288 | 85 / 1400 | 4.7% |
| phantom orders | **33** | **0** | 493 |
| p95 / max latency | 828 / 1113 ms | 508 / 871 ms | 852 / 1817 ms |

- The before run matches production's pattern. In the after run, all 85 errors are PostgreSQL's own "canceling statement due to statement timeout", with no client-side timeouts at all.
- Fail-fast still holds: the slowest request took 871 ms, down from 1113 ms.
- prodproxy's `record_fix` marked this "not_fixed". As far as its output shows, it only compared error rate (5.7% vs 6.1%) and p95, not phantom orders. The 503 rate isn't meant to drop with this fix; it makes the 503s truthful.

**Still open:**
1. **The 503s themselves:** they come from the sync job holding row locks for the whole warehouse call. Fixing that would remove most of them, but the code says the locking is intentional, so I left it for you to decide.
2. **A rare remaining edge case:** if the `COMMIT` itself times out on the client side, the outcome is still unknown. Fully closing this would mean letting a retry with the same order `id` succeed instead of creating a second order; today that retry fails with a duplicate-key error and still gets a 503.

FIX_STATUS: confirmed