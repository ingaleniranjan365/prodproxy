I fixed it in `server.js`. Through two simulated failovers under steady load, the fixed service failed 0 of 1535 and 0 of 1350 order placements; the original code failed most orders after the same failover.

**Root cause.** In a failover, the old primary is restarted as a read-only standby. For a few seconds the cluster endpoint (DNS) still sends new connections to it. The service's pool reconnects during that window and lands on the standby. `placeOrder` then always released its connection back to the pool with a plain `client.release()`, even when the INSERT failed with `25006 read_only_sql_transaction`. So the pool kept those standby connections indefinitely. Reads still work on a standby, which is why lookups kept working; writes on those connections failed until a restart emptied the pool. Locally there's only one database and no failover, so it never shows up there.

**What I changed (`server.js` only; `package.json` and `node_modules` untouched):**
- **Every pooled connection gets a sequence number.** If one hits `25006`, it is closed rather than returned to the pool. Every connection opened before it is closed the next time it's checked out, instead of being reused.
- **Other connection-level failures are also closed rather than reused.** That covers network errors, SQLSTATE class 08, and the server shutting down or still starting (57P01–57P03).
- **Retries during a failover.** Both endpoints retry on a fresh connection, with backoff, for up to 20 s (`DB_FAILOVER_RETRY_MS`). An order is only retried if the failure came before COMMIT was sent, when nothing has been written yet. A failure during COMMIT is not retried, so an order can't be duplicated.
- **Ordinary query errors behave as before.** For example, an out-of-range amount still returns a 500 straight away, with no retry.
- **Normal requests do no extra work.** No added queries, health checks or reconnects; the only cost is one number comparison per checkout.

**Evidence.** I built a test setup: a primary plus a streaming standby, and a TCP proxy standing in for the cluster endpoint. In each failover I stopped the primary, promoted the standby and restarted the old primary as a standby. The proxy kept sending new connections to the old node for about 4 s before switching, like a DNS TTL.

| | Placing orders | Lookups |
|---|---|---|
| Original code | 1244 of 1929 failed with `cannot execute INSERT in a read-only transaction`. About half were still failing 15 s after the endpoint switched, until the run ended. | All worked |
| Fixed, failover 1 | 1535 of 1535 succeeded | All worked |
| Fixed, failover 2 (same process) | 1350 of 1350 succeeded | All worked |

- **Pause during the failover:** with the fix, the slowest request took about 7 s, while there was no writable database to reach. Then traffic returned to normal.
- **No duplicate or lost orders:** 9862 orders and 9862 events, each order with exactly one event.
- **Speed in normal operation:** steady-state p50 was about 2.9–3.4 ms for both versions. 500 sequential place-plus-lookup requests opened 0 new connections in each version.
- **Local dev database:** still works with the default settings. That check wrote one test order (`devcheck`, id 1) into it.

**Limits:**
- I couldn't test against your provider's actual cluster, so how quickly its endpoint moves to the new primary is untested. If it takes longer than about 20 s, orders placed during that window will still return 500. The service recovers by itself afterwards, without a restart. `DB_FAILOVER_RETRY_MS` changes that limit.
- The fix only notices a demoted node when a write fails. If the service only did lookups, it would keep reading from the standby, which is still receiving updates from the new primary.

**Leftovers:** I wasn't allowed to delete `.ftest/` (the test databases, already stopped, plus the test scripts). Please remove it with `rm -rf .ftest`. Nothing is committed yet.

FIX_STATUS: confirmed