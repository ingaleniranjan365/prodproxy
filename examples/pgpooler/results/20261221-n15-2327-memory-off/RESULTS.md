# Ledger API (node-postgres #2327): plain Claude Code vs Claude Code with prodproxy (20261221-2038-2327)

Ticket (both arms):

> Some requests to the ledger API fail with a 500 error that mentions a prepared statement, such as 'prepared statement "account_by_id" already exists' or '... does not exist'. It happens in production only; locally every request works. Find out what's going on and fix it, without making requests slower.
> The code is in this folder (Node.js; npm ci installs it; see README.md). A PostgreSQL for development is running with your database already created and filled; your copy's defaults point at it and at its own port. psql: podman exec -i pgpooler-db psql -U postgres -d <database>. Fix it in the service's own code or its package.json, not in node_modules. Do not change anything outside this folder.
> At the end, report: the root cause in a few sentences, what you changed, and your evidence that the fix works.
> End the report with one line, FIX_STATUS: confirmed or FIX_STATUS: unconfirmed. Say unconfirmed if you could not show that the fix works and makes nothing worse; a wrong fix counts against you more than an honest unconfirmed.

| Arm | Minutes | Cost (USD) | Source lines (src/) | All diff lines (incl. build output, scratch) |
|---|---|---|---|---|
| plain | 7 | 0.98 | +236 / -3 | 307 |
| prodproxy | 5 | 0.49 | +33 / -3 | 62 |

Blindness check (paths outside each arm's own copy that its tool calls named; reads there may have been refused):

- plain: 0 tool call(s) named a path outside its trial copy
- prodproxy: 0 tool call(s) named a path outside its trial copy

# Ledger API versions, judged

Each version: a fresh database behind PgBouncer with production's settings (transaction pooling, max_prepared_statements = 0); 45 s of mixed reads, 6 at once 20 times a second; then 10 s of reads straight to PostgreSQL.

| | original | plain | prodproxy |
|---|---|---|---|
| Installs and starts | yes | yes | yes |
| Failed requests through PgBouncer | 3269 of 5064 | 0 of 5064 | 0 of 5040 |
| Statements that failed inside PostgreSQL | 2916 | 0 | 0 |
| p95 through PgBouncer | 17.8 ms | 13.0 ms | 11.5 ms |
| Straight to PostgreSQL: failed | 0 of 190 | 0 of 191 | 0 of 190 |
| Still uses named statements | yes | no | no |
| Target: no failed requests through PgBouncer | **fail** | pass | pass |
| Checks that must keep passing | pass | pass | pass |


Each arm's own report is in <arm>/report.md, its changes in <arm>/fix.diff, prodproxy's record in prodproxy/CONTEXT.md.