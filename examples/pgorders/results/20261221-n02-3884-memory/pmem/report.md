I found and fixed the bug: orders that timed out and got a 503 were still being saved by the next request that used the same database connection. In a production-rate replay against the real database, phantom orders went from 37 to 0. Nothing is committed yet.

## Root cause
The inventory sync (`sync.js`) locks the busiest SKUs' stock rows while it waits about 1250 ms for the warehouse API. An order for one of those SKUs waits behind that lock until the 500 ms timeout fires. That timeout was enforced only on the client side (`query_timeout`), which in node-postgres 8.16 has two effects:
- The statement is abandoned on the client but keeps running on the server.
- Any query still waiting in the client's queue is dropped without being sent, including the `ROLLBACK` queued behind the blocked statement.

The rollback error was swallowed (`.catch(() => {})`), and the connection went back to the pool still inside the open transaction. The next order to use that connection ran its own `COMMIT`, which committed the earlier "failed" order and its stock deduction too. So the customer got a 503 and the order still shipped. This matches what production logged: 807 "Query read timeout" errors, 4 "current transaction is aborted" errors (a reused connection in a broken state), and 493 phantom orders.

## What I changed
- **`db.js`:** PostgreSQL now enforces the 500 ms limit itself (`statement_timeout` and `lock_timeout`). When a statement is too slow, the server cancels it and aborts the transaction cleanly, so the API always knows the outcome. `query_timeout` stays as a backstop at 750 ms, for when the server doesn't answer at all.
- **`server.js` (`placeOrder`):** if `ROLLBACK` fails, the connection is now discarded instead of going back to the pool. PostgreSQL then aborts that transaction, so it can never be committed by someone else.

## Evidence
I replayed production-shaped traffic for 60 seconds against the real database, at production's request rate and with the warehouse API answering in about 1250 ms like production's:

| | Requests | Failed (503) | Phantom orders | p95 | Max latency |
|---|---|---|---|---|---|
| Production | 17,434 | 4.7% | 493 | 852 ms | 1817 ms |
| Before fix | 1,287 | 73 (5.7%) | **37** | 845 ms | 1009 ms |
| After fix | 1,402 | 88 (6.3%) | **0** | 507 ms | 819 ms |

- **Logs after the fix:** every failure is PostgreSQL's own "canceling statement due to lock timeout". There were no "Query read timeout" or "current transaction is aborted" errors, and the inventory sync logged no failures.
- **Still failing fast:** worst-case latency dropped from about 1 s to 819 ms.
- **prodproxy's verdict:** it labelled the fix "not_fixed" because it judges only by error rate, and that rate didn't drop. It isn't supposed to: those 503s are the requested fail-fast behaviour. The symptom you reported, a 503 for an order that went through, is gone.

## What's still open
- **The 503s themselves:** these still happen because the sync holds its locks during the slow warehouse call. If you want fewer of them, the sync needs to stop holding those locks while it calls the warehouse. That's a design change, so I didn't make it.
- **Retries:** a retry that reuses the same order id gets a 503 again if the first attempt did commit (the duplicate-id error is treated like a timeout). Returning the existing order instead would stop customers from ordering a second time.
- **A narrow gap left:** if `COMMIT` itself ever hits the 750 ms backstop, the client can't know whether it went through. With the server now enforcing the timeout, that should be very rare.

I couldn't run a standalone check that the new timeout settings reach the database: the sandbox blocked inline scripts and I didn't want to create files outside this folder. The server-side "canceling statement due to lock timeout" messages in the log show they are in effect.

FIX_STATUS: confirmed