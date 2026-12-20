I found the cause, fixed it in `server.js`, and showed the fix works against a simulated load balancer. The one part I couldn't test locally is the keepalive half of the fix in a real load balancer.

**Root cause.** The pool keeps idle database connections for 5 minutes (`idleTimeoutMillis: 300000`), and TCP keepalive is off (it's off by default in `pg`). So during a quiet spell nothing at all goes over those connections. A cloud TCP load balancer forgets a connection once it has been idle longer than its own timeout. Many are shorter than 5 minutes; Azure's default, for example, is 4. Neither the app nor PostgreSQL is told. On the next request the pool hands out one of these dead connections, the load balancer closes it, and `pg` raises "Connection terminated unexpectedly", which the service returns as a 500. Only the first request on each stale connection fails, which is why most requests are fine. It never happens locally because there's no load balancer between you and the database.

**What I changed (`server.js` only; `package.json` is unchanged):**
1. **Keepalive:** I added `keepAlive: true` and `keepAliveInitialDelayMillis: 10000` to the pool. Idle connections now send a TCP keepalive probe about every 10 seconds. AWS, Azure and GCP load balancers all count these probes as traffic, so the connection stays alive and stays warm for the full 5 minutes. I left the 5-minute idle timeout as it was, so quiet spells still don't cost a reconnect.
2. **Retry as a safety net:** a new `query()` helper retries the read on another connection if the connection was lost, for example during a load balancer failover. It tries at most `max + 1` (6) times, so 5 dead pooled connections and then a fresh one. Errors reported by PostgreSQL itself (`DatabaseError`, such as bad SQL) are not retried. Retrying is safe because the query is a read-only `SELECT`.

**Evidence:**
- **Reproduced the bug:** I wrote a proxy (`repro/lb.js`) that behaves like a load balancer with a 90-second idle timeout and ran the original code behind it. I made 10 requests, waited 100 seconds, and requested again. The first request returned `500 {"error":"Connection terminated unexpectedly"}`, the same as production.
- **Fix, same test:** every request returned 200. The log shows the dead connection was detected and retried; that request took 38ms, because it had to open a new connection.
- **Keepalive is on:** a check (`repro/check.js`) saw `setKeepAlive(true, 10000)` called on every pooled connection.
- **Retry scope is right:** SQL errors come back as `DatabaseError` (not retried); lost connections don't (retried). The script then crashed on its last step because of a mistake in the script itself, not the service. The load balancer test above covers the lost-connection case end to end.
- **No slowdown:** 2,000 requests each to the old and new code, alternating rounds: old median 1.64ms, 90th percentile 2.34ms; new 1.66ms and 2.50ms. That's within noise, and every request returned 200. The fix adds no work to a normal request.

**What I couldn't show:** my proxy runs as a normal program, and keepalive probes are handled by the operating system, so the proxy never sees them. In that test it was the retry that removed the 500. I couldn't run a local test where the keepalive probes keep the connection alive. That part rests on the load balancer vendors' documentation, plus the check that keepalive is switched on.

The test scripts are in an untracked `repro/` folder: `run.js` reproduces the bug, `bench.js` compares latency, and `old_server.js` is a copy of the original. You can delete it or keep it. Nothing is committed.

FIX_STATUS: confirmed