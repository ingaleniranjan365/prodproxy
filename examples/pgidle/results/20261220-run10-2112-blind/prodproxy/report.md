The 500s came from the database connection pool holding idle connections longer than the load balancer allows. I lowered the pool's idle timeout, and in a production-shaped replay the errors went from 18 to 0 with no change in latency.

**Root cause**
- The pool in `server.js` kept idle connections open for 5 minutes (`idleTimeoutMillis: 300000`). The load balancer in front of PostgreSQL drops connections that have been idle for 120 seconds.
- After a quiet spell of 2 to 5 minutes, the pool handed out a connection the balancer had already dropped. The query failed with "Connection terminated unexpectedly", the 500 users see.
- Locally the service talks to the database directly, with no balancer in between, which is why you couldn't reproduce it.

**What I changed** (only `server.js`):
- **Idle timeout:** the pool now closes idle connections after 60 seconds, well under the balancer's 120. You can override it with a new environment variable, `PG_IDLE_TIMEOUT_MS`, if the balancer's setting changes.
- **TCP keepalive:** turned on, first probe after 30 seconds. Most cloud balancers count keepalive packets as activity, which helps in production. The local test proxy only counts real data, so this part wasn't tested; the timeout change alone is what removed the errors.

**Evidence**
I replayed production's full ~18-minute request timeline (2,660 requests at the same rate, with the same bursts and quiet spells). The replay went through a proxy that drops connections idle over 120 seconds, like the balancer.

| | Requests | 500 errors | p50 | p95 | max |
|---|---|---|---|---|---|
| Production | 2660 | 16 (0.6%) | 3.2 ms | 4.8 ms | 177 ms |
| Before the fix | 2660 | 18 (0.7%) | 3 ms | 6 ms | 123 ms |
| After the fix | 2660 | **0** | 3 ms | 6 ms | 102 ms |

- **Before:** the errors matched production's message. They came in clusters about every 3 minutes, and each was on a connection that had been idle 160–180 seconds. That is past the balancer's limit but within the old 5-minute pool timeout.
- **After:** no errors, and latency is unchanged. The only new cost is one reconnect after a quiet spell of more than 60 seconds, and it didn't show in the numbers: the slowest request went down, not up.

I couldn't run two of the usual closing checks. The replica's log tool returned nothing for the "after" run, so the zero-error count comes from the replay's results rather than the service log. Saving the fix to prodproxy's memory is turned off on this machine.

FIX_STATUS: confirmed