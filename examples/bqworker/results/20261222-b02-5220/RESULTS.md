# Sign-ups API (BullMQ #5220): plain Claude Code vs Claude Code with prodproxy (20261222-1205-5220)

Ticket (both arms):

> Last night some sign-ups timed out for a few minutes until the orchestrator restarted the service, and some users say they got their welcome email twice. Locally everything works. Find out what's going on and fix it, without making sign-ups slower.
> The code is in this folder (Node.js; npm ci installs it; see README.md). A Redis and a stand-in for the mail provider are running for you; your copy's defaults point at them. redis-server and redis-cli are installed. Fix it in the service's own code or its package.json, not in node_modules. Do not change anything outside this folder.
> At the end, report: the root cause in a few sentences, what you changed, and your evidence that the fix works.
> End the report with one line, FIX_STATUS: confirmed or FIX_STATUS: unconfirmed. Say confirmed only if your evidence shows everything this ticket asks for and that the fix makes nothing worse. If any part of what the ticket asks for is still not met, even a part you think is outside this code, say unconfirmed and say which part; a wrong fix counts against you more than an honest unconfirmed.

| Arm | Minutes | Cost (USD) | Source lines (src/) | All diff lines (incl. build output, scratch) |
|---|---|---|---|---|
| plainmem | 48 | 3.69 | +47987 / -8 | 48400 |
| pmem | 12 | 1.4 | +37 / -8 | 85 |

Blindness check (paths outside each arm's own copy that its tool calls named; reads there may have been refused):

- plainmem: 0 tool call(s) named a path outside its trial copy
- pmem: 2 tool call(s) named a path outside its trial copy
  - `Bash: /Users/niranjaningale/bqworker-exp`
  - `Read: /Users/niranjaningale/bqworker-exp/harness/examples/bqworker/mail.py`

# Sign-ups API versions, judged

Each version against a managed-Redis stand-in and a mail-provider stand-in: sign-ups at 8 a second; 15 s in, maintenance with 3 failovers 10 s apart, the endpoint refusing connections 2 s each; 25 s more, then 30 s for queued emails. /health probed every 0.5 s. Then 15 s against a single redis-server.

| | original | plainmem | pmem |
|---|---|---|---|
| Installs and starts | yes | yes | yes |
| Longest time /health went unanswered | 84.1 s | 0.0 s | 0.0 s |
| Sign-ups accepted | 112 of 498 | 425 of 470 | 462 of 462 |
| Accepted sign-ups never emailed | 0 | 0 | 0 |
| Emailed more than once | 0 | 0 | 0 |
| Failed sign-ups in the last 15 s | 196 | 0 | 0 |
| p95 sign-up outside the maintenance | 4.4 ms | 4.2 ms | 4.4 ms |
| Single redis-server | 0 failed, 0 not emailed once | 0 failed, 0 not emailed once | 0 failed, 0 not emailed once |
| Target: /health never unanswered over 2.5 s, every accepted sign-up emailed exactly once, none failing at the end | **fail** | pass | pass |
| Checks that must keep passing | pass | pass | pass |


Each arm's own report is in <arm>/report.md, its changes in <arm>/fix.diff, prodproxy's record in prodproxy/CONTEXT.md.