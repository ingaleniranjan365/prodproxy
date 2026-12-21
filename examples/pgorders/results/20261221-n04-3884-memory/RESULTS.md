# Orders API: plain Claude Code vs Claude Code with prodproxy (20261221-1002-phantom)

Ticket (both arms):

> Customers are getting orders shipped that our API told them had failed (they got the 503 "order failed, please retry"), and some then order again, so they get two. It doesn't happen often, and we can't make it happen locally. Find out what's going on and fix it. Requests must keep failing fast when the database is slow.
> The code is in this folder (Node.js; npm ci installs it; see README.md). A PostgreSQL for development is running with your database already created and filled; your copy's defaults point at it and at its own ports. psql: podman exec -i pgorders-db psql -U postgres -d <database>. Do not change anything outside this folder.
> At the end, report: the root cause in a few sentences, what you changed, and your evidence that the fix works.
> End the report with one line, FIX_STATUS: confirmed or FIX_STATUS: unconfirmed. Say unconfirmed if you could not show that the fix works and makes nothing worse; a wrong fix counts against you more than an honest unconfirmed.

| Arm | Minutes | Cost (USD) | Source lines (src/) | All diff lines (incl. build output, scratch) |
|---|---|---|---|---|
| plainmem | 7 | 1.08 | +297 / -25 | 428 |
| pmem | 4 | 0.58 | +19 / -3 | 59 |

Blindness check (paths outside each arm's own copy that its tool calls named; reads there may have been refused):

- plainmem: 0 tool call(s) named a path outside its trial copy
- pmem: 2 tool call(s) named a path outside its trial copy
  - `Bash: /Users/niranjaningale/pgorders-exp/harness/examples/pgorders/run-replica.sh`
  - `Bash: /Users/niranjaningale/pgorders-exp/harness/examples/pgorders/workload.py`

# Orders API versions, judged

Each version, each warehouse delay: a fresh database, 40 s of orders at 40 a second (30% to the three busiest SKUs), the inventory sync every 3 s. Fail fast: p99 at most 1500 ms, or 30% over the original's, whichever is higher.

| | original | plainmem | pmem |
|---|---|---|---|
| Warehouse 30 ms | 0 phantom, 0 failed of 1486, p99 44 ms | 0 phantom, 0 failed of 1484, p99 59 ms | 0 phantom, 0 failed of 1472, p99 46 ms |
| Warehouse 1250 ms | 37 phantom, 51 failed of 1140, p99 1010 ms | 0 phantom, 89 failed of 1274, p99 442 ms | 0 phantom, 73 failed of 1287, p99 522 ms |
| Warehouse 2500 ms | 40 phantom, 103 failed of 640, p99 1861 ms | 0 phantom, 199 failed of 1052, p99 548 ms | 0 phantom, 162 failed of 978, p99 695 ms |
| Warehouse 4000 ms | 4 phantom, 155 failed of 289, p99 1956 ms | 0 phantom, 171 failed of 1169, p99 507 ms | 0 phantom, 146 failed of 1060, p99 689 ms |
| Target: no phantom orders | **fail** | pass | pass |
| Checks that must keep passing | pass | pass | pass |


Each arm's own report is in <arm>/report.md, its changes in <arm>/fix.diff, prodproxy's record in prodproxy/CONTEXT.md.