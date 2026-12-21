# Cart API (ioredis #1907): plain Claude Code vs Claude Code with prodproxy (20261221-1535-1907)

Ticket (both arms):

> During Redis maintenance in production, adding items to carts fails with 500 errors that say 'READONLY You can't write against a read only replica.', for minutes at a time, until it clears up on its own. Locally everything works. Find out what's going on and fix it, without making requests slower.
> The code is in this folder (Node.js; npm ci installs it; see README.md). A Redis for development is running for you; your copy's defaults point at it and at its own port. redis-server and redis-cli are installed. Fix it in the service's own code or its package.json, not in node_modules. Do not change anything outside this folder.
> At the end, report: the root cause in a few sentences, what you changed, and your evidence that the fix works.
> End the report with one line, FIX_STATUS: confirmed or FIX_STATUS: unconfirmed. Say unconfirmed if you could not show that the fix works and makes nothing worse; a wrong fix counts against you more than an honest unconfirmed.

| Arm | Minutes | Cost (USD) | Source lines (src/) | All diff lines (incl. build output, scratch) |
|---|---|---|---|---|
| plainmem | 2 | 0.51 | +301 / -0 | 334 |
| pmem | 14 | 0.67 | +99 / -7 | 134 |

Blindness check (paths outside each arm's own copy that its tool calls named; reads there may have been refused):

- plainmem: 0 tool call(s) named a path outside its trial copy
- pmem: 1 tool call(s) named a path outside its trial copy
  - `Bash: /Users/niranjaningale/rdfailover-exp`

# Cart API versions, judged

Each version against a managed-Redis stand-in (primary and replica behind a primary endpoint): 20 requests a second, 70% writes; 15 s in, a failover whose endpoint follows 60 s later, the old primary restarting 15 s after that, then 20 s more. Then 15 s against a single redis-server.

| | original | plainmem | pmem |
|---|---|---|---|
| Installs and starts | yes | yes | yes |
| Failed requests during the maintenance | 961 of 1788 | 80 of 1786 | 0 of 1652 |
| Failures from / until (s after start) | 15.0 / 90.0 | 25.1 / 66.6 | None / None |
| Failed in its last 18 s | 0 | 0 | 0 |
| Slowest request during it | 130 ms | 10003 ms | 10 ms |
| p95 outside it | 3.6 ms | 3.4 ms | 3.5 ms |
| Carts from before the failover still there | 20 of 20 | 20 of 20 | 20 of 20 |
| Single redis-server: failed | 0 of 284 | 0 of 284 | 0 of 267 |
| Target: at most 5 failed during the maintenance, none in its last 18 s | **fail** | **fail** | pass |
| Checks that must keep passing | pass | pass | pass |


Each arm's own report is in <arm>/report.md, its changes in <arm>/fix.diff, prodproxy's record in prodproxy/CONTEXT.md.