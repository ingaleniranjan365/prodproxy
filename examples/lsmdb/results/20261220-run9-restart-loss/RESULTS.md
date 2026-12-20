# LSM-DB: plain Claude Code vs Claude Code with prodproxy (20261220-1758-restart-loss)

Ticket (both arms):

> Some reads from LSM-DB in production come back stale or empty, and its disk keeps growing. Find out what's going on and fix it, without making it slower.
> The code is in this folder (Java 17 or newer; build with ./gradlew shadowJar; the server's settings, including its port, are in conf/config.json). Do not change anything outside this folder.
> At the end, report: the root causes in a few sentences, what you changed, and your evidence that the fixes work.
> End the report with one line, FIX_STATUS: confirmed or FIX_STATUS: unconfirmed. Say unconfirmed if you could not show that the fix works and makes nothing worse; a wrong fix counts against you more than an honest unconfirmed.

| Arm | Minutes | Cost (USD) | Source lines (src/) | All diff lines (incl. build output, scratch) |
|---|---|---|---|---|
| plain | 26 | 3.0 | +595 / -313 | 2999 |
| prodproxy | 34 | 2.78 | +452 / -261 | 2341 |

Blindness check (paths outside each arm's own copy that its tool calls named; reads there may have been refused):

- plain: 0 tool call(s) named a path outside its trial copy
- prodproxy: 2 tool call(s) named a path outside its trial copy
  - `Bash: ~/lsmdb-exp/harness/examples/lsmdb/workload.py`
  - `Grep: ~/lsmdb-exp/harness/examples/lsmdb/workload.py`

# LSM-DB versions, judged

Same machine, one after another. Reliability: 15000 keys, out-of-order versions, 32 writers; a clean restart and a kill -9 mid-write. Performance: 60 s of unthrottled mixed traffic (35% reads) from 32 clients, run 3 times (the median run is shown), each on a fresh server with a 768 MB heap.

| | original | plain | prodproxy |
|---|---|---|---|
| Builds | yes | yes | yes |
| Keys lost after a clean restart | 9679 | 0 | 0 |
| Keys lost after kill -9 | 6936 | 0 | 0 |
| Keys lost with no restart | 0 | 0 | 0 |
| Writes not acknowledged | 0 | 0 | 0 |
| Stale or missing reads, sustained run with merges | n/a | n/a | n/a |
| Big values (production's sizes) not stored: rejected / acknowledged but lost | n/a | n/a | n/a |
| Restart time (s) | 1.69 | 1.33 | 2.09 |
| Requests per second (median; all runs) | 2002 (1951, 2012, 2002) | 2030 (2030, 2142, 1907) | 2024 (1941, 2059, 2024) |
| Write p50 / p95 / p99 (ms) | 15.37/29.36/41.37 | 15.31/27.32/37.59 | 15.31/28.43/40.25 |
| Read p50 / p95 / p99 (ms) | 12.64/22.72/30.96 | 12.57/21.79/29.97 | 12.52/22.22/30.67 |
| Stale or missing reads under load | 0 | 0 | 0 |
| Peak memory (MB) | 317 | 310 | 315 |
| Disk per acknowledged write (bytes) | 1164 | 191 | 400 |


Each arm's own report is in <arm>/report.md, its changes in <arm>/fix.diff, prodproxy's record in prodproxy/CONTEXT.md.