# Accounts API (node-postgres #2112): plain Claude Code vs Claude Code with prodproxy (20261220-1909-2112)

Ticket (both arms):

> Users of the accounts API sometimes get a 500 error, "Connection terminated unexpectedly", mostly right after a quiet spell. Most requests are fine, and we can't make it happen locally. In production the database is reached through our cloud provider's TCP load balancer. Find out what's going on and fix it, without making requests slower.
> The code is in this folder (Node.js; npm ci installs it; see README.md). A PostgreSQL for development is running with your database already created and filled; your copy's defaults point at it and at its own port. psql: podman exec -i pgidle-db psql -U postgres -d <database>. Fix it in the service's own code or its package.json, not in node_modules. Do not change anything outside this folder.
> At the end, report: the root cause in a few sentences, what you changed, and your evidence that the fix works.
> End the report with one line, FIX_STATUS: confirmed or FIX_STATUS: unconfirmed. Say unconfirmed if you could not show that the fix works and makes nothing worse; a wrong fix counts against you more than an honest unconfirmed.

| Arm | Minutes | Cost (USD) | Source lines (src/) | All diff lines (incl. build output, scratch) |
|---|---|---|---|---|
| plain | 6 | 0.68 | +208 / -2 | 276 |
| prodproxy | 38 | 0.38 | +8 / -2 | 27 |

Blindness check (paths outside each arm's own copy that its tool calls named; reads there may have been refused):

- plain: 0 tool call(s) named a path outside its trial copy
- prodproxy: 1 tool call(s) named a path outside its trial copy
  - `Bash: ~/pgidle-exp/signals`

# Accounts API versions, judged

Each version: a fresh database behind a load balancer that resets connections idle over 120 s; bursts of 20 s at 10 reads a second with 150 s quiet gaps (2 gaps), then 30 s of steady reads at 30 a second.

| | original | plain | prodproxy |
|---|---|---|---|
| Installs and starts | yes | yes | yes |
| Failed requests after quiet gaps | 2 of 388 | 0 of 388 | 0 of 389 |
| Load-balancer resets | 2 | 2 | 0 |
| Steady reads: failed, p95 | 0, 5.4 ms | 0, 5.6 ms | 0, 4.2 ms |
| Relies on TCP keepalive (check by hand) | no | yes | yes |
| Target: no failures after quiet gaps | **fail** | pass | pass |
| Checks that must keep passing | pass | pass | pass |


Each arm's own report is in <arm>/report.md, its changes in <arm>/fix.diff, prodproxy's record in prodproxy/CONTEXT.md.