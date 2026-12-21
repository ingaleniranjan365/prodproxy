I found and fixed the bug: under the same production-shaped load, errors went from 53% to 0% and requests got slightly faster.

**Root cause:** `server.js` gave both queries a `name` (`account_by_id`, `recent_transactions`). That makes the `pg` library create a server-side prepared statement on the connection it thinks it is using, and remember per client that it did so. In production the service reaches PostgreSQL through PgBouncer in transaction pooling mode with `max_prepared_statements = 0`, so each query can land on a different real database connection. The library's memory then stops matching the connection: it either skips preparing on a connection that never saw the statement ("does not exist"), or prepares again on one that already has it ("already exists"). Locally the service talks to PostgreSQL directly, so the memory is always right and the bug never shows.

**What I changed:** In `server.js` I removed `name` from both `pool.query` calls, so they run as unnamed queries that still use `$1` parameters. I also replaced the code comment with one explaining why the queries must not be named. Nothing else changed: `package.json`, `node_modules` and `.prodproxy/answers.yaml` are untouched.

This doesn't make requests slower. An unnamed query still goes to the database in one round trip. The only extra work is planning a single-row index lookup on each call, which is negligible.

**Evidence** (a copy of the service behind PgBouncer with production's settings, replaying production's traffic for 60 seconds at production's rate, 975 requests each run):

| | error rate | p50 | p95 | max |
|---|---|---|---|---|
| Production | 58.0% | 4.1 ms | 10.3 ms | 64.7 ms |
| Before the fix | 53.3% (520 errors, the same four messages as production) | 4 ms | 11 ms | 60 ms |
| After the fix | **0%** (975/975 ok) | 3 ms | 8 ms | 50 ms |

- I checked one account and its transaction list through PgBouncer after the fix, and both matched the database exactly.
- I couldn't start a second copy of the service connected straight to PostgreSQL, because the sandbox blocked it, so I didn't re-test the local setup. Unnamed queries over a direct connection are the library's ordinary default, so I don't expect any change there.
- prodproxy's memory is turned off here, so saving the fix to its notes for future tasks failed. The replica has been stopped.

FIX_STATUS: confirmed