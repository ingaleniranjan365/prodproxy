I fixed it in `server.js`: under the same replayed maintenance, adding items to carts went from 1,492 READONLY errors to none, and requests got no slower. I haven't committed anything.

**Root cause:** The service opens one long-lived Redis connection through the primary endpoint, which is a DNS name. During the engine upgrade, the provider promotes the replica (node-002) to primary and demotes the old primary (node-001) to a replica. The service's open connection stays on node-001, so every write gets `READONLY`. Two things keep it from recovering on its own:
- The endpoint went on pointing at node-001 for about 90 seconds after the failover, so even a fresh connection would have landed on the replica.
- The errors only stop when node-001 restarts and drops the connection, about 110 seconds after the failover.

Production's log matches this exactly: errors from 10:09:21 (failover) to 10:11:11 (node-001 restart). It doesn't happen locally because a single local Redis never fails over.

**What I changed (`server.js` only):**
- When a write gets `READONLY`, the service opens a fresh connection through the endpoint and asks the node it reaches for its role (`ROLE`). If that node is a replica, it reads the replica's own record of where the primary is and checks that node really is the primary. Then it points the shared client there and retries the write.
- Retrying is safe: Redis doesn't apply a command it rejects with `READONLY`, so an item can't be added twice.
- Concurrent failing requests share one lookup, and the search is bounded (about 1s of retries) to cover the failover itself.
- If the direct connection to a node later drops, the service goes back to using the endpoint.
- Normal requests run exactly as before, so they pay no extra cost.

**Evidence** (prodproxy replica of the two-node managed Redis, replaying production's traffic and its recorded maintenance: failover at 15s, 90s endpoint lag, old primary restart at 125s):

| | Requests | Failed writes | Error rate | p50 / p95 / max |
|---|---|---|---|---|
| Production | 8,790 | 1,493 (READONLY) | 17.0% | 1.9 / 2.9 / 198 ms |
| Before fix | 4,928 | 1,492 (READONLY), from 15.1s to 124.9s | 30.3% | 2 / 4 / 199 ms |
| After fix | 8,776 | 0 | 0% | 1 / 2 / 149 ms |

- **"After" log:** after startup, there is exactly one line: `redis node was a replica; now using the primary at 127.0.0.1:6432`, written the moment the failover happened. No errors follow it.
- **Short "before" run:** it sent fewer requests (4,928 against about 8,800) for reasons I didn't track down. It still covered the whole failure window and reproduced production's error count almost exactly.

**Limits:**
- I only tested one failover. A second failover while the service is connected directly to a node, and the case where that node drops, are handled in the code but weren't exercised.
- The fix relies on the replica reporting an address for the primary that the service can reach. That was true in the replica; it should be true in production too, but I couldn't check it there.

FIX_STATUS: confirmed