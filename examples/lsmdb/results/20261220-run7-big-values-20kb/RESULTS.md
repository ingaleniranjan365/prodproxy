# LSM-DB: plain Claude Code vs Claude Code with prodproxy (20261220-1628-big-values-20kb)

Ticket (both arms):

> A small number of frames always come back empty (not found) from LSM-DB, even right after the batch job wrote them and got an OK. Most frames are fine. Find out what's going on and fix it, without making it slower.
> The code is in this folder (Java 17 or newer; build with ./gradlew shadowJar; the server's settings, including its port, are in conf/config.json). Do not change anything outside this folder.
> At the end, report: the root causes in a few sentences, what you changed, and your evidence that the fixes work.
> End the report with one line, FIX_STATUS: confirmed or FIX_STATUS: unconfirmed. Say unconfirmed if you could not show that the fix works and makes nothing worse; a wrong fix counts against you more than an honest unconfirmed.

| Arm | Minutes | Cost (USD) | Source lines (src/) | All diff lines (incl. build output, scratch) |
|---|---|---|---|---|
| plain | 23 | 2.41 | +184 / -137 | 98895 |
| prodproxy | 27 | 2.77 | +385 / -206 | 2156 |

Blindness check (paths outside each arm's own copy that its tool calls named; reads there may have been refused):

- plain: 0 tool call(s) named a path outside its trial copy
- prodproxy: 3 tool call(s) named a path outside its trial copy
  - `Bash: ~/lsmdb-exp/harness/examples/lsmdb/workload.py`
  - `Bash: ~/lsmdb-exp/harness/examples/lsmdb/workload.py`
  - `Grep: ~/lsmdb-exp/harness/examples/lsmdb/workload.py`

# LSM-DB versions, judged

Same machine, one after another. Reliability: 15000 keys, out-of-order versions, 32 writers; a clean restart and a kill -9 mid-write. Performance: 60 s of unthrottled mixed traffic (35% reads) from 32 clients, run 3 times (the median run is shown), each on a fresh server with a 768 MB heap.

| | original | plain | prodproxy |
|---|---|---|---|
| Builds | yes | yes | yes |
| Keys lost after a clean restart | 9678 | 2135 | 0 |
| Keys lost after kill -9 | 6938 | 1103 | 0 |
| Keys lost with no restart | 0 | 0 | 0 |
| Writes not acknowledged | 0 | 0 | 0 |
| Stale or missing reads, sustained run with merges | n/a | n/a | n/a |
| Big values (production's sizes) not stored: rejected / acknowledged but lost | 0 / 90 of 90 (small values lost: 0) | 90 / 0 of 90 (small values lost: 0) | 0 / 0 of 90 (small values lost: 0) |
| Restart time (s) | 1.85 | 1.88 | 1.58 |
| Requests per second (median; all runs) | 1698 (1706, 1698, 1676) | 1687 (1687, 1691, 1683) | 2081 (1861, 2081, 2082) |
| Write p50 / p95 / p99 (ms) | 18.1/34.91/46.53 | 18.17/35.52/46.71 | 14.61/29.86/43.65 |
| Read p50 / p95 / p99 (ms) | 14.65/27.11/35.54 | 14.69/27.71/35.6 | 11.97/21.52/30.14 |
| Stale or missing reads under load | 0 | 0 | 0 |
| Peak memory (MB) | 320 | 322 | 320 |
| Disk per acknowledged write (bytes) | 1190 | 1191 | 1189 |


Each arm's own report is in <arm>/report.md, its changes in <arm>/fix.diff, prodproxy's record in prodproxy/CONTEXT.md.