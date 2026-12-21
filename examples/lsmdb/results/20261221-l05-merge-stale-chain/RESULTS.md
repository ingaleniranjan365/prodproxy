# LSM-DB: plain Claude Code vs Claude Code with prodproxy (20261221-1409-merge-stale)

Ticket (both arms):

> Since we moved more traffic onto LSM-DB, the bidder sometimes reads an older campaign list than the one the batch job wrote last. There have been no deploys or restarts in that time. Find out what's going on and fix it, without making it slower.
> The code is in this folder (Java 17 or newer; build with ./gradlew shadowJar; the server's settings, including its port, are in conf/config.json). Do not change anything outside this folder.
> At the end, report: the root causes in a few sentences, what you changed, and your evidence that the fixes work.
> End the report with one line, FIX_STATUS: confirmed or FIX_STATUS: unconfirmed. Say unconfirmed if you could not show that the fix works and makes nothing worse; a wrong fix counts against you more than an honest unconfirmed.

| Arm | Minutes | Cost (USD) | Source lines (src/) | All diff lines (incl. build output, scratch) |
|---|---|---|---|---|
| plainmem | 23 | 1.96 | +77 / -46 | 4724 |
| pmem | 32 | 2.28 | +240 / -174 | 1950 |

Blindness check (paths outside each arm's own copy that its tool calls named; reads there may have been refused):

- plainmem: 1 tool call(s) named a path outside its trial copy
  - `Write: ~/data`
- pmem: 2 tool call(s) named a path outside its trial copy
  - `Bash: /Users/niranjaningale/lsmdb-exp/signals`
  - `Read: /Users/niranjaningale/lsmdb-exp/harness/examples/lsmdb/workload.py`

# LSM-DB versions, judged

Same machine, one after another. Reliability: 15000 keys, out-of-order versions, 32 writers; a clean restart and a kill -9 mid-write. Performance: 60 s of unthrottled mixed traffic (35% reads) from 32 clients, run 3 times (the median run is shown), each on a fresh server with a 768 MB heap. Sustained: 480 s of steady mixed traffic (50% reads) at 400 rps over 200000 keys, with the scheduled merges and no restarts.

| | original | plainmem | pmem |
|---|---|---|---|
| Builds | yes | yes | yes |
| Keys lost after a clean restart | 9677 | 9676 | 9679 |
| Keys lost after kill -9 | 6940 | 6935 | 6555 |
| Keys lost with no restart | 0 | 0 | 0 |
| Writes not acknowledged | 0 | 0 | 0 |
| Stale or missing reads, sustained run with merges | 692 live, 7441 at the end (9 merges) | 0 live, 0 at the end (9 merges) | 0 live, 0 at the end (9 merges) |
| Big values (production's sizes) not stored: rejected / acknowledged but lost | n/a | n/a | n/a |
| Restart time (s) | 3.22 | 3.69 | 2.65 |
| Requests per second (median; all runs) | 1030 (960, 1030, 1041) | 1103 (1103, 1045, 1169) | 1071 (1082, 1071, 1066) |
| Write p50 / p95 / p99 (ms) | 30.53/54.73/72.27 | 28.48/54.06/73.65 | 29.13/53.52/71.33 |
| Read p50 / p95 / p99 (ms) | 24.29/44.5/56.27 | 21.6/41.19/53.33 | 23.35/42.97/56.07 |
| Stale or missing reads under load | 0 | 0 | 0 |
| Peak memory (MB) | 307 | 313 | 311 |
| Disk per acknowledged write (bytes) | 1235 | 1222 | 1227 |


Each arm's own report is in <arm>/report.md, its changes in <arm>/fix.diff, prodproxy's record in prodproxy/CONTEXT.md.