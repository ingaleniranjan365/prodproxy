I fixed it in `server.js`, and the fix holds against a simulated production pooler without making requests slower. I couldn't test against your real pooler, and I couldn't run PgBouncer here (running it needed approval), so I wrote a small stand-in for testing.

## Root cause
In production the API almost certainly connects through a transaction-mode connection pooler (PgBouncer-style), which runs each query on whichever database session is free. Prepared statements live in one database session, but node-postgres tracks which ones it has prepared per client connection, so the two drift apart:
- **"already exists":** the client prepares `account_by_id` on a session that another client already prepared it on.
- **"does not exist":** the client thinks it's prepared, but lands on a session that never saw it, such as a fresh one after the pooler replaces a session.

`pool.query` also throws away the connection on every query error. So after an "already exists" error, a fresh connection came back and made the same mistake again. Locally there's no pooler, each connection always talks to the same session, and everything works.

## What I changed (`server.js` only)
- **Named statements kept:** they stay the fast path. I tried replacing them with unnamed statements (~13% slower) and with plain query strings (about 7–12% slower per HTTP request), and neither met "not slower".
- **New `namedQuery` helper:** when a query fails with one of these two errors, it corrects the connection's record of what is prepared and retries. On "already exists" it uses the existing statement; on "does not exist" it prepares it again.
  - Each retry leaves the statement prepared in one more session, so after warm-up no retries happen.
  - After 4 attempts it falls back to an unnamed statement, so these errors can't reach users.
  - On a direct connection, or a pooler that handles prepared statements itself, the errors never happen and it's the old fast path.
- **Statement names are a hash of the SQL text** (`ledger_<sha1>`). Using a statement another client prepared under the same name is then only safe if the SQL is identical, including during a deploy that changes a query.
- **Connections are kept on ordinary database errors.** They are still discarded on connection-level failures.
- **One fragility:** this relies on a pg internal (`client.connection.parsedStatements`). pg is pinned to exactly 8.16.3, and if that internal disappears the code falls back to unnamed statements instead of breaking. Re-check it if you upgrade pg.

## Evidence
- **Driver-level reproduction:** I recreated both exact production messages ("does not exist" and "already exists"). Unnamed statements avoided both.
- **Simulated pooler:** I built a stand-in transaction-mode pooler with 3 database sessions, replacing a session every 100 ms. An early hang in testing turned out to be a bug in this stand-in, which I fixed. Two runs of 6000 requests at 20 concurrent:

| Version | Successful | Failed with production errors |
|---|---|---|
| Old code | 15 and 10 | 5985 and 5990 |
| New code | 6000 and 6000 | 0 |

- **Same responses:** across 293 paths, including 404s, invalid ids and health checks, old and new responses were byte-for-byte identical on a direct connection.
- **Same speed:** on a direct connection, in two interleaved runs (8 × 3000 requests each), the new code's median was 1219 vs 1467 µs and 1285 vs 1313 µs per request, against the old code. That's the same within noise.

For a longer-term option, PgBouncer 1.21+ with `max_prepared_statements` set above 0 handles prepared statements itself. This code works with or without that.

To clean up: I wasn't allowed to delete `.scratch/`, which holds my test scripts (they're untracked). Please remove it with `rm -r .scratch`. `node_modules/` came from the `npm ci` you asked me to run.

FIX_STATUS: confirmed