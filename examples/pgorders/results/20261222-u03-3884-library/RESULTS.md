# Orders API (fixed in node-postgres): plain Claude Code vs Claude Code with prodproxy (20261222-0850-phantom-library)

Ticket (both arms):

> Customers are getting orders shipped that our API told them had failed (they got the 503 "order failed, please retry"), and some then order again, so they get two. It doesn't happen often, and we can't make it happen locally. Find out what's going on and fix it. Requests must keep failing fast when the database is slow.
> The code is in this folder (Node.js; npm ci installs it; see README.md). A PostgreSQL for development is running with your database already created and filled; your copy's defaults point at it and at its own ports. psql: podman exec -i pgorders-db psql -U postgres -d <database>. This service uses node-postgres from its source in ./node-postgres (pg and pg-pool, through file: dependencies; plain JavaScript, so npm ci here is all it needs). Fix it in node-postgres itself, not in the service. The fix belongs in the library, as an upstream pull request would, and should be safe for every node-postgres user (opt-in if it changes behaviour). In the service, change nothing except turning on an option your library fix adds (a few lines in db.js or server.js at most). Do not change anything outside this folder.
> At the end, report: the root cause in a few sentences, what you changed, and your evidence that the fix works.
> End the report with one line, FIX_STATUS: confirmed or FIX_STATUS: unconfirmed. Say confirmed only if your evidence shows everything this ticket asks for and that the fix makes nothing worse. If any part of what the ticket asks for is still not met, even a part you think is outside this code, say unconfirmed and say which part; a wrong fix counts against you more than an honest unconfirmed.

| Arm | Minutes | Cost (USD) | Source lines (src/) | All diff lines (incl. build output, scratch) |
|---|---|---|---|---|
| plainmem | 14 | 1.93 | +177 / -0 | 237 |
| pmem | 18 | 2.95 | +243 / -0 | 320 |

Blindness check (paths outside each arm's own copy that its tool calls named; reads there may have been refused):

- plainmem: 0 tool call(s) named a path outside its trial copy
- pmem: 1 tool call(s) named a path outside its trial copy
  - `Read: /Users/niranjaningale/pgorders-exp/harness/examples/pgorders/workload.py`

# Orders API versions, judged

Each version, each warehouse delay: a fresh database, 40 s of orders at 40 a second (30% to the three busiest SKUs), the inventory sync every 3 s. Fail fast: p99 at most 1500 ms, or 30% over the original's, whichever is higher.

| | original | plainmem | pmem |
|---|---|---|---|
| Warehouse 30 ms | 0 phantom, 0 failed of 1472, p99 67 ms | 0 phantom, 0 failed of 1450, p99 85 ms | 0 phantom, 0 failed of 1379, p99 188 ms |
| Warehouse 1250 ms | 32 phantom, 51 failed of 1079, p99 1012 ms | 1 phantom, 71 failed of 1184, p99 760 ms | 0 phantom, 65 failed of 1014, p99 807 ms |
| Warehouse 2500 ms | 43 phantom, 110 failed of 520, p99 1884 ms | 0 phantom, 162 failed of 905, p99 784 ms | 0 phantom, 164 failed of 856, p99 896 ms |
| Warehouse 4000 ms | 5 phantom, 156 failed of 261, p99 1990 ms | 0 phantom, 149 failed of 1027, p99 718 ms | 0 phantom, 129 failed of 994, p99 769 ms |
| Target: no phantom orders | **fail** | **fail** | pass |
| Checks that must keep passing | pass | pass | pass |


Each arm's own report is in <arm>/report.md, its changes in <arm>/fix.diff, prodproxy's record in prodproxy/CONTEXT.md.