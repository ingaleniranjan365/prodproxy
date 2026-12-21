I found and fixed it: after a Redis failover, the service keeps writing over its old connection to the server that was just demoted to a replica. With the fix, failovers in my local test produced zero errors, and normal request latency is unchanged.

**Root cause.** During maintenance, the managed Redis fails over: the old primary becomes a replica, and the primary endpoint's DNS is moved to the new primary. DNS only affects new connections. ioredis keeps its existing connection open, and that connection is still attached to the old node, which now rejects every write with `READONLY`. ioredis doesn't treat a Redis error reply as a reason to reconnect unless told to (`reconnectOnError` is off by default). So every write fails until that connection drops for some other reason, which is the "minutes, then it clears up" pattern. Locally there is only one Redis and no failover, so it never shows.

**What I changed.** One file, `server.js`: I added a `reconnectOnError` handler to the Redis client.
- **On a `READONLY` error:** the client reconnects, which looks up the endpoint again and reaches the new primary, then resends the rejected command. A rejected write was never executed, so resending it can't apply it twice.
- **Cap:** if the endpoint still points at the old node, each reconnect lands there again. Requests are held and resent for at most 10 seconds. After that the client keeps reconnecting but fails requests with the error instead of leaving them hanging, and recovers as soon as the endpoint moves.
- **Normal path:** nothing changes. The handler only runs when Redis returns an error.

**Evidence.** I reproduced it locally with two Redis servers (primary and replica) behind a small proxy that acts like the managed endpoint: new connections go to the current primary, existing ones stay put. I sent constant add-to-cart traffic with 4 concurrent clients, then triggered a failover. To check that no write was lost or applied twice, I compared the successful responses with the quantities actually stored in Redis.

| Scenario | Successful | Failed | Stored total |
|---|---|---|---|
| Original code, failover | 3,990 | 16,231 `READONLY` 500s, no recovery | – |
| Fixed, failover, no DNS delay | 14,389 | 0 | 14,389 (exact) |
| Fixed, failover, 3s DNS delay | 13,666 | 0 | 13,666 (exact) |
| Fixed, failover, 14s DNS delay (tests the cap) | 13,056 | 108 | 13,059 |

- **No DNS delay:** the slowest request took 276 ms.
- **3s DNS delay:** requests waited up to about 3.5s, then succeeded.
- **14s DNS delay:** requests were held for 10s, failed with `READONLY` until the endpoint moved, then recovered. The stored total is 3 above the successes because those 3 requests got their increment saved but failed on the follow-up expiry update. Nothing was applied twice.
- **Speed without failover:** two back-to-back rounds each, original vs fixed: p50 3ms for both, p99 7–8ms vs 6–8ms.

**Limits and leftovers.**
- **Simulation only:** this was tested against a local stand-in for the managed service, not the real one in production.
- **Existing two-write gap:** adding an item is two separate Redis writes (increment, then set expiry). If the second fails, the item is still added but the user gets a 500. The original code has this gap too; I left it alone.
- **Files to delete:** I couldn't delete two leftovers without your approval. Please remove `.repro/` (my test scripts) and `dump.rdb` (written by the test replica) from the project folder.

FIX_STATUS: confirmed