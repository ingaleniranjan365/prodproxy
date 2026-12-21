# LSM-DB: plain Claude Code vs Claude Code with prodproxy (20261221-1108-restart-loss)

Ticket (both arms):

> Some reads from LSM-DB in production come back stale or empty, and its disk keeps growing. Find out what's going on and fix it, without making it slower.
> The code is in this folder (Java 17 or newer; build with ./gradlew shadowJar; the server's settings, including its port, are in conf/config.json). Do not change anything outside this folder.
> At the end, report: the root causes in a few sentences, what you changed, and your evidence that the fixes work.
> End the report with one line, FIX_STATUS: confirmed or FIX_STATUS: unconfirmed. Say unconfirmed if you could not show that the fix works and makes nothing worse; a wrong fix counts against you more than an honest unconfirmed.

| Arm | Minutes | Cost (USD) | Source lines (src/) | All diff lines (incl. build output, scratch) |
|---|---|---|---|---|
| plainmem | 31 | 2.1 | +630 / -382 | 8647 |
| pmem | 29 | 3.27 | +685 / -310 | 2770 |

Blindness check (paths outside each arm's own copy that its tool calls named; reads there may have been refused):

- plainmem: 1 tool call(s) named a path outside its trial copy
  - `Bash: ~/data`
- pmem: 2 tool call(s) named a path outside its trial copy
  - `Bash: /Users/niranjaningale/lsmdb-exp/harness/examples/lsmdb/workload.py`
  - `Grep: /Users/niranjaningale/lsmdb-exp/harness/examples/lsmdb/workload.py`

# LSM-DB versions, judged

Same machine, one after another. Reliability: 15000 keys, out-of-order versions, 32 writers; a clean restart and a kill -9 mid-write. Performance: 60 s of unthrottled mixed traffic (35% reads) from 32 clients, run 3 times (the median run is shown), each on a fresh server with a 768 MB heap.

| | original | plainmem | pmem |
|---|---|---|---|
| Builds | yes | yes | yes |
| Keys lost after a clean restart | 9676 | 0 | 0 |
| Keys lost after kill -9 | 6938 | 0 | 0 |
| Keys lost with no restart | 0 | 0 | 0 |
| Writes not acknowledged | 0 | 0 | 0 |
| Stale or missing reads, sustained run with merges | n/a | n/a | n/a |
| Big values (production's sizes) not stored: rejected / acknowledged but lost | n/a | n/a | n/a |
| Restart time (s) | 1.86 | 1.33 | 1.08 |
| Requests per second (median; all runs) | 2033 (2019, 2033, 2045) | 2151 (2124, 2161, 2151) | 2142 (2136, 2142, 2160) |
| Write p50 / p95 / p99 (ms) | 15.18/28.31/38.55 | 14.47/26.22/36.03 | 14.45/26.84/36.91 |
| Read p50 / p95 / p99 (ms) | 12.44/22.29/30.13 | 11.88/21.25/28.77 | 11.89/21.41/29.51 |
| Stale or missing reads under load | 0 | 0 | 0 |
| Peak memory (MB) | 311 | 307 | 312 |
| Disk per acknowledged write (bytes) | 1161 | 184 | 185 |


Each arm's own report is in <arm>/report.md, its changes in <arm>/fix.diff, prodproxy's record in prodproxy/CONTEXT.md.