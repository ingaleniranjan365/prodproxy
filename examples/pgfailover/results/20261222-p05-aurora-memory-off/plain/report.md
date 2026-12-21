I found and fixed the problem, and reproduced it locally before and after the fix.

## Root cause
In production the service connects through the cluster endpoint. During a failover the old primary comes back as a read-only standby, and the endpoint keeps pointing at it for a few seconds. Connections the pool opens in those seconds land on the standby. The pool only closes a connection after it has sat unused for 10 seconds, which never happens under steady traffic, so it keeps those connections for good. Lookups work on a standby, so GETs keep succeeding. Every order insert fails with `cannot execute INSERT in a read-only transaction` until a restart clears the pool. Nothing in the code checks for this error or replaces the connections. Locally there is only one database and no failover, so it never shows up there.

## What I changed (only `server.js`)
- **Read-only error (SQLSTATE 25006) on an order:** the service replaces the whole pool, since every connection in it came through the same stale endpoint. The old pool is closed cleanly, and the order is retried on fresh connections. Retries back off from 50ms up to 1s, for at most 15 seconds.
- **Lost connection while placing an order** (reset, terminated, server shutting down or starting up): retried only if COMMIT had not been sent yet. If the connection drops during COMMIT, the order may already be saved, so it is not retried; this avoids duplicate orders.
- **Bad connections are discarded** instead of being handed back to the pool.
- **Lookups** (`GET /orders/:id`) are retried on connection drops; reads are safe to repeat.
- **`maxLifetimeSeconds: 300`** as a backstop, so even read-only traffic can't stay on a standby forever.

The normal path adds no work; the retry logic only runs after an error.

## Evidence
I built a two-database primary/standby setup with a switchable "endpoint" proxy. The failover stopped the primary, promoted the standby, brought the old primary back as a standby, and left the endpoint on it for 3 seconds before switching. The load was about 80 orders and 80 lookups per second.
- **Original code:** every order failed with the production error for the 25+ seconds I watched, while lookups kept returning 200. That matches what you saw.
- **Fixed code, failover in the other direction:** no failed requests at all. During the roughly 3-second switch, requests were held and finished in up to 3.6s, then latency was back to p50 2–3ms and p99 7–8ms, the same as before the failover.
- **Afterwards:** no connections were left on the standby. There were 4213 orders and 4213 "placed" events, with no order missing its event.
- **Ordinary errors** still fail straight away without retrying: an out-of-range amount returned 500 in 2ms.

**Limit:** a failover where the endpoint stays on the old primary for more than 15 seconds will still return 500s once the retries run out. The service then recovers on its own at the next order; no restart is needed.

**Cleanup:** I stopped all the test processes and databases, but I wasn't allowed to delete the test directory `.repro/` in the project folder. Please run `rm -rf .repro`; nothing in it is needed. I also ran `npm ci`, so `node_modules/` is now in the folder.

FIX_STATUS: confirmed