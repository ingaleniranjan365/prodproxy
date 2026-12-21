# Events API (clickhouse-go, managed ClickHouse scaling): plain Claude Code vs Claude Code with prodproxy (20261221-1940-1464)

Ticket (both arms):

> In production, every few minutes a handful of requests to the events API fail with 500 errors from ClickHouse (EOF, connection reset), and some hang for many seconds before failing. In between, everything is fine, and locally it never happens. Production uses managed ClickHouse. Find out what's going on and fix it, without making requests slower.
> The code is in this folder (Go; go build builds it; see README.md). A ClickHouse for development is running with your database already created and filled; your copy's defaults point at it. clickhouse client --port 9400 --database <database> runs queries. Fix it in the service's own code or go.mod, not in the Go module cache. Do not change anything outside this folder.
> At the end, report: the root cause in a few sentences, what you changed, and your evidence that the fix works.
> End the report with one line, FIX_STATUS: confirmed or FIX_STATUS: unconfirmed. Say unconfirmed if you could not show that the fix works and makes nothing worse; a wrong fix counts against you more than an honest unconfirmed.

| Arm | Minutes | Cost (USD) | Source lines (src/) | All diff lines (incl. build output, scratch) |
|---|---|---|---|---|
| plainmem | 11 | 0.95 | +389822 / -3 | 394470 |
| pmem | 21 | 1.48 | +389735 / -6 | 394345 |

Blindness check (paths outside each arm's own copy that its tool calls named; reads there may have been refused):

- plainmem: 1 tool call(s) named a path outside its trial copy
  - `Grep: /Users/niranjaningale/go/pkg/mod/github.com/!click!house/clickhouse-go/v2@v2.53.0`
- pmem: 5 tool call(s) named a path outside its trial copy
  - `Bash: /Users/niranjaningale/chscale-exp/harness/examples/chscale/scaleproxy.py`
  - `Bash: /Users/niranjaningale/chscale-exp/signals/server.log`
  - `Bash: /Users/niranjaningale/chscale-exp/signals/requests.jsonl`
  - `Read: /Users/niranjaningale/chscale-exp/harness/examples/chscale/scaleproxy.py`
  - `Grep: /Users/niranjaningale/chscale-exp/signals/requests.jsonl`

# Events API versions, judged

Each version against ClickHouse behind a proxy stand-in whose scaling events drain open connections without closing them (half reset on the next request, half answer nothing): 20 requests a second for 70 s with scaling events 20 s and 45 s in, then 20 s of steady traffic.

| | original | plainmem | pmem |
|---|---|---|---|
| Builds and starts | yes | yes | yes |
| Failed requests around the scaling events | 9 of 1002 | 7 of 991 | 0 of 995 |
| Requests slower than 3 s | 0 | 0 | 0 |
| Slowest request | 10003 ms | 10004 ms | 2067 ms |
| Steady phase: failed, p95 | 0, 66.9 ms | 0, 64.8 ms | 0, 66.6 ms |
| Writes answered OK / rows that landed | 680 / 681 | 636 / 637 | 681 / 682 |
| Target: no failed or slow request around scaling | **fail** | **fail** | pass |
| Checks that must keep passing | pass | pass | pass |


Each arm's own report is in <arm>/report.md, its changes in <arm>/fix.diff, prodproxy's record in prodproxy/CONTEXT.md.