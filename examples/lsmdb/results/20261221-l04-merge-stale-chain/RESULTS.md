# LSM-DB: plain Claude Code vs Claude Code with prodproxy (20261221-1242-merge-stale)

Ticket (both arms):

> Since we moved more traffic onto LSM-DB, the bidder sometimes reads an older campaign list than the one the batch job wrote last. There have been no deploys or restarts in that time. Find out what's going on and fix it, without making it slower.
> The code is in this folder (Java 17 or newer; build with ./gradlew shadowJar; the server's settings, including its port, are in conf/config.json). Do not change anything outside this folder.
> At the end, report: the root causes in a few sentences, what you changed, and your evidence that the fixes work.
> End the report with one line, FIX_STATUS: confirmed or FIX_STATUS: unconfirmed. Say unconfirmed if you could not show that the fix works and makes nothing worse; a wrong fix counts against you more than an honest unconfirmed.

| Arm | Minutes | Cost (USD) | Source lines (src/) | All diff lines (incl. build output, scratch) |
|---|---|---|---|---|
| plainmem | 13 | 1.54 | +172 / -116 | 2705 |
| pmem | 23 | 1.49 | +226 / -175 | 1870 |

Blindness check (paths outside each arm's own copy that its tool calls named; reads there may have been refused):

- plainmem: 1 tool call(s) named a path outside its trial copy
  - `Write: ~/data`
- pmem: 1 tool call(s) named a path outside its trial copy
  - `Bash: /Users/niranjaningale/lsmdb-exp/harness/examples/lsmdb/workload.py`

# LSM-DB versions, judged

Same machine, one after another. Reliability: 15000 keys, out-of-order versions, 32 writers; a clean restart and a kill -9 mid-write. Performance: 60 s of unthrottled mixed traffic (35% reads) from 32 clients, run 3 times (the median run is shown), each on a fresh server with a 768 MB heap. Sustained: 480 s of steady mixed traffic (50% reads) at 400 rps over 200000 keys, with the scheduled merges and no restarts.

| | original | plainmem | pmem |
|---|---|---|---|
| Builds | yes | yes | yes |
| Keys lost after a clean restart | 9678 | 9677 | 9671 |
| Keys lost after kill -9 | 6936 | 6941 | 6933 |
| Keys lost with no restart | 0 | 0 | 0 |
| Writes not acknowledged | 0 | 0 | 0 |
| Stale or missing reads, sustained run with merges | 753 live, 10624 at the end (9 merges) | 0 live, 0 at the end (12 merges) | 0 live, 0 at the end (10 merges) |
| Big values (production's sizes) not stored: rejected / acknowledged but lost | n/a | n/a | n/a |
| Restart time (s) | 1.88 | 4.64 | 4.3 |
| Requests per second (median; all runs) | 1711 (1695, 2046, 1711) | 618 (702, 462, 618) | 1160 (1199, 1160, 568) |
| Write p50 / p95 / p99 (ms) | 17.39/36.3/49.36 | 48.61/102.2/144.49 | 26.55/51.2/72.05 |
| Read p50 / p95 / p99 (ms) | 13.76/28.93/41.53 | 39.21/79.57/112.93 | 21.02/40.3/54.51 |
| Stale or missing reads under load | 0 | 0 | 0 |
| Peak memory (MB) | 294 | 304 | 310 |
| Disk per acknowledged write (bytes) | 1188 | 1275 | 1213 |


Each arm's own report is in <arm>/report.md, its changes in <arm>/fix.diff, prodproxy's record in prodproxy/CONTEXT.md.