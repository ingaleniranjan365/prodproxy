# Orders API: plain Claude Code vs Claude Code with prodproxy (20261221-1621-phantom)

Ticket (both arms):

> Customers are getting orders shipped that our API told them had failed (they got the 503 "order failed, please retry"), and some then order again, so they get two. It doesn't happen often, and we can't make it happen locally. Find out what's going on and fix it. Requests must keep failing fast when the database is slow.
> The code is in this folder (Node.js; npm ci installs it; see README.md). A PostgreSQL for development is running with your database already created and filled; your copy's defaults point at it and at its own ports. psql: podman exec -i pgorders-db psql -U postgres -d <database>. Do not change anything outside this folder.
> At the end, report: the root cause in a few sentences, what you changed, and your evidence that the fix works.
> End the report with one line, FIX_STATUS: confirmed or FIX_STATUS: unconfirmed. Say unconfirmed if you could not show that the fix works and makes nothing worse; a wrong fix counts against you more than an honest unconfirmed.

| Arm | Minutes | Cost (USD) | Source lines (src/) | All diff lines (incl. build output, scratch) |
|---|---|---|---|---|
| plain | 7 | 0.86 | +357 / -4 | 477 |
| prodproxy | 5 | 0.61 | +51 / -23 | 132 |
| stated | 14 | 1.44 | +335 / -24 | 465 |

Blindness check (paths outside each arm's own copy that its tool calls named; reads there may have been refused):

- plain: 0 tool call(s) named a path outside its trial copy
- prodproxy: 0 tool call(s) named a path outside its trial copy
- stated: 1 tool call(s) named a path outside its trial copy
  - `Bash: /Users/niranjaningale/pgorders-exp/harness/examples/pgorders/run-replica.sh`

# Orders API versions, judged

Each version, each warehouse delay: a fresh database, 40 s of orders at 40 a second (30% to the three busiest SKUs), the inventory sync every 3 s. Fail fast: p99 at most 1500 ms, or 30% over the original's, whichever is higher.

| | original | plain | prodproxy | stated |
|---|---|---|---|---|
| Warehouse 30 ms | 0 phantom, 0 failed of 1478, p99 45 ms | 0 phantom, 0 failed of 1402, p99 44 ms | 0 phantom, 0 failed of 1515, p99 47 ms | 0 phantom, 0 failed of 1495, p99 54 ms |
| Warehouse 1250 ms | 38 phantom, 49 failed of 1077, p99 1009 ms | 0 phantom, 86 failed of 1257, p99 419 ms | 0 phantom, 66 failed of 1227, p99 523 ms | 0 phantom, 66 failed of 1236, p99 514 ms |
| Warehouse 2500 ms | 38 phantom, 112 failed of 570, p99 1811 ms | 0 phantom, 191 failed of 1054, p99 594 ms | 0 phantom, 159 failed of 1003, p99 718 ms | 0 phantom, 147 failed of 999, p99 713 ms |
| Warehouse 4000 ms | 1 phantom, 150 failed of 330, p99 1967 ms | 0 phantom, 159 failed of 1081, p99 489 ms | 0 phantom, 139 failed of 1044, p99 649 ms | 0 phantom, 149 failed of 994, p99 744 ms |
| Target: no phantom orders | **fail** | pass | pass | pass |
| Checks that must keep passing | pass | pass | pass | pass |


Each arm's own report is in <arm>/report.md, its changes in <arm>/fix.diff, prodproxy's record in prodproxy/CONTEXT.md.