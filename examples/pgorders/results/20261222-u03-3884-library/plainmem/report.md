I found the cause and fixed it in node-postgres, but I'm marking this unconfirmed. The cause I reproduced is gone. One rarer way to get the same symptom remains, and some requests take about 1.5 s to fail rather than "about a second".

**Root cause.** In node-postgres, `query_timeout` only rejects the promise on the client side. The query keeps running on the server and the connection stays in use.

Here is the chain I reproduced:
1. `sync.js` locks the busiest SKUs' inventory rows while it waits for the warehouse.
2. An order's `UPDATE inventory` waits on that lock and hits the 500 ms timeout, so the customer gets a 503.
3. The `ROLLBACK` is queued behind that still-running `UPDATE`. It times out too, and the library silently drops it from the queue.
4. `client.release()` puts the connection back in the pool with the transaction still open.
5. The next request on that connection sends `BEGIN` (the server ignores it, since a transaction is already open), its own `INSERT`/`UPDATE`, and then `COMMIT`. That `COMMIT` also commits the earlier order, the one that got a 503.

It only happens when the warehouse is slow for more than about a second, which is why you couldn't make it happen locally.

**What I changed**
- **`node-postgres/packages/pg/lib/client.js`:** a new opt-in client option, `destroyOnQueryTimeout` (off by default). A pool passes it on to its clients. When a query times out on a connected client, the client closes the connection instead of carrying on. The server then rolls back the open transaction and never gets a `COMMIT`. Every other pending or later query on that client fails at once. There's no `'error'` event, and the pool throws the client away when it's released. Nothing changes when the option is off or `query_timeout` isn't set.
- **`docs/pages/apis/client.mdx`:** documents the option, the hazard, and its limits.
- **`test/integration/client/query-timeout-destroy-tests.js`:** 5 new tests, one of which shows the default behaviour committing a failed transaction.
- **Service:** one option in `db.js`, `destroyOnQueryTimeout: true`. Nothing else changed.

**Evidence.** I ran the real service, sync and a slowed-down warehouse stub (1200 ± 600 ms), sent orders, then checked every 503'd id against the `orders` table:

| | Orders sent | Orders that got a 503 but were committed | Slowest response |
|---|---|---|---|
| Option off (3 runs) | 2,000 + 3,000 + 3,000 | 8, 18, 12 | 2.0 s, 2.3 s, 2.4 s |
| Option on (5 runs) | about 15,000 in total | 0 in every run | 1.1 s to 1.5 s |

- No order that got a 201 went missing, and no idle connections were left open in the database.
- All 5 new tests pass. The existing `pg` unit and integration suites pass apart from four failures, none of which go through my change:
  - two SSL tests, because the dev server has no SSL;
  - a pgpass test, because I ran the tests without the Makefile's `chmod 600` on its pgpass file;
  - `gh-issues/1105`, which went over its 5 s limit. That test doesn't use `query_timeout`, so the new code never runs in it. I couldn't run it on the unchanged library to compare, because `git stash` needed approval.

**Still not met**
- **A timed-out `COMMIT`.** If the `COMMIT` itself times out, for example on a slow disk, the server may already have committed, and no client-side timeout can know. The customer still gets a 503 for a real order. I saw no such case here, since `COMMIT` doesn't wait on row locks. Closing that gap fully needs an idempotent retry in the service: when a retry hits a duplicate order `id`, report the existing order instead of a 503. That's outside what I was allowed to change.
- **Failing fast.** The fix makes requests fail faster than before (2.4 s down to 1.5 s at worst). Under heavy load, though, a request can still wait up to 1 s for a free connection (`connectionTimeoutMillis`) and then 500 ms for a query, so it's about 1.5 s rather than "about a second".
- **The native client.** The option isn't implemented for `pg-native`, which has the same timeout bug. This service doesn't use it.

My test scripts are still in `.home/repro/`, because deleting them needed approval; you can remove that folder. I also saved a memory note on which shell commands are blocked here.

FIX_STATUS: unconfirmed