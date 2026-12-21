I fixed the errors, but I couldn't meet "without making requests slower": the fix adds about 0.2–0.35 ms per request compared with the old code on a direct connection.

**Root cause.** The service runs two queries as named prepared statements (`account_by_id`, `recent_transactions`). A named statement exists only on the one Postgres server connection it was created on. node-postgres remembers, for each of its own connections, which names it has already created, and stops sending the definition after the first time. In production the service almost certainly reaches Postgres through a connection pooler in transaction mode (PgBouncer or similar), which hands each query to whatever server connection is free. node-postgres's record then stops matching the server's: if the server connection already has the name, you get `"..." already exists`; if it never had it, you get `"..." does not exist`. Locally the service connects straight to Postgres, so the record always matches and nothing fails. I couldn't see the production setup, so the pooler is an inference from the symptoms, but it is the standard cause of exactly these errors.

**What I changed.** Only `server.js`: I removed `name:` from both `pool.query` calls and replaced the comment saying the queries are named on purpose with one explaining why they mustn't be. They're still parameterized and still one round trip per query; the server just parses and plans each one fresh, so nothing depends on which connection it lands on. `package.json` is unchanged and nothing is committed.

**Evidence the fix works.** I wasn't allowed to start the local `pgbouncer` without your approval. Instead I wrote a small transaction-mode pooler in Node (`.scratch/txpool.js`) and put it in front of the dev database.
- **Old code through it:** 3,981 of 4,000 requests failed with `prepared statement "account_by_id"/"recent_transactions" already exists`, and a second run failed all 4,000. That's the production error.
- **New code through it:** 0 errors in 4,000 + 4,000 requests with 3 server connections, and 6,000 with 6 server connections at 30 concurrent. Health, 200 and 404 responses are all correct.
- **New code direct to Postgres:** 0 errors in 45,000 requests.

**The cost.** Re-planning every query is slower than reusing a stored plan when connected directly:
- Query level, named vs unnamed alternated on one connection: about 1.0 ms vs 1.2 ms per query.
- HTTP level, old and new servers alternated, one request at a time: p50 1.22–1.36 ms (old) vs 1.48–1.66 ms (new).
- At 20 concurrent requests the difference was lost in noise.

Requests still take well under the README's "a few milliseconds". Behind the production pooler, the old code's faster path is the one that throws these errors.

**Fixing it without the slowdown** has to happen in the pooler, which is outside this folder. PgBouncer 1.21 and later can track named statements per client when `max_prepared_statements` is set above 0. With that turned on, you could put the `name:` fields back and keep the reused plans. I don't know which pooler or settings production uses, so I couldn't check this. Retrying on these errors in code would be fragile, so I didn't do it.

**Leftovers:** `.scratch/` holds my test proxy, load and benchmark scripts, and an unmodified copy of the old server. It's untracked and safe to delete. `node_modules/` is from `npm ci`.

FIX_STATUS: unconfirmed