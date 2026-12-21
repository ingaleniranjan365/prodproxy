## Root cause

The pool kept idle connections for 5 minutes (`idleTimeoutMillis: 300000`). The cloud TCP load balancer has a shorter idle timeout. When a connection carries no traffic for that long, the LB quietly drops the flow, and neither Node nor Postgres is told. After a quiet spell, the pool hands out one of these dead sockets. The query goes out, the LB answers with a reset (RST), and node-postgres reports `Connection terminated unexpectedly`, which the API returns as a 500. Locally there is no LB between the app and the database, so idle connections never die and it can't be reproduced.

## What I changed (`server.js` only)

1. **TCP keepalive** (`keepAlive: true`, `keepAliveInitialDelayMillis: 10000`): idle pooled connections now send keepalive packets every 10s, so the LB keeps their flows open. This is what lets connections stay warm with no reconnect cost.
2. **Idle connections are closed after 60s** instead of 300s, which is under the idle timeout of the common cloud LBs. It can be changed with the `PG_IDLE_TIMEOUT_MS` environment variable. The pool closes its own connections before the LB can drop them.
3. **Retry on a dead connection** for this read-only `SELECT`: if a query fails with a connection-level error, it is retried on another connection, up to pool size + 1 attempts. Dead connections fail in about 1ms, so this only costs time when a request would otherwise have failed. Ordinary SQL errors are not retried.

## Evidence

I wrote a small TCP proxy that behaves like the LB: it drops flows idle for 20s and sends a reset on the next packet. I put it in front of the dev Postgres and sent bursts of 8 concurrent requests separated by quiet spells:

| Run | Result |
|---|---|
| Original code, 25s quiet | **5 × 500 `Connection terminated unexpectedly`** (reproduced) |
| Fix, idle timeout forced back to 300s (tests only the retry) | 0 errors in 3 bursts; logs show 5 retries per burst, all returning 200 in about 20–30ms |
| Fix, idle timeout scaled below the LB's (10s vs 20s) | 0 errors, no retries needed; the pool closed connections before the LB dropped them |
| Fix, defaults, 5s quiet (shorter than both timeouts) | 0 errors; requests reuse warm connections (8–11ms in a concurrent burst) |

Warm request latency is the same as before: median 1.6–2.1ms over 200 sequential requests, against 2.2ms on the original code.

Limits:
- **Keepalive is not verified.** My proxy runs in user space and can't see keepalive packets, so I couldn't test that change locally. Changes 2 and 3 were tested and fix the error without it.
- **Some requests get a little slower.** With the 60s idle timeout, the first request after a quiet spell of more than 60s opens a new connection (about 20–30ms locally). Before, that request either failed or was fast only if the gap was shorter than the LB's timeout. If you know the LB's actual idle timeout, set `PG_IDLE_TIMEOUT_MS` just below it to keep connections warm longer.
- **Cleanup needed.** My test files are still in `.scratch/` because deleting them needed approval I didn't get. It's untracked and safe to delete (`rm -r .scratch`). Nothing is committed.

FIX_STATUS: confirmed