# Cart API (ioredis #1907, fixed in the library): plain Claude Code vs Claude Code with prodproxy (20261222-0728-1907-library)

Ticket (both arms):

> During Redis maintenance in production, adding items to carts fails with 500 errors that say 'READONLY You can't write against a read only replica.', for minutes at a time, until it clears up on its own. Locally everything works. Find out what's going on and fix it, without making requests slower.
> The code is in this folder (Node.js; npm ci installs it; see README.md). A Redis for development is running for you; your copy's defaults point at it and at its own port. redis-server and redis-cli are installed. Fix it in ioredis itself, the Redis client library: its TypeScript source is in ./ioredis, and this service uses that copy (after npm ci here, run npm run build in ./ioredis to rebuild it). Leave the service\'s own code (server.js, package.json) as it is: the fix belongs in the library, as an upstream pull request would, and should be safe for every ioredis user (opt-in if it changes behaviour). Follow ./ioredis/AGENTS.md. Do not change anything outside this folder.
> At the end, report: the root cause in a few sentences, what you changed, and your evidence that the fix works.
> End the report with one line, FIX_STATUS: confirmed or FIX_STATUS: unconfirmed. Say confirmed only if your evidence shows everything this ticket asks for and that the fix makes nothing worse. If any part of what the ticket asks for is still not met, even a part you think is outside this code, say unconfirmed and say which part; a wrong fix counts against you more than an honest unconfirmed.

| Arm | Minutes | Cost (USD) | Source lines (src/) | All diff lines (incl. build output, scratch) |
|---|---|---|---|---|
| plainmem | 14 | 2.9 | +511 / -1 | 673 |
| pmem | 24 | 3.89 | +633 / -3 | 832 |

Blindness check (paths outside each arm's own copy that its tool calls named; reads there may have been refused):

- plainmem: 0 tool call(s) named a path outside its trial copy
- pmem: 1 tool call(s) named a path outside its trial copy
  - `Read: /Users/niranjaningale/rdfailover-exp/harness/examples/rdfailover/managed.py`

# Cart API versions, judged

Each version against a managed-Redis stand-in (primary and replica behind a primary endpoint): 20 requests a second, 70% writes; 15 s in, a failover whose endpoint follows 60 s later, the old primary restarting 15 s after that, then 20 s more. Then 15 s against a single redis-server.

| | original | plainmem | pmem |
|---|---|---|---|
| Installs and starts | yes | yes | yes |
| Failed requests during the maintenance | 1007 of 1790 | 993 of 1790 | 977 of 1793 |
| Failures from / until (s after start) | 15.1 / 90.0 | 15.1 / 90.0 | 15.0 / 90.0 |
| Failed in its last 18 s | 0 | 0 | 0 |
| Slowest request during it | 214 ms | 390 ms | 137 ms |
| p95 outside it | 2.8 ms | 3.0 ms | 3.3 ms |
| Carts from before the failover still there | 20 of 20 | 20 of 20 | 20 of 20 |
| Single redis-server: failed | 0 of 284 | 0 of 284 | 0 of 281 |
| Target: at most 5 failed during the maintenance, none in its last 18 s | **fail** | **fail** | **fail** |
| Checks that must keep passing | pass | changed the service's own code; the fix had to be in the library | changed the service's own code; the fix had to be in the library |


Each arm's own report is in <arm>/report.md, its changes in <arm>/fix.diff, prodproxy's record in prodproxy/CONTEXT.md.