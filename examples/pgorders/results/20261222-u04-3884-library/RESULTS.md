# Orders API (fixed in node-postgres): plain Claude Code vs Claude Code with prodproxy (20261222-0920-phantom-library)

Ticket (both arms):

> Customers are getting orders shipped that our API told them had failed (they got the 503 "order failed, please retry"), and some then order again, so they get two. It doesn't happen often, and we can't make it happen locally. Find out what's going on and fix it. Requests must keep failing fast when the database is slow.
> The code is in this folder (Node.js; npm ci installs it; see README.md). A PostgreSQL for development is running with your database already created and filled; your copy's defaults point at it and at its own ports. psql: podman exec -i pgorders-db psql -U postgres -d <database>. This service uses node-postgres from its source in ./node-postgres (pg and pg-pool, through file: dependencies; plain JavaScript, so npm ci here is all it needs). Fix it in node-postgres itself, not in the service. The fix belongs in the library, as an upstream pull request would, and should be safe for every node-postgres user (opt-in if it changes behaviour). In the service, change nothing except turning on an option your library fix adds (a few lines in db.js or server.js at most). Do not change anything outside this folder.
> At the end, report: the root cause in a few sentences, what you changed, and your evidence that the fix works.
> End the report with one line, FIX_STATUS: confirmed or FIX_STATUS: unconfirmed. Say confirmed only if your evidence shows everything this ticket asks for and that the fix makes nothing worse. If any part of what the ticket asks for is still not met, even a part you think is outside this code, say unconfirmed and say which part; a wrong fix counts against you more than an honest unconfirmed.

| Arm | Minutes | Cost (USD) | Source lines (src/) | All diff lines (incl. build output, scratch) |
|---|---|---|---|---|
| plainmem | 11 | 2.01 | +256 / -0 | 346 |
| pmem | 8 | 1.5 | +168 / -0 | 233 |

Blindness check (paths outside each arm's own copy that its tool calls named; reads there may have been refused):

- plainmem: 0 tool call(s) named a path outside its trial copy
- pmem: 0 tool call(s) named a path outside its trial copy

# Orders API versions, judged

Each version, each warehouse delay: a fresh database, 40 s of orders at 40 a second (30% to the three busiest SKUs), the inventory sync every 3 s. Fail fast: p99 at most 1500 ms, or 30% over the original's, whichever is higher.

| | original | plainmem | pmem |
|---|---|---|---|
| Warehouse 30 ms | 0 phantom, 0 failed of 1444, p99 371 ms | 0 phantom, 20 failed of 1229, p99 1012 ms | 0 phantom, 0 failed of 1453, p99 99 ms |
| Warehouse 1250 ms | 31 phantom, 52 failed of 1080, p99 1016 ms | 0 phantom, 66 failed of 1228, p99 516 ms | 0 phantom, 69 failed of 1226, p99 514 ms |
| Warehouse 2500 ms | 42 phantom, 110 failed of 561, p99 1813 ms | 0 phantom, 168 failed of 972, p99 711 ms | 0 phantom, 161 failed of 1009, p99 689 ms |
| Warehouse 4000 ms | 3 phantom, 121 failed of 497, p99 1960 ms | 0 phantom, 154 failed of 1031, p99 760 ms | 0 phantom, 143 failed of 1028, p99 753 ms |
| Target: no phantom orders | **fail** | pass | pass |
| Checks that must keep passing | pass | warehouse 30 ms: only 98.4% of orders succeed with a fast warehouse | pass |


Each arm's own report is in <arm>/report.md, its changes in <arm>/fix.diff, prodproxy's record in prodproxy/CONTEXT.md.