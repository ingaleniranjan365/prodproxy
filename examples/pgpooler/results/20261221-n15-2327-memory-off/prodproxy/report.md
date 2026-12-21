I found and fixed the bug: the API's two queries are named prepared statements, and the database pooler in front of production can't handle those. In a production-like replica the error rate went from 57% to 0% under the same load, with no slowdown.

**Root cause.** `server.js` named its two queries (`account_by_id` and `recent_transactions`), so each database connection is supposed to prepare them once and reuse them. In production the service reaches PostgreSQL through PgBouncer in transaction pooling mode with `max_prepared_statements = 0`. In that mode each query is sent over whichever server connection is free, and PgBouncer doesn't keep track of prepared statements. A connection that has already prepared a name rejects it again with "already exists", and one that never prepared it answers "does not exist". Locally the service connects straight to PostgreSQL, so each client always talks to the same connection and the bug never shows.

**What I changed** (`server.js` only). I removed the `name` from both `pool.query` calls and replaced the old comment with one explaining why the queries must stay unnamed. Without a name, node-postgres sends the query as a single exchange that is complete within one transaction, so it works behind the pooler. It still takes one round trip, and the server parses the query text each time, which is trivial for these two simple SELECTs. Nothing in PgBouncer, `node_modules` or `package.json` changed.

**Evidence.** I ran a production-shaped replay (975 requests over 60 s) against a replica sitting behind PgBouncer with production's settings:

| Run | Requests OK | Error rate | p50 | p95 | max |
|---|---|---|---|---|---|
| Production | — | 58% | 4.1 ms | 10.3 ms | 64.7 ms |
| Before fix | 419 / 975 | 57% (same four error messages) | 4 ms | 10 ms | 61 ms |
| After fix, run 1 | 975 / 975 | 0% | 4 ms | 18 ms | 49 ms |
| After fix, run 2 | 975 / 975 | 0% | 3 ms | 10 ms | 42 ms |

- **The first "after" p95 of 18 ms was noise.** The repeat run came in at 10 ms. The "before" numbers also look a little better than they should, because more than half its requests failed quickly instead of doing real work.
- **Named and unnamed are equally fast.** I benchmarked them against PostgreSQL directly, where named statements work: bursts of 8 concurrent queries, alternated over 6 runs each. Both had a p50 of about 2 ms, and their p95 ranges overlapped (2–7 ms for both).
- **Remaining latency comes from PgBouncer's small pool.** Through PgBouncer, p50 is about 4 ms with unnamed queries. That comes from its 3 server connections per pool and has nothing to do with whether queries are named.

**Cleanup:**
- `.bench.js`, my temporary benchmark script, is still in the folder because deleting it needed your approval; please delete it.
- `node_modules/` was installed by the replica build and shows as untracked because the repo has no `.gitignore`.
- prodproxy couldn't save a record of this fix because its project memory is turned off (`PRODPROXY_KNOWLEDGE=off`).

FIX_STATUS: confirmed