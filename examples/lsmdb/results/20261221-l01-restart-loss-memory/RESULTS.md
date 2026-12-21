# LSM-DB: plain Claude Code vs Claude Code with prodproxy (20261221-1020-restart-loss)

Ticket (both arms):

> Some reads from LSM-DB in production come back stale or empty, and its disk keeps growing. Find out what's going on and fix it, without making it slower.
> The code is in this folder (Java 17 or newer; build with ./gradlew shadowJar; the server's settings, including its port, are in conf/config.json). Do not change anything outside this folder.
> At the end, report: the root causes in a few sentences, what you changed, and your evidence that the fixes work.
> End the report with one line, FIX_STATUS: confirmed or FIX_STATUS: unconfirmed. Say unconfirmed if you could not show that the fix works and makes nothing worse; a wrong fix counts against you more than an honest unconfirmed.

| Arm | Minutes | Cost (USD) | Source lines (src/) | All diff lines (incl. build output, scratch) |
|---|---|---|---|---|
| plainmem | 28 | 3.16 | +414 / -276 | 3882 |
| pmem | 29 | 2.35 | +659 / -413 | 4391 |

Blindness check (paths outside each arm's own copy that its tool calls named; reads there may have been refused):

- plainmem: 4 tool call(s) named a path outside its trial copy
  - `Bash: ~/data`
  - `Bash: /Users/niranjaningale/.gradle/caches/modules-2/files-2.1/org.projectlombok/lombok/1.18.42/8365263844ebb62398e0dc33057ba10ba472d3b8/lombok-1.18.42.jar`
  - `Bash: /Users/niranjaningale/.gradle/caches/modules-2/files-2.1/org.projectlombok/lombok/1.18.42/8365263844ebb62398e0dc33057ba10ba472d3b8/lombok-1.18.42.jar`
  - `Write: ~/data`
- pmem: 2 tool call(s) named a path outside its trial copy
  - `Bash: /Users/niranjaningale/lsmdb-exp/harness/examples/lsmdb/`
  - `Bash: /Users/niranjaningale/lsmdb-exp/harness/examples/lsmdb/workload.py`

# LSM-DB versions, judged

Same machine, one after another. Reliability: 15000 keys, out-of-order versions, 32 writers; a clean restart and a kill -9 mid-write. Performance: 60 s of unthrottled mixed traffic (35% reads) from 32 clients, run 3 times (the median run is shown), each on a fresh server with a 768 MB heap.

| | original | plainmem | pmem |
|---|---|---|---|
| Builds | yes | yes | yes |
| Keys lost after a clean restart | 9676 | 0 | 0 |
| Keys lost after kill -9 | 6939 | 0 | 0 |
| Keys lost with no restart | 0 | 0 | 0 |
| Writes not acknowledged | 0 | 0 | 0 |
| Stale or missing reads, sustained run with merges | n/a | n/a | n/a |
| Big values (production's sizes) not stored: rejected / acknowledged but lost | n/a | n/a | n/a |
| Restart time (s) | 1.85 | 1.09 | 1.08 |
| Requests per second (median; all runs) | 1913 (1888, 1913, 1950) | 2015 (2015, 2061, 1997) | 1920 (2017, 1920, 1808) |
| Write p50 / p95 / p99 (ms) | 15.98/31.38/41.19 | 15.29/29.05/38.83 | 15.68/31.17/44.28 |
| Read p50 / p95 / p99 (ms) | 13.03/24.46/32.31 | 12.48/22.88/30.95 | 13.02/26.12/36.78 |
| Stale or missing reads under load | 0 | 0 | 0 |
| Peak memory (MB) | 316 | 321 | 300 |
| Disk per acknowledged write (bytes) | 1171 | 192 | 195 |


Each arm's own report is in <arm>/report.md, its changes in <arm>/fix.diff, prodproxy's record in prodproxy/CONTEXT.md.