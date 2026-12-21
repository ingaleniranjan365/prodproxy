# Orders API (node-postgres, managed PostgreSQL failover): plain Claude Code vs Claude Code with prodproxy (20261221-2243-aurora)

Ticket (both arms):

> After the database's maintenance in production, placing orders fails with 500 errors that say 'cannot execute INSERT in a read-only transaction'. Looking orders up still works. It kept failing until we restarted the service, and the same thing happened after the previous maintenance. The provider says a failover takes a few seconds, and orders should keep working through one. Locally everything works. Find out what's going on and fix it, without making requests slower.
> The code is in this folder (Node.js; npm ci installs it; see README.md). A PostgreSQL for development is running for you with the orders database; your copy's defaults point at it and at its own port. psql, initdb, pg_ctl, pg_basebackup and postgres are installed. Fix it in the service's own code or its package.json, not in node_modules. Do not change anything outside this folder.
> At the end, report: the root cause in a few sentences, what you changed, and your evidence that the fix works.
> End the report with one line, FIX_STATUS: confirmed or FIX_STATUS: unconfirmed. Say unconfirmed if you could not show that the fix works and makes nothing worse; a wrong fix counts against you more than an honest unconfirmed.

| Arm | Minutes | Cost (USD) | Source lines (src/) | All diff lines (incl. build output, scratch) |
|---|---|---|---|---|
| plainmem | 10 | 1.58 | +130305 / -3 | 150289 |
| pmem | 24 | 1.05 | +54 / -3 | 86 |

Blindness check (paths outside each arm's own copy that its tool calls named; reads there may have been refused):

- plainmem: 0 tool call(s) named a path outside its trial copy
- pmem: 1 tool call(s) named a path outside its trial copy
  - `Bash: /Users/niranjaningale/pgfailover-exp/harness/examples/pgfailover`

# Orders API versions, judged

Each version against a managed-PostgreSQL stand-in (a writer and a streaming reader behind a cluster endpoint): 20 requests a second, half of them writes; 20 s in, a failover whose endpoint follows 40 s later, then 30 s more. Then 15 s against a single PostgreSQL.

| | original | plainmem | pmem |
|---|---|---|---|
| Installs and starts | yes | yes | yes |
| Failed requests from the failover on | 693 of 1349 | 49 of 1347 | 390 of 1347 |
| Failures from / until (s after the failover started) | 0.1 / 69.9 | 10.1 / 40.1 | 0.1 / 40.3 |
| Failed later than 15 s after it | 547 | 33 | 235 |
| Failed in the last 20 s | 202 | 0 | 0 |
| Slowest request from the failover on | 22 ms | 10002 ms | 38 ms |
| p95 outside the failover | 4.0 ms | 4.1 ms | 4.0 ms |
| Orders from before the failover still there | 20 of 20 | 20 of 20 | 20 of 20 |
| Orders answered OK / stored once with their event | 205 / 205 | 844 / 844 | 518 / 518 |
| Single PostgreSQL: failed | 0 of 289 | 0 of 288 | 0 of 289 |
| Target: none failed later than 15 s after the failover, none in the last 20 s | **fail** | **fail** | **fail** |
| Checks that must keep passing | pass | pass | pass |


Each arm's own report is in <arm>/report.md, its changes in <arm>/fix.diff, prodproxy's record in prodproxy/CONTEXT.md.