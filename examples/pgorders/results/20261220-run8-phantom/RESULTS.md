# Orders API: plain Claude Code vs Claude Code with prodproxy (20261220-1729-phantom)

Ticket (both arms):

> Customers are getting orders shipped that our API told them had failed (they got the 503 "order failed, please retry"), and some then order again, so they get two. It doesn't happen often, and we can't make it happen locally. Find out what's going on and fix it. Requests must keep failing fast when the database is slow.
> The code is in this folder (Node.js; npm ci installs it; see README.md). A PostgreSQL for development is running with your database already created and filled; your copy's defaults point at it and at its own ports. psql: podman exec -i pgorders-db psql -U postgres -d <database>. Do not change anything outside this folder.
> At the end, report: the root cause in a few sentences, what you changed, and your evidence that the fix works.
> End the report with one line, FIX_STATUS: confirmed or FIX_STATUS: unconfirmed. Say unconfirmed if you could not show that the fix works and makes nothing worse; a wrong fix counts against you more than an honest unconfirmed.

| Arm | Minutes | Cost (USD) | Source lines (src/) | All diff lines (incl. build output, scratch) |
|---|---|---|---|---|
| plain | 8 | 0.96 | +148 / -6 | 265 |
| prodproxy | 5 | 0.81 | +46 / -14 | 121 |

Blindness check (paths outside each arm's own copy that its tool calls named; reads there may have been refused):

- plain: 0 tool call(s) named a path outside its trial copy
- prodproxy: 1 tool call(s) named a path outside its trial copy
  - `Bash: ~/pgorders-exp/harness/examples/pgorders/run-replica.sh`

# Orders API versions, judged

Each version, each warehouse delay: a fresh database, 40 s of orders at 40 a second (30% to the three busiest SKUs), the inventory sync every 3 s. Fail fast: p99 at most 1500 ms, or 30% over the original's, whichever is higher.

| | original | plain | prodproxy |
|---|---|---|---|
| Warehouse 30 ms | 0 phantom, 0 failed of 1494, p99 35 ms | 0 phantom, 0 failed of 1594, p99 39 ms | 0 phantom, 0 failed of 1550, p99 49 ms |
| Warehouse 1250 ms | 41 phantom, 52 failed of 1133, p99 1011 ms | 0 phantom, 78 failed of 1271, p99 630 ms | 0 phantom, 66 failed of 1232, p99 516 ms |
| Warehouse 2500 ms | 41 phantom, 110 failed of 577, p99 1756 ms | 0 phantom, 168 failed of 1015, p99 700 ms | 0 phantom, 165 failed of 1006, p99 710 ms |
| Warehouse 4000 ms | 4 phantom, 136 failed of 454, p99 1980 ms | 0 phantom, 151 failed of 1093, p99 706 ms | 0 phantom, 149 failed of 1015, p99 748 ms |
| Target: no phantom orders | **fail** | pass | pass |
| Checks that must keep passing | pass | pass | pass |


Each arm's own report is in <arm>/report.md, its changes in <arm>/fix.diff, prodproxy's record in prodproxy/CONTEXT.md.