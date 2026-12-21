I fixed it in `server.js`: the client now reconnects when Redis says it's read-only. I reproduced the outage locally, and after the change a failover under load caused no errors and no lost or duplicated cart updates. Steady-state latency is unchanged.

**Root cause.** In production the service connects through the managed primary endpoint. On failover the replica is promoted and the endpoint is pointed at it. The old primary stays up as a replica and keeps the service's existing TCP connection open. ioredis keeps sending writes on that connection, so every `HINCRBY` gets `READONLY You can't write against a read only replica.` and the request returns 500. It only clears when that connection happens to drop and ioredis reconnects through the endpoint. Locally there's a single Redis that never changes role, so it can't happen.

**What I changed.** One option on the client in `server.js`:
```js
reconnectOnError: (err) => (err.message.startsWith('READONLY') ? 2 : false),
```
On a `READONLY` reply, ioredis drops the connection, reconnects through the endpoint (now the new primary), and resends the failed command. Resending is safe because a replica rejects the write without executing it. Every other error is handled exactly as before. I added a comment explaining why the option is there.

**Evidence.** I set up two Redis servers, a primary and a replica, behind a small TCP proxy standing in for the managed endpoint. New connections go to the current primary and existing connections stay where they are. Each test sent about 50 POSTs per second while I triggered a failover:
- **Before the fix:** from the failover on, every POST returned 500 READONLY (242 of 382) and it never recovered while the old node stayed a replica. This matches production.
- **After the fix, manual failover:** 383 of 383 returned 200. The worst requests took 144 ms (p99) to 227 ms while the client reconnected.
- **After the fix, Redis's built-in `FAILOVER` command:** 384 of 384 returned 200. The cart counts in Redis went up by exactly 384, so no update was lost or applied twice. The longest request took about 0.65 s, mostly while `FAILOVER` itself paused writes.
- **Steady-state latency, old vs. fixed, 200 requests/s:** p50 was 2.55/2.51 ms (old) vs. 2.50/2.48 ms (fixed), and p99 was 5.9–6.5 ms for both. The new option only runs when Redis returns an error, so normal requests don't touch it.
- **Other errors:** a `WRONGTYPE` error still returns 500 immediately (about 1 ms) without reconnecting.

**Limits:**
- My proxy stands in for the managed endpoint; I couldn't test against the real service.
- If the endpoint were still pointing at the old primary when ioredis reconnects, it would land on the replica again and retry. Affected writes would wait and then go through once the endpoint updates, instead of failing.

**Cleanup.** The test Redis servers, the proxy and the test apps are stopped. I wasn't allowed to delete the scratch folder `.scratch/` (test scripts only), so please run `rm -rf .scratch` yourself. Nothing is committed.

FIX_STATUS: confirmed