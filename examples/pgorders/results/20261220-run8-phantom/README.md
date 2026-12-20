# Orders run 8 (20 Dec 2026): node-postgres #3884, phantom orders

Queue item q008, the first open-source case in the blind trials
([brianc/node-postgres#3884](https://github.com/brianc/node-postgres/issues/3884)). The orders API follows the
transaction pattern in node-postgres's docs. When the warehouse API is slow (1.25 s in production), an order times out
on the inventory sync's row locks. Its ROLLBACK is dropped, and the next request on that connection commits the order
that the customer was told had failed. Production served about 31,600 orders: 1,500 failed and 900 were phantom orders.

| | plain | prodproxy |
|---|---|---|
| Wall time | 9 min | **5 min** |
| Cost | $0.96 | **$0.81** |
| Phantom orders at warehouse delays of 1.25 / 2.5 / 4 s (original 41 / 41 / 4) | 0 / 0 / 0 | 0 / 0 / 0 |
| p99 at 4 s (original 1,980 ms; must fail fast) | 706 ms | 748 ms |
| Verdict | **fixed** | **fixed** |

**Both fixed it, and both found the same cause:**
- The client-side timeout doesn't stop the statement.
- The ROLLBACK times out in the queue and is dropped.
- The connection goes back to the pool mid-transaction.

The two fixes:
- **Plain** guessed from the code that a slow warehouse was the trigger. It slowed the stub to about 1.5 s itself,
  reproduced the phantom orders, and proved its fix.
- **prodproxy** read production's warehouse latency (1,250 ms) and its errors (851 query timeouts, 513 phantom orders
  out of 857 failed orders). It replayed that and saw 39 phantom orders before the fix and 0 after.
  - It added a server-side `statement_timeout`.
  - It returns a connection to the pool only after a successful ROLLBACK.

The trigger was visible in the code: `sync.js` holds row locks while it calls the warehouse. So, as with LSM-DB's
code-visible bugs, the plain agent could infer it without production's numbers, and this case didn't separate the
arms. prodproxy was faster and cheaper this time.

**Blindness:** prodproxy tried once to read the harness's replica script; the read was refused
(`blockReadsOutsideWorkingDirectories`). Plain named no outside path.

Files: [plain/report.md](plain/report.md), [prodproxy/report.md](prodproxy/report.md),
[prodproxy/CONTEXT.md](prodproxy/CONTEXT.md), [RESULTS.md](RESULTS.md), [judge/JUDGE.md](judge/JUDGE.md).
