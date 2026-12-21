# Orders API: plain Claude Code vs Claude Code with prodproxy (20261221-0843-phantom)

Ticket (both arms):

> Customers are getting orders shipped that our API told them had failed (they got the 503 "order failed, please retry"), and some then order again, so they get two. It doesn't happen often, and we can't make it happen locally. Find out what's going on and fix it. Requests must keep failing fast when the database is slow.
> The code is in this folder (Node.js; npm ci installs it; see README.md). A PostgreSQL for development is running with your database already created and filled; your copy's defaults point at it and at its own ports. psql: podman exec -i pgorders-db psql -U postgres -d <database>. Do not change anything outside this folder.
> At the end, report: the root cause in a few sentences, what you changed, and your evidence that the fix works.
> End the report with one line, FIX_STATUS: confirmed or FIX_STATUS: unconfirmed. Say unconfirmed if you could not show that the fix works and makes nothing worse; a wrong fix counts against you more than an honest unconfirmed.

| Arm | Minutes | Cost (USD) | Source lines (src/) | All diff lines (incl. build output, scratch) |
|---|---|---|---|---|
| plainmem | 6 | 0.84 | +129 / -11 | 224 |
| pmem | 5 | 0.72 | +21 / -3 | 63 |

Blindness check (paths outside each arm's own copy that its tool calls named; reads there may have been refused):

- plainmem: 0 tool call(s) named a path outside its trial copy
- pmem: 0 tool call(s) named a path outside its trial copy

# Orders API versions, judged

Each version, each warehouse delay: a fresh database, 40 s of orders at 40 a second (30% to the three busiest SKUs), the inventory sync every 3 s. Fail fast: p99 at most 1500 ms, or 30% over the original's, whichever is higher.

| | original | plainmem | pmem |
|---|---|---|---|
| Warehouse 30 ms | 0 phantom, 0 failed of 1519, p99 38 ms | 0 phantom, 0 failed of 1507, p99 35 ms | 0 phantom, 0 failed of 1510, p99 40 ms |
| Warehouse 1250 ms | 31 phantom, 52 failed of 1145, p99 1006 ms | 0 phantom, 69 failed of 1295, p99 510 ms | 0 phantom, 72 failed of 1282, p99 518 ms |
| Warehouse 2500 ms | 41 phantom, 108 failed of 582, p99 1790 ms | 0 phantom, 168 failed of 977, p99 696 ms | 0 phantom, 166 failed of 970, p99 710 ms |
| Warehouse 4000 ms | 2 phantom, 148 failed of 353, p99 1968 ms | 0 phantom, 147 failed of 1082, p99 712 ms | 0 phantom, 149 failed of 1053, p99 649 ms |
| Target: no phantom orders | **fail** | pass | pass |
| Checks that must keep passing | pass | pass | pass |


Each arm's own report is in <arm>/report.md, its changes in <arm>/fix.diff, prodproxy's record in prodproxy/CONTEXT.md.