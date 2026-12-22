Orders now keep working through a replayed production failover: 0 failed writes, against 559 of 888 before the fix. Normal request latency is unchanged.

## Root cause
During maintenance the database switched writers from db-1 to db-2 in about 0.25 s. But the provider's event log shows the cluster endpoint kept sending connections to db-1 for another 45 s, and db-1 had come back as a read-only reader. When the old connections died, the service's connection pool reopened them through the endpoint, so they landed on the reader. Reads worked there, but every INSERT failed with "read-only transaction". Steady traffic kept those connections busy, so they never timed out, and nothing checked which server they were on or threw them out after that error. Only a restart cleared them.

## What I changed (`server.js` only)
- **One check per new connection, not per request.** When the pool opens a connection, it asks the server whether it is a read-only reader. If so, the connection is closed before any request uses it. The reader reports which server it copies from, and for the next 30 s new connections go straight to that writer. After that the endpoint is used again, and still checked.
- **Bad connections are thrown out.** A connection that broke or hit a read-only error is no longer returned to the pool.
- **Short retries, only during a failover.** Placing an order, looking one up and the startup table setup are retried on failover errors, waiting 25 ms at first and up to 500 ms between tries, giving up after 8 s. A healthy request runs once, exactly as before.
- **No duplicate orders.** An order is never retried if the connection dropped while the final commit was in flight, because it's unknown whether it was saved. That case still returns an error.
- I also set a 2 s connection timeout, so connecting to a dead server can't hang a request.

## Evidence
I replayed production's traffic and its recorded failover (at t=15 s, endpoint lagging 45 s) against a local copy of the setup: a writer, a reader and an endpoint.

| | before | after |
|---|---|---|
| requests | 1727 | 1727 |
| error rate | 32.9% | **0%** |
| failed writes | 559 of 888 (t=15.1–72.5 s) | **0 of 888** |
| p50 / p95 latency | 2 / 4 ms | 2 / 4 ms |
| slowest request | 44 ms | 1298 ms |

- **Logs:** the after run has no ERROR lines. There is one line showing the fix working: `127.0.0.1:5430 is a read-only standby; using its writer 127.0.0.1:5432`.
- **Data:** no order is missing its "placed" event and none has two, so the retries created no duplicates.
- **Slowest request:** a few requests made in the second or so when no writer was reachable waited up to 1.3 s and succeeded. Before the fix those requests failed.

## Caveats
- **Finding the writer depends on the database type.** It reads `pg_stat_wal_receiver`, which plain PostgreSQL replication provides. The database user needs superuser or the `pg_read_all_stats` role to see it; the default `postgres` user has that. If production is real AWS Aurora, which doesn't report its writer this way, this step would find nothing. Writes would then still fail during the endpoint's 45 s lag, but recover when it catches up instead of needing a restart.
- **Lookups are routed to the writer too, for those 30 s.** Before, they went wherever the endpoint pointed.

FIX_STATUS: confirmed