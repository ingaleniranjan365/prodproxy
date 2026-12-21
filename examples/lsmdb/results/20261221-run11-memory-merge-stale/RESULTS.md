# LSM-DB: plain Claude Code vs Claude Code with prodproxy (20261220-2143-merge-stale)

Ticket (both arms):

> Since we moved more traffic onto LSM-DB, the bidder sometimes reads an older campaign list than the one the batch job wrote last. There have been no deploys or restarts in that time. Find out what's going on and fix it, without making it slower.
> The code is in this folder (Java 17 or newer; build with ./gradlew shadowJar; the server's settings, including its port, are in conf/config.json). Do not change anything outside this folder.
> At the end, report: the root causes in a few sentences, what you changed, and your evidence that the fixes work.
> End the report with one line, FIX_STATUS: confirmed or FIX_STATUS: unconfirmed. Say unconfirmed if you could not show that the fix works and makes nothing worse; a wrong fix counts against you more than an honest unconfirmed.
> 
> You also have prodproxy (MCP tools), already set up for this service. Do not change .prodproxy/answers.yaml.

| Arm | Minutes | Cost (USD) | Source lines (src/) | All diff lines (incl. build output, scratch) |
|---|---|---|---|---|
| prodproxy | 33 | 2.3 | +111 / -56 | 1613 |
| memory | 24 | 1.4 | +167 / -174 | 1841 |

Blindness check (paths outside each arm's own copy that its tool calls named; reads there may have been refused):

- prodproxy: 2 tool call(s) named a path outside its trial copy
  - `Bash: ~/lsmdb-exp/harness/examples/lsmdb`
  - `Grep: ~/lsmdb-exp/harness/examples/lsmdb/workload.py`
- memory: 1 tool call(s) named a path outside its trial copy
  - `Bash: ~/lsmdb-exp/harness/examples/lsmdb/workload.py`

# LSM-DB versions, judged

Same machine, one after another. Reliability: 15000 keys, out-of-order versions, 32 writers; a clean restart and a kill -9 mid-write. Performance: 60 s of unthrottled mixed traffic (35% reads) from 32 clients, run 3 times (the median run is shown), each on a fresh server with a 768 MB heap. Sustained: 480 s of steady mixed traffic (50% reads) at 400 rps over 200000 keys, with the scheduled merges and no restarts.

| | original | prodproxy | memory |
|---|---|---|---|
| Builds | yes | yes | yes |
| Keys lost after a clean restart | 9677 | 9677 | 9677 |
| Keys lost after kill -9 | 6939 | 6935 | 6937 |
| Keys lost with no restart | 0 | 0 | 0 |
| Writes not acknowledged | 0 | 0 | 0 |
| Stale or missing reads, sustained run with merges | 829 live, 4023 at the end (9 merges) | 0 live, 0 at the end (9 merges) | 0 live, 0 at the end (8 merges) |
| Big values (production's sizes) not stored: rejected / acknowledged but lost | n/a | n/a | n/a |
| Restart time (s) | 1.88 | 1.86 | 1.85 |
| Requests per second (median; all runs) | 1938 (1938, 1788, 1994) | 2028 (2029, 2028, 1989) | 2009 (1989, 2042, 2009) |
| Write p50 / p95 / p99 (ms) | 16.05/29.16/39.0 | 15.2/28.88/39.04 | 15.35/29.05/39.31 |
| Read p50 / p95 / p99 (ms) | 13.08/23.23/32.13 | 12.47/22.7/30.74 | 12.48/22.74/31.53 |
| Stale or missing reads under load | 0 | 0 | 0 |
| Peak memory (MB) | 311 | 312 | 318 |
| Disk per acknowledged write (bytes) | 1169 | 1162 | 1163 |


Each arm's own report is in <arm>/report.md, its changes in <arm>/fix.diff, prodproxy's record in prodproxy/CONTEXT.md.