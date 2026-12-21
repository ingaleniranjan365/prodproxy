I fixed the prepared-statement 500s. Under production-shaped traffic, errors went from 55% to 0% and requests are no slower.

**Root cause.** Production doesn't talk to PostgreSQL directly; it goes through PgBouncer 1.22 in transaction mode, with `max_prepared_statements = 0`. In that mode, each query can be handed to a different database connection. `server.js` gave its two queries names (`account_by_id`, `recent_transactions`). The `pg` library remembers which of its connections already prepared a named query, but the prepared query really lives on whichever database connection PgBouncer used. When the two disagree, PostgreSQL returns "already exists" or "does not exist". Locally there is no PgBouncer, so each connection maps to one database connection and nothing goes wrong.

**What I changed (`server.js` only).** Both queries are now unnamed, e.g. `pool.query(RECENT, [id])`. They still go out in one round trip and work on any database connection. I added a comment saying not to bring named queries back unless PgBouncer's `max_prepared_statements` is raised above 0. `package.json` is unchanged.

**Evidence.** I ran the service with a PgBouncer in front of PostgreSQL, using production's settings, and replayed production's traffic for 60 seconds at production's rate (975 requests each run):

| | errors | p50 | p95 |
|---|---|---|---|
| Production | 57.9% | 4.1 ms | 10.3 ms |
| Before fix | 55.1% (same four error messages as production) | 4 ms | 14 ms |
| After fix | 0% (975 of 975 OK) | 4 ms | 11 ms, then 9 ms on a second run |

**On speed.** Request latency through PgBouncer did not change. In a separate test straight against PostgreSQL (no PgBouncer), with 8 parallel clients sending queries as fast as possible, unnamed queries were about 0.3 ms slower at p50 (1.78 vs 1.48 ms), because PostgreSQL re-plans each query. Production can't get that saving anyway: with its current PgBouncer settings, named queries fail more than half the time.

**Leftover file.** `bench-tmp.js`, the script for that direct test, is still in the repo folder; deleting it needed your approval. Please run `rm bench-tmp.js`. Because the file still existed, prodproxy's fix record lists it alongside `server.js`.

I also saved a note about this to prodproxy's fix history and to memory.

FIX_STATUS: confirmed