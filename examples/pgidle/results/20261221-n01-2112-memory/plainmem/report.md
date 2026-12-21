The cause is the load balancer silently dropping database connections that sit unused for a few minutes. I fixed it in `server.js` and showed the fix works against a simulated load balancer; normal request speed is unchanged.

## Root cause
The pool kept unused connections open for 5 minutes (`idleTimeoutMillis: 300000`) and had TCP keepalive off. Cloud TCP load balancers silently forget a connection that has carried no traffic for a while; Azure's default is 4 minutes and AWS NLB's is 350 s. After a quiet spell longer than that, the pool still treats its connections as live. The next query goes out on one, the load balancer rejects it with a reset, and node-postgres reports `Connection terminated unexpectedly`. Each stale connection breaks one request, so up to 5 fail (the pool size) and the rest succeed. You can't reproduce it locally because there is no load balancer between the app and the database.

## What I changed (`server.js` only)
1. **`keepAlive: true`, `keepAliveInitialDelayMillis: 30000`**: the operating system sends small keepalive packets on unused connections. Cloud load balancers count these as traffic, so connections stay valid and warm, and a quiet spell doesn't cost a reconnect.
2. **`idleTimeoutMillis: 200000`** (was 300000): connections are retired before the shortest common load balancer timeout, in case keepalives aren't honoured somewhere on the path.
3. **`queryWithRetry`**: if the account lookup fails with a connection-level error, it is retried on a fresh connection, up to pool size + 1 attempts. This is safe because the lookup only reads. The pool already discards the dead connection, and successful requests take exactly the same path as before.

## Evidence
I put a fake load balancer in front of the dev database. It forgets a connection after N seconds with no traffic, then answers the next packet with a reset. The test client sends bursts of 8 parallel requests, waits, then sends more.
- **Original code, 240 s load balancer timeout, 270 s quiet spell:** the first 5 requests after the quiet spell returned `500 {"error":"Connection terminated unexpectedly"}` and the other 3 returned 200. That is the production symptom.
- **Fixed code, same test:** all 16 requests after the quiet spell returned 200 with no retries, because the connections had already been retired at 200 s.
- **Fixed code, 4 s load balancer timeout** (so every pooled connection is dead): all requests returned 200. In the parallel burst, the 5 failures were each retried once and succeeded (about 22 ms). A single request that ran into all 5 dead connections in a row still returned 200, in 13 ms.
- **Keepalive is really applied:** at runtime, pg's socket called `setKeepAlive(true, 30000)`. My fake load balancer can't see keepalive packets, so the test above doesn't exercise item 1; that it keeps real cloud load balancers alive is documented behaviour, not something I measured.
- **No slowdown:** I timed 2000 back-to-back requests against each version, twice: middle latency (p50) was 2.18/2.23 ms before and 2.18/2.09 ms after, and the slowest 1% (p99) was 6–8 ms for both. A 404 still returns 404.

## Caveats
- I don't know your load balancer's actual idle timeout. If it's under about 200 s, lower `idleTimeoutMillis` to match; the retry covers the gap until then. I saved this assumption to memory.
- My test scripts are still in `.repro/` because I wasn't allowed to delete them. Please remove that folder (`rm -r .repro`); it's not part of the fix.

FIX_STATUS: confirmed