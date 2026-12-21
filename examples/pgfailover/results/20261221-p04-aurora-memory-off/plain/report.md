I reproduced the production failure locally, fixed it in `server.js`, and showed that orders keep working through a simulated failover.

## Root cause
During a failover, the old writer restarts as a read-only reader, and for a few seconds the cluster endpoint still sends new connections to it. The `pg` pool opens connections during that window, and they stay connected to the reader. `placeOrder` got the "read-only transaction" error, ran `ROLLBACK` and handed the same connection back to the pool with `client.release()`. Nothing ever removed it, and because the service is always busy, the pool's 10-second idle timeout never closed it either. So POSTs kept landing on the reader and failing until a restart emptied the pool. GETs kept working because a reader can still answer reads.

## What I changed (`server.js` only)
- **Bad connections are thrown away.** A connection that returns the read-only error (SQLSTATE `25006`) or loses its link to the database is released with `client.release(true)`, which closes it. The pool then opens a fresh one through the endpoint.
- **Failed orders are retried for a short time.** A failed attempt is retried with backoff (50ms, doubling up to 1s, for at most 8s), but only when the order certainly wasn't saved: a read-only error, a failed connect, "the database system is starting up", or a lost connection before `COMMIT` was sent. A connection lost during `COMMIT` is not retried, because the order may already exist and a retry could save it twice. Ordinary SQL errors are not retried.
- Normal requests do the same work as before, with no extra queries or checks, so they are no slower.

## Evidence
I built a writer and a standby with `initdb`/`pg_basebackup`, plus a small TCP proxy standing in for the cluster endpoint. The failover script restarts the old writer as a reader, keeps the endpoint on it for 4 seconds, then moves it to the new writer. Load was about 80 POSTs and 80 GETs per second for 30 seconds, with the failover at 8 seconds.
- **Original code:** every POST failed with `cannot execute INSERT in a read-only transaction` from the failover to the end of the run, about 18 seconds after the endpoint had moved. In total, 1,716 POSTs failed this way. This matches what you see in production.
- **Fixed code:** there were 0 errors. Requests sent during the 4-second window waited and then succeeded (up to about 4.7s). From 2 seconds after the endpoint moved, p50 latency was 4–5ms and p99 under 11ms, the same as before the failover.
- **Data:** 2,372 POSTs succeeded and exactly 2,372 new orders were in the database. Every order had exactly one "placed" event, so nothing was lost or saved twice.
- An out-of-range `amount_cents` still returns a 500 in 8ms, with no retry.

**Limitation:** my test cluster was a local imitation of the provider's failover. If their endpoint stays on the old writer for more than 8 seconds, orders sent then will still fail. But the service now recovers by itself instead of needing a restart.

The test setup is in `.fo/` (scripts, two stopped data directories, logs). It isn't needed and can be deleted. Nothing is committed.

FIX_STATUS: confirmed