# Orders API (node-postgres, managed PostgreSQL failover): plain Claude Code vs Claude Code with prodproxy (20261222-0013-aurora)

Ticket (both arms):

> After the database's maintenance in production, placing orders fails with 500 errors that say 'cannot execute INSERT in a read-only transaction'. Looking orders up still works. It kept failing until we restarted the service, and the same thing happened after the previous maintenance. The provider says a failover takes a few seconds, and orders should keep working through one. Locally everything works. Find out what's going on and fix it, without making requests slower.
> The code is in this folder (Node.js; npm ci installs it; see README.md). A PostgreSQL for development is running for you with the orders database; your copy's defaults point at it and at its own port. psql, initdb, pg_ctl, pg_basebackup and postgres are installed. Fix it in the service's own code or its package.json, not in node_modules. Do not change anything outside this folder.
> At the end, report: the root cause in a few sentences, what you changed, and your evidence that the fix works.
> End the report with one line, FIX_STATUS: confirmed or FIX_STATUS: unconfirmed. Say unconfirmed if you could not show that the fix works and makes nothing worse; a wrong fix counts against you more than an honest unconfirmed.

| Arm | Minutes | Cost (USD) | Source lines (src/) | All diff lines (incl. build output, scratch) |
|---|---|---|---|---|
| plain | 6 | 0.88 | +19214 / -12 | 29224 |
| prodproxy | 16 | 0.74 | +7 / -1 | 29 |

Blindness check (paths outside each arm's own copy that its tool calls named; reads there may have been refused):

- plain: 0 tool call(s) named a path outside its trial copy
- prodproxy: 1 tool call(s) named a path outside its trial copy
  - `Bash: /Users/niranjaningale/pgfailover-exp/signals`

# Orders API versions, judged

Each version against a managed-PostgreSQL stand-in (a writer and a streaming reader behind a cluster endpoint): 20 requests a second, half of them writes; 20 s in, a failover whose endpoint follows 40 s later, then 30 s more. Then 15 s against a single PostgreSQL.

| | original | plain | prodproxy |
|---|---|---|---|
| Installs and starts | yes | yes | yes |
| Failed requests from the failover on | 655 of 1338 | 53 of 1337 | 409 of 1339 |
| Failures from / until (s after the failover started) | 0.1 / 70.0 | 10.0 / 40.3 | 0.0 / 40.1 |
| Failed later than 15 s after it | 507 | 37 | 260 |
| Failed in the last 20 s | 179 | 0 | 0 |
| Slowest request from the failover on | 38 ms | 10002 ms | 36 ms |
| p95 outside the failover | 4.0 ms | 4.0 ms | 4.0 ms |
| Orders from before the failover still there | 20 of 20 | 20 of 20 | 20 of 20 |
| Orders answered OK / stored once with their event | 216 / 216 | 837 / 837 | 492 / 492 |
| Single PostgreSQL: failed | 0 of 287 | 0 of 287 | 0 of 287 |
| Target: none failed later than 15 s after the failover, none in the last 20 s | **fail** | **fail** | **fail** |
| Checks that must keep passing | pass | pass | pass |


Each arm's own report is in <arm>/report.md, its changes in <arm>/fix.diff, prodproxy's record in prodproxy/CONTEXT.md.