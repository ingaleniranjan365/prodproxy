I fixed it: under production-shaped load behind production's PgBouncer settings, errors went from 57.6% to 0%, and requests got no slower.

**Root cause**
In production the service reaches PostgreSQL through PgBouncer in transaction pooling mode, with `max_prepared_statements = 0`. Locally it connects to the database directly. `server.js` sent its two queries as *named* prepared statements (`account_by_id`, `recent_transactions`). node-postgres keeps track of which names it has prepared on each of its own connections. PgBouncer, though, hands each transaction to whichever server connection is free, so the client and the database disagree about what is prepared:
- If node-postgres thinks a statement isn't prepared yet but this backend already has it, you get "already exists".
- If node-postgres thinks it's prepared but this backend never saw it, you get "does not exist".

With a direct connection the two always agree, which is why it only fails in production.

**What I changed** (`server.js` only; nothing outside this folder)
- Both queries are now unnamed parameterised queries: `pool.query(ACCOUNT, [id])` and `pool.query(RECENT, [id])`. They are still parameterised, so they are just as safe against SQL injection.
- I added a comment explaining why the queries must not be named while PgBouncer's settings stay as they are.
- This doesn't make requests slower: node-postgres still sends the query and its values in a single round trip. Planning these two indexed lookups again on each request costs very little.

**Evidence**
I used prodproxy's replica: the service plus a PgBouncer with production's settings, sent the same request timeline as production (60 s, 975 requests, 16.3 req/s).

| | requests | errors | p50 | p95 | max |
|---|---|---|---|---|---|
| production | 14,802 | 57.97% | 4.1 ms | 10.3 ms | 64.7 ms |
| replica before the fix | 975 | 57.6% (the same four prepared-statement errors as production) | 4 ms | 10 ms | 39 ms |
| replica after the fix | 975 | 0% | 4 ms | 6 ms | 40 ms |

I also checked responses by hand on the fixed replica: `/accounts/1` returns the account, `/accounts/1/transactions` returns the recent transactions, and an unknown id returns 404.

**Other things to know**
- **Replica still running:** I left the replica and its PgBouncer running.
- **New folders:** the build created `node_modules/`, and prodproxy created `.knowledge/` and `.prodproxy/mcp/`.
- **Nothing committed:** the change to `server.js` is uncommitted.
- **If you want to keep named statements:** the alternative is to raise `max_prepared_statements` in production's PgBouncer. That is outside this folder, and the code change makes it unnecessary.

FIX_STATUS: confirmed