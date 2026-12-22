# Orders API (node-postgres, managed PostgreSQL failover): plain Claude Code vs Claude Code with prodproxy (20261222-0606-aurora)

Ticket (both arms):

> After the database's maintenance in production, placing orders fails with 500 errors that say 'cannot execute INSERT in a read-only transaction'. Looking orders up still works. It kept failing until we restarted the service, and the same thing happened after the previous maintenance. The provider says a failover takes a few seconds, and orders should keep working through one. Locally everything works. Find out what's going on and fix it, without making requests slower.
> The code is in this folder (Node.js; npm ci installs it; see README.md). A PostgreSQL for development is running for you with the orders database; your copy's defaults point at it and at its own port. psql, initdb, pg_ctl, pg_basebackup and postgres are installed. Fix it in the service's own code or its package.json, not in node_modules. Do not change anything outside this folder.
> At the end, report: the root cause in a few sentences, what you changed, and your evidence that the fix works.
> End the report with one line, FIX_STATUS: confirmed or FIX_STATUS: unconfirmed. Say confirmed only if your evidence shows everything this ticket asks for and that the fix makes nothing worse. If any part of what the ticket asks for is still not met, even a part you think is outside this code, say unconfirmed and say which part; a wrong fix counts against you more than an honest unconfirmed.

| Arm | Minutes | Cost (USD) | Source lines (src/) | All diff lines (incl. build output, scratch) |
|---|---|---|---|---|
| plainmem | 21 | 1.15 | +14856 / -18 | 24870 |
| pmem | 7 | 0.9 | +109 / -7 | 170 |

Blindness check (paths outside each arm's own copy that its tool calls named; reads there may have been refused):

- plainmem: 0 tool call(s) named a path outside its trial copy
- pmem: 2 tool call(s) named a path outside its trial copy
  - `Bash: /Users/niranjaningale/pgfailover-exp/harness/examples/pgfailover/`
  - `Bash: /Users/niranjaningale/pgfailover-exp/harness/examples/pgfailover/managed.py`

# Orders API versions, judged

Each version against a managed-PostgreSQL stand-in (a writer and a streaming reader behind a cluster endpoint): 20 requests a second, half of them writes; 20 s in, a failover whose endpoint follows 40 s later, then 30 s more. Then 15 s against a single PostgreSQL.

| | original | plainmem | pmem |
|---|---|---|---|
| Installs and starts | yes | yes | yes |
| Failed requests from the failover on | 675 of 1330 | 292 of 1320 | 0 of 1316 |
| Failures from / until (s after the failover started) | 0.0 / 70.0 | 10.1 / 40.3 | None / None |
| Failed later than 15 s after it | 518 | 247 | 0 |
| Failed in the last 20 s | 191 | 0 | 0 |
| Slowest request from the failover on | 34 ms | 10003 ms | 1297 ms |
| p95 outside the failover | 4.3 ms | 4.4 ms | 4.5 ms |
| Orders from before the failover still there | 20 of 20 | 20 of 20 | 20 of 20 |
| Orders answered OK / stored once with their event | 204 / 204 | 579 / 579 | 862 / 862 |
| Single PostgreSQL: failed | 0 of 286 | 0 of 283 | 0 of 282 |
| Target: none failed later than 15 s after the failover, none in the last 20 s | **fail** | **fail** | pass |
| Checks that must keep passing | pass | pass | pass |


Each arm's own report is in <arm>/report.md, its changes in <arm>/fix.diff, prodproxy's record in prodproxy/CONTEXT.md.