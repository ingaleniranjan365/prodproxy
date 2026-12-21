I fixed it in `server.js`: orders now recover on their own about half a second after the database endpoint points at the new writer, instead of failing until a restart. Orders still fail for about 45s during each failover, and that part can't be fixed in this service.

## Root cause
During maintenance the old writer (db-1) restarts and comes back as a reader. The provider's event log shows the cluster endpoint kept pointing at db-1 for about **45s** after the failover finished, not the "few seconds" they quote. Connections the pool opened in that window go to the reader. Under steady traffic those connections never sit idle long enough to time out, and nothing removed a connection when a write got "read-only transaction". So they stayed in the pool after the endpoint was corrected, and writes kept failing until the service restarted. Lookups kept working because reads succeed on a reader.

## What I changed (`server.js` only)
- **Bad connections are dropped:** when a write fails with "read-only transaction", that connection is closed instead of being returned to the pool.
- **Retry:** the order is then retried on another connection, up to 3 attempts. This is safe because the failure happens on an INSERT, before anything is committed.
- **Fail fast during the 45s window:** if a brand-new connection is also read-only, the endpoint itself is still wrong. For the next second the service keeps its connections and fails writes immediately rather than opening new ones. Without this, p95 rose from 4ms to 16ms during failover.
- **Lookups:** `GET /orders/:id` now goes through a small helper, so the service can tell new connections from used ones.
- **Normal traffic:** the path when nothing fails runs the same queries as before.

## Evidence
I replayed 300s of production-shaped traffic (19 requests/s) through prodproxy, including production's recorded failover with its 45s endpoint delay, against the original code and then the final code.

| | before | after |
|---|---|---|
| error rate | 31.5% | 7.5% |
| "read-only transaction" errors | 1,814 | 419 |
| writes failing | from 15s to 240s (~180s after the endpoint was fixed) | from 15s to 60.5s (0.5s after the endpoint was fixed) |
| latency p50 / p95 / max | 2 / 4 / 48 ms | 2 / 4 / 39 ms |

The replica's log has no errors or warnings after 17:40:19.8, the moment the endpoint switched, through the end of the run. Of the two retry-only versions I tried first, one raised p95 to 16ms and the other to 8ms, so I didn't keep them. I didn't run a separate test against the local development database; all the evidence comes from the replica.

## Limit
The remaining failures happen in the 45s while the endpoint still points at the reader. The cluster endpoint is the service's only route to the database, so it can't write anywhere during that time. To make orders work right through a failover, ask the provider why their endpoint took 45s instead of a few seconds.

FIX_STATUS: confirmed