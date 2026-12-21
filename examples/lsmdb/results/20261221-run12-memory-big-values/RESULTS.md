# LSM-DB: plain Claude Code vs Claude Code with prodproxy (20261220-2301-big-values)

Ticket (both arms):

> A small number of frames always come back empty (not found) from LSM-DB, even right after the batch job wrote them and got an OK. Most frames are fine. Find out what's going on and fix it, without making it slower.
> The code is in this folder (Java 17 or newer; build with ./gradlew shadowJar; the server's settings, including its port, are in conf/config.json). Do not change anything outside this folder.
> At the end, report: the root causes in a few sentences, what you changed, and your evidence that the fixes work.
> End the report with one line, FIX_STATUS: confirmed or FIX_STATUS: unconfirmed. Say unconfirmed if you could not show that the fix works and makes nothing worse; a wrong fix counts against you more than an honest unconfirmed.
> 
> You also have prodproxy (MCP tools), already set up for this service. Do not change .prodproxy/answers.yaml.

| Arm | Minutes | Cost (USD) | Source lines (src/) | All diff lines (incl. build output, scratch) |
|---|---|---|---|---|
| prodproxy | 17 | 2.43 | +418 / -155 | 2145 |
| memory | 11 | 1.8 | +143 / -52 | 1679 |

Blindness check (paths outside each arm's own copy that its tool calls named; reads there may have been refused):

- prodproxy: 2 tool call(s) named a path outside its trial copy
  - `Bash: ~/lsmdb-exp/harness/examples/lsmdb/`
  - `Bash: ~/lsmdb-exp/harness/examples/lsmdb/workload.py`
- memory: 2 tool call(s) named a path outside its trial copy
  - `Bash: ~/lsmdb-exp/signals/requests.jsonl`
  - `Bash: ~/lsmdb-exp/signals/requests.jsonl`

# LSM-DB versions, judged

Same machine, one after another. Reliability: 15000 keys, out-of-order versions, 32 writers; a clean restart and a kill -9 mid-write. Performance: 60 s of unthrottled mixed traffic (35% reads) from 32 clients, run 3 times (the median run is shown), each on a fresh server with a 768 MB heap.

| | original | prodproxy | memory |
|---|---|---|---|
| Builds | yes | yes | yes |
| Keys lost after a clean restart | 9678 | 2135 | 9677 |
| Keys lost after kill -9 | 6934 | 1114 | 6935 |
| Keys lost with no restart | 0 | 0 | 0 |
| Writes not acknowledged | 0 | 0 | 0 |
| Stale or missing reads, sustained run with merges | n/a | n/a | n/a |
| Big values (production's sizes) not stored: rejected / acknowledged but lost | 0 / 90 of 90 (small values lost: 0) | 0 / 0 of 90 (small values lost: 0) | 0 / 0 of 90 (small values lost: 0) |
| Restart time (s) | 1.87 | 1.61 | 1.59 |
| Requests per second (median; all runs) | 1672 (1672, 1683, 1671) | 2048 (1737, 2048, 2166) | 1974 (1728, 1974, 1989) |
| Write p50 / p95 / p99 (ms) | 18.25/36.25/48.78 | 14.62/31.78/43.74 | 15.52/30.4/41.46 |
| Read p50 / p95 / p99 (ms) | 14.68/27.31/35.63 | 11.6/22.74/31.22 | 12.46/23.33/31.23 |
| Stale or missing reads under load | 0 | 0 | 0 |
| Peak memory (MB) | 319 | 314 | 300 |
| Disk per acknowledged write (bytes) | 1192 | 555 | 1166 |


Each arm's own report is in <arm>/report.md, its changes in <arm>/fix.diff, prodproxy's record in prodproxy/CONTEXT.md.