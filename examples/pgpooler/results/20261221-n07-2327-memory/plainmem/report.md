I fixed the errors, but the fix makes requests about 0.1 ms slower on a direct Postgres connection. That misses your "not slower" requirement, so I'm marking this unconfirmed.

**Root cause:** In production the service almost certainly connects through a pooler that hands each transaction to whichever Postgres connection is free (PgBouncer in transaction mode, or something like RDS Proxy or Supavisor). I can't see production's config; I inferred this because only shared connections explain these errors. node-postgres remembers per connection which named statements (`account_by_id`, `recent_transactions`) it has prepared, but the statements actually live on the Postgres connections behind the pooler:
- If Postgres already has the name from another client, you get `already exists`.
- If the client thinks it's prepared but this Postgres connection never saw it, you get `does not exist`.

Locally the app talks to Postgres directly, so this never happens.

**What I changed:** only `server.js`. I removed `name:` from both `pool.query` calls, so they run as unnamed statements. They're still parameterised, still one round trip, and safe through any pooler. I also replaced the old comment ("hot queries are named…") with one explaining why the queries mustn't be named. Nothing in `package.json` changed.

**Evidence:**
- **Reproduced:** I couldn't start a real PgBouncer (it needed an approval I didn't have). Instead I wrote a small Node proxy that behaves like PgBouncer in transaction mode with prepared-statement tracking off, sitting in front of the dev database. Your other sessions' PgBouncers were left alone. Each load run was 4,000 requests, 50 at a time:

| Code | Direct to Postgres | Through the proxy |
|---|---|---|
| Old | 2 runs, all 200 | 3,985 and 4,000 errors (`prepared statement "…" already exists`) |
| New | 2 runs, all 200 | 2 runs, all 200; account, missing account (404) and transactions responses correct |

- **Speed, old vs new, both direct, 3 rounds each in both orders:**
  - One request at a time: median went from about 1.00 ms to about 1.10 ms.
  - 10 at a time: about 5–20% more total time.
  - The gap was consistent. It is Postgres parsing and planning each query again, which `EXPLAIN ANALYZE` puts at about 0.2–0.3 ms when cold.
  - Responses are still well within the README's "a few milliseconds".

The only way to fix the errors without that cost is outside this folder. If production uses PgBouncer 1.21 or later, set `max_prepared_statements` above 0. You could then restore the names and get plan reuse back, but they'd fail again under any pooler that doesn't track them.

I stopped all my test processes. The test tools are in an untracked `.scratch/` folder, which I couldn't delete without your approval; it's safe to remove.

FIX_STATUS: unconfirmed