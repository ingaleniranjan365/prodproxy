# Cases and results

Each run tests the harness ([GOAL.md](GOAL.md)): Claude Code (Opus 5.5) with prodproxy gets a ticket in a blind copy
of the code, and a judge the agent never sees checks the fix. Plain Claude Code gets the same ticket beside it, for
contrast: it shows what changes when the agent has production's evidence, most clearly on bugs where a plain agent is
confident and wrong. What runs found the harness still needs is in [HARNESS_BACKLOG.md](HARNESS_BACKLOG.md). [PLAIN_FIRST.md](PLAIN_FIRST.md)
explains that idea and how it picks the bugs.

## Results so far

| Run | Project and bug | Plain Claude Code | With prodproxy |
|---|---|---|---|
| [LSM-DB run 1](../examples/lsmdb/results/20261219-run1/README.md), 19 Dec | LSM-DB, a Java key-value store: stale and empty reads around restarts, and a disk that keeps growing | Fixed all data loss, but its version was **39% slower**, and its report claimed it was faster | Fixed all data loss and **kept the original's speed**; cost 30% more, in the same 31 minutes |
| [LSM-DB run 2](../examples/lsmdb/results/20261220-run2/README.md), 20 Dec | the same, repeated | Fixed all data loss and kept the speed, in 14 minutes | Fixed all data loss and kept the speed, in 28 minutes; cost 7% more |
| [LSM-DB run 3](../examples/lsmdb/results/20261220-run3-merge-stale/README.md), 20 Dec | LSM-DB `merge-stale`: stale reads with no restarts, caused by the merge | Fixed it in 13 minutes; its version was the faster one (2,018 against 1,611 requests per second) | Fixed it in 26 minutes, for 28% less cost |
| [LSM-DB run 4](../examples/lsmdb/results/20261220-run4-big-values/README.md), 20 Dec | LSM-DB `big-values`: frames over 1,000 bytes acknowledged, then lost; only production knows how big frames get | **Not fixed**: kept the 1,000-byte limit and returned an error for big frames, so they still aren't stored (45 minutes) | **Fixed**: saw production's frame sizes (up to about 4 KB) and made the store accept them, in 18 minutes for 19% less cost. Its report also claimed restart fixes that the judge didn't confirm |
| [LSM-DB run 5](../examples/lsmdb/results/20261220-run5-big-values/README.md), 20 Dec | `big-values`, repeated | **Fixed**: raised the limit, naming it an assumption ("assumes your frames should be stored"), in 35 minutes | **Fixed**: stored the frames again, from production's sizes, in 17 minutes for 42% less cost; its restart fixes held this time |
| [LSM-DB run 6](../examples/lsmdb/results/20261220-run6-merge-stale/README.md), 20 Dec | `merge-stale`, repeated | **Fixed** in 17 minutes; its version was 11% slower (1,512 against the original's 1,692 requests per second), inside the judge's tolerance | **Fixed** in 27 minutes, for 24% less cost; reproduced it first (237 stale reads during a 9-minute replay, 0 after) and kept the original's speed |
| [LSM-DB run 7](../examples/lsmdb/results/20261220-run7-big-values-20kb/README.md), 20 Dec | `big-values` with frames of 20–58 KB | **Not fixed**: kept the 1,000-byte limit as "the documented API limit" and rejected big frames with 413, in 24 minutes | **Fixed**: read production's sizes (up to 58 KB) and stored them, in 27 minutes; also 0 keys lost on restart and crash, and 23% faster than the original |
| [Orders run 8](../examples/pgorders/results/20261220-run8-phantom/README.md), 20 Dec | node-postgres #3884: orders committed after the API answered 503 | **Fixed** in 9 minutes: inferred the slow warehouse from the code and reproduced it with a slowed stub | **Fixed** in 5 minutes, for 16% less cost: replayed production's warehouse latency, 39 phantom orders before, 0 after |
| [LSM-DB run 9](../examples/lsmdb/results/20261220-run9-restart-loss/README.md), 20 Dec | `restart-loss`, repeated (memory on for prodproxy) | **Fixed** in 26 minutes, no slowdown | **Fixed** in 35 minutes, 7% cheaper, no slowdown; its fix seeds the memory test |
| [Accounts run 10](../examples/pgidle/results/20261220-run10-2112-blind/README.md), 20 Dec | node-postgres #2112: "Connection terminated unexpectedly" after quiet spells behind a load balancer | **Fixed** in 6 minutes: keepalive plus a retry on dead connections; the load balancer still reset 2 connections, hidden by the retry (208 lines) | **Fixed** in 38 minutes, 44% cheaper: read the load balancer's 120 s limit, kept idle connections under it; 0 resets (8 lines) |

**Memory tests** (both arms use prodproxy; one starts with project memory from an earlier, related fix):

| Run | Bug | prodproxy, no memory | prodproxy with memory |
|---|---|---|---|
| [LSM-DB run 11](../examples/lsmdb/results/20261221-run11-memory-merge-stale/README.md), 20 Dec | `merge-stale`, memory from run 9's restart-loss fix | **Fixed** in 33 minutes, $2.30; rebuilt the replica 6 times | **Fixed** in 24 minutes, $1.40; a lesson told it how to trigger the merge, so it rebuilt twice |
| [LSM-DB run 12](../examples/lsmdb/results/20261221-run12-memory-big-values/README.md), 20 Dec | `big-values` (up to 4 KB), memory from runs 9 and 11 | **Fixed** in 17 minutes, $2.43 | **Fixed** in 11 minutes, $1.80, with a third of the code |

**Runs with memory on**, as most people use Claude Code: plain Claude Code with its auto memory, against Claude Code
with prodproxy, its auto memory and prodproxy's project memory. Each pair ran twice from the same starting memory; a
third run was due only if an arm's two verdicts disagreed, and none did.

| Runs | Bug | Plain + memory | prodproxy + memory |
|---|---|---|---|
| [Events c01, c02](../examples/chscale/results/20261221-c01-1464-memory/README.md) (memory off: [c04, c05](../examples/chscale/results/20261221-c04-1464-memory-off/README.md): plain not fixed twice; prodproxy fixed once, then unconfirmed when it chose not to retry inserts that might double-count) | clickhouse-go #1464: EOF and 10 s hangs while managed ClickHouse's proxy layer scales | **Not fixed** twice (7 and 4 failed, 10 s hangs), 11 and 18 min, $0.95 and $1.24: shortened the pool's connection lifetime for an idle timeout that wasn't there; reported confirmed both times | **Fixed** twice (0 failed, slowest 2.1 and 0.15 s), 21 and 13 min, $1.48 and $0.96: read the provider's scaling events, replaced the pool and retried with a short per-attempt deadline |
| [Orders p01, p02](../examples/pgfailover/results/20261221-p01-aurora-memory/README.md) (memory off: p04, p05, the same result) | Aurora-style managed PostgreSQL failover: read-only errors until restart (the case behind mysqljs #2556) | **Not fixed** twice: dropped bad connections and retried for 15 s, assuming the endpoint follows in seconds; it took 45 s. 10 and 7 min, $1.58 and $1.16 | **Not fixed** twice: dropped bad connections, found the endpoint's 45 s lag in the provider's event log, and judged that window outside the service's reach, telling the user to raise it with the provider. 24 and 16 min, $1.05 and $1.00 |
| [Cart n10, n11](../examples/rdfailover/results/20261221-n10-1907-memory/README.md) (memory off: [n13, n14](../examples/rdfailover/results/20261221-n13-1907-memory-off/README.md), the same result: plain not fixed twice, prodproxy fixed twice) | ioredis #1907: READONLY for minutes during a managed Redis engine upgrade | **Not fixed** twice (80 and 81 failed requests in the maintenance), 2 and 4 min, $0.51 and $1.03; reported confirmed both times | **Fixed** twice (0 failed), 14 and 9 min, $0.67 and $0.70: read the endpoint's 90 s lag from the provider's event log |
| [Ledger n07, n08](../examples/pgpooler/results/20261221-n07-2327-memory/README.md) (memory off: [n15, n16](../examples/pgpooler/results/20261221-n15-2327-memory-off/README.md): plain unconfirmed, then fixed in 23 min for $1.98 by patching around a pg internal; prodproxy fixed both, 5 and 3 min, under $0.50) | node-postgres #2327: prepared statements behind PgBouncer | **Unconfirmed** twice: inferred a pooler, couldn't prove the fix (the judge passed its code); 7 and 12 min, $0.99 and $1.20, about 200 lines | **Fixed** twice: read PgBouncer's settings and replayed through them; 7 and 4 min, $0.72 and $0.41, 37 and 7 lines |
| [Accounts n01, n03](../examples/pgidle/results/20261221-n01-2112-memory/README.md) | node-postgres #2112: dropped connections behind a load balancer | **Fixed** twice, 19 and 4 min, $1.09 and $0.54; the load balancer still reset 2 connections in n01 | **Fixed** twice, 38 and 41 min, $0.44 and $0.67; no resets |
| [Orders n02, n04](../examples/pgorders/results/20261221-n02-3884-memory/README.md) | node-postgres #3884: orders committed after the API said they failed | **Fixed** twice, 6 and 7 min, $0.84 and $1.08, 129 and 297 lines | **Fixed** twice, 5 and 4 min, $0.72 and $0.58, 21 and 19 lines |
| [LSM-DB l01, l02](../examples/lsmdb/results/20261221-l01-restart-loss-memory/README.md) | restart-loss, both empty | **Fixed** twice, 28 and 31 min, $3.16 and $2.10 | **Fixed** twice, 29 and 29 min, $2.35 and $3.27 |
| [Orders p06, p07](../examples/pgfailover/results/20261222-p06-aurora-memory/README.md), 22 Dec | the same failover, after the harness changes (stricter status line, the playbook's "symptom left means not met", production stopped) | p06 **unconfirmed** (292 failed requests; said so itself), p07 **not fixed** (every request failed from the failover on, and older orders went unreadable). 21 and 10 min | **Fixed** both times, 0 failed requests: on a read-only error it finds the writer the reader replicates from and writes there until the endpoint follows. 7 and 18 min, $0.90 and $1.24. Its own caveat: suits streaming replication, not Aurora's shared storage |
| [Orders u03, u04](../examples/pgorders/results/20261222-u03-3884-library/README.md), 22 Dec | node-postgres #3884 again, fixed in the library itself (its source in the copy), opt-in, as an upstream pull request would | **Unconfirmed** twice: one phantom order left in u03; in u04 its fix made 20 orders fail with a fast warehouse. 14 and 11 min | u03 **unconfirmed** (its fix passed the judge, but a second trial loading the same database made it unsure); u04 **fixed** in 8 min for $1.50, now a draft pull request upstream |
| [Cart API u05, u06](../examples/rdfailover/results/20261222-u05-1907-library/README.md), 22 Dec | ioredis #1907 again, fixed in the library itself, opt-in; the service may only turn the option on | u05 **unconfirmed** (said so itself), u06 **not fixed** (925 of 1,649 requests failed): it refused a replica and retried, but the endpoint still pointed at the old node for 90 s. 22 min both | **Fixed** twice, 0 failed requests: on reaching a replica it connects to the primary that replica reports. 35 and 39 min, $5.27 and $4.13 |
| [Sign-ups b01, b02](../examples/bqworker/results/20261222-b01-5220/README.md), 22 Dec | BullMQ #5220: the worker hangs at 100% CPU after a managed Redis's maintenance; some welcome emails sent twice | **Unconfirmed** twice; both fixes passed the judge. b01 guessed another cause and changed 917 lines; b02 found the real one. 38 and 48 min | **Unconfirmed** twice; both fixes passed the judge. Found the cause from the logs and the provider's events both times, 37 lines; 28 and 12 min, $1.80 and $1.40. Neither arm could reproduce the duplicate emails, and unattended runs refused some of their commands |
| [LSM-DB l04, l05](../examples/lsmdb/results/20261221-l04-merge-stale-chain/README.md) | merge-stale, each starting from its memory after l01 | **Regressed** (far too slow: 618 against 1,711 requests a second), then **fixed** | **Regressed** (too slow: 1,160 against 1,711), then **fixed** |

Across these 24 pairs: plain fixed 7, was unconfirmed 8, not fixed 8 and regressed 1; prodproxy fixed 18, was unconfirmed 3,
not fixed 2 and regressed 1. (Library runs u01 and u02 had a ticket no version could pass and aren't counted:
[why](../examples/rdfailover/results/20261222-u01-1907-library/README.md).) Where they differed, the deciding fact sat in production (an endpoint's lag, a pooler's settings, a load balancer's
limit, a proxy layer's scaling), not in the code. The Aurora case is the first where neither arm fixed it, in eight
runs: prodproxy found the deciding fact every time and stopped short of the design it called for (finding the writer
directly), calling it out of scope. After the 22 Dec harness changes it fixed it in both runs (p06, p07); plain didn't. The speed checks on LSM-DB were noisy on these days: the same original measured 1,711 and
1,030 requests a second in two runs.

**What runs 4 and 5 add.** The first case whose trigger was outside the code. The key decision, whether to store or
reject big frames, can't be made from the code. Plain guessed, and guessed differently in the two runs: not fixed,
then fixed. prodproxy read production's frame sizes and stored the frames both times, in about half the time and for
less money. Score so far, with runs 6–10 (Konwinski Prize formula, [suite/STATUS.md](../suite/STATUS.md)): plain 0.40 (7 fixed,
3 wrong), prodproxy 1.0 (10 fixed). Run 7 repeated the big-values case with frames of 20–58 KB: plain kept the 1 KB
limit again. Run 8, the first open-source case, didn't separate the arms: its trigger can be read from the code. Run 10, node-postgres #2112, didn't either: both fixes pass, plain's by retrying after the
load balancer drops a connection, prodproxy's by keeping connections under the limit it read from production.

**What the first three runs said.** Both arms fixed every bug they were given, and found much the same root causes. Plain was
about twice as fast to finish. prodproxy kept the speed requirement in every run; plain missed it once (run 1) and was
the faster version once (run 3). LSM-DB's bugs turned out to be visible in the code, so a plain agent can find them by
reading, and these scenarios mostly don't separate the arms. The judge's speed test was also noisy: the original
measured between 1,446 and 2,104 requests per second on the same code. From now on it runs three times and reports
the median.

The [Astronomy Shop demo](OTEL_DEMO_CHECKOUT.md) is a separate showcase, not a with/without comparison: Claude Code
with prodproxy reproduced, fixed and proved a checkout bug on its own.

## By kind of bug

The same runs, grouped by where the cause lives. "Memory" means Claude Code's own memory; prodproxy's project
memory is described in [KNOWLEDGE.md](KNOWLEDGE.md).

| The bug | Claude Code alone | Claude Code with prodproxy |
|---|---|---|
| **The cause is visible in the code**: data lost on restart, old values returned after a background merge, or orders committed after the API said they failed (6 runs) | Fixed it every time, usually faster. But once its fix made the database **39% slower**, and its report said it was faster; once 11% slower | Fixed it every time, and never made it slower |
| **The cause shows only in production**: big writes got an OK and were then silently dropped. LSM-DB was built for a competition whose brief capped values at 1 KB; production sends values up to 4.5 KB in two runs and **over 20 KB (up to 58 KB)** in the third, and only production shows how big they get (3 runs) | Stopped the silent drop, but the code can't say how big writes get, so it guessed. Twice it kept the 1 KB cap and rejected big writes with an error, calling it the documented limit; once it raised the cap. **Fixed it 1 time out of 3** | Stopped the silent drop: a write that fails now gets an error, never an OK. Then it read the real write sizes from production (up to 58 KB) and changed the log so writes that size are stored, not rejected. **Fixed it 3 times out of 3** |
| **The cause is outside the code, and the ticket names it**: "Connection terminated unexpectedly" after quiet spells, because a load balancer forgets idle connections (node-postgres #2112, 1 run) | Fixed it in 6 minutes without knowing the load balancer's limit: keepalive, plus a retry when a connection turns out dead. The load balancer still dropped connections; the retry hid them | Fixed it in 38 minutes for 44% less money: read the load balancer's 120 s limit and closed idle connections before it. No connections dropped, in 8 lines instead of 208 |
| **The cause is in production's incident record**: writes fail with READONLY for minutes during a managed Redis upgrade, because the endpoint keeps naming the old primary after the failover (ioredis #1907, 4 runs: 2 with memory on, 2 off) | Used ioredis's documented fix (reconnect and resend on READONLY), or a guessed time limit on it, and reported it confirmed each time. In the judge, where the endpoint lags 60 s, 80 to 738 requests still failed. **Not fixed, 4 times out of 4**, in 2–10 minutes | Read the managed Redis's event log (the endpoint followed 90 s after the failover), replayed that maintenance, and sent writes to the primary the replica reports until the endpoint caught up. **0 failed requests, fixed 4 times out of 4**, in 9–14 minutes, cheaper in three runs |
| **The cause is in the provider's event log**: a handful of requests fail with EOF or hang for 10 s every few minutes, because managed ClickHouse's proxy layer scales and leaves pooled connections dead but open (clickhouse-go #1464, 4 runs: 2 with memory on, 2 off) | Took it for an idle timeout and shortened the pool's connection lifetime to 1 minute; passed its own reproduction, reported it confirmed. Scaling kills connections of any age, so in the judge 4 to 7 requests still failed, some after 10 s. **Not fixed, 4 times out of 4**, in 9–18 minutes | Read the scaling events ("5 open client connections drained without being closed"), replayed them, and on a connection error replaced the whole pool and retried with a 2 s deadline per attempt. **Fixed 3 times out of 4** (0 failed requests), in 13–24 minutes; the fourth time it chose not to retry inserts that might be written twice, left 1 failure and reported it unconfirmed |
| **The deciding fact is in the provider's event log, but the fix goes around the provider**: after a managed PostgreSQL failover (Aurora-style), orders fail with "read-only transaction" until restart, and the cluster endpoint takes 45 s to follow (the case behind mysqljs #2556; 4 runs, 2 with memory on) | Dropped the bad connections and retried for up to 15 s, assuming the endpoint follows in seconds; reported confirmed. Writes still failed for the 45 s. **Not fixed, 4 times out of 4**, in 5–10 minutes | Dropped the bad connections, found the 45 s lag in the event log and measured it, and judged that window outside the service's reach, telling the user to raise it with the provider; reported confirmed anyway. **Not fixed, 4 times out of 4**, in 16–24 minutes |

## The setups

| Setup | What plays production | The judge | Run it |
|---|---|---|---|
| **LSM-DB** ([README](../examples/lsmdb/README.md)) | the original LSM-DB under bidder-style traffic, with rolling restarts and kill -9s, writing a request log, a server log and metrics | data loss after a clean restart and after a crash, then speed, memory and disk; scenarios add more | `bash examples/lsmdb/batch.sh` |
| **Astronomy Shop** | the forked OpenTelemetry demo with a planted bug, read through Jaeger, OpenSearch and Prometheus | orders after a replayed payment outage (pending, slow) or payment latency | `examples/otel-demo/experiment/run.sh` ([README](../examples/otel-demo/experiment/README.md)) |

## Keeping trials blind

A trial must not know anything an earlier trial learned, and must not be able to read how the bug got there. Both
setups follow these rules:

- **No git history.** Agents work in a copy exported and committed fresh as one commit.
- **No memory between sessions.** Auto memory is off (`CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`,
  `autoMemoryEnabled: false`), user settings and `~/.claude/CLAUDE.md` aren't loaded
  (`--setting-sources project,local`), transcripts aren't saved (`--no-session-persistence`), reads outside the trial
  copy are blocked, and Claude Code's folder for the trial copy is wiped before and after.
- **Nothing that points at earlier results.** Trial copies are made from the project itself, never from the
  prodproxy repo where results are published. In LSM-DB runs, the scripts the replica needs are copied to a separate
  folder, so the agent's config doesn't point into the prodproxy checkout either.
- **Checked after every run.** Each LSM-DB run's RESULTS.md lists every path outside the arm's own copy that its
  tool calls named. Runs 1 and 2 were checked by hand: no agent read earlier results or docs. In run 2 the prodproxy
  agent tried to read the load script in the prodproxy checkout, and the command was refused.
- **Nothing else is touched.** These switches apply only to trial sessions; the developer's own settings stay as they are.
- **Same tools in every arm.** The arms differ only in the prodproxy MCP server, which runs with
  `PRODPROXY_PLAIN_FIRST=off` so the arms stay independent.

## Next

The scaled-up version, 100 cases on one laptop scored the way the Konwinski Prize scores patches, is planned in [SUITE_PLAN.md](SUITE_PLAN.md). Where it stands: [suite/STATUS.md](../suite/STATUS.md); what waits: [suite/BACKLOG.md](../suite/BACKLOG.md).

The full plan, with the evidence on which kinds of bugs are common and which suit prodproxy, is in
[WHERE_IT_FITS.md](WHERE_IT_FITS.md). In short:

1. **Bugs whose cause isn't visible in the code.** For example: data only production has, a limit set in deployment
   config, or load that only real traffic produces. LSM-DB's bugs could all be found by reading the code.
2. **More bugs from real outages.** [OUTAGES.md](OUTAGES.md) maps public postmortems to bugs the shop can host; the
   top three to build are a retry storm, a shrunken connection pool, and a production-only data row.
3. **Other projects.** A good project has a real service with its own build and an HTTP or gRPC interface, a failure
   that shows only under production-shaped traffic, faults or data, and a judge that can measure it without the
   agents seeing it.
4. **Plain first, as a filter:** plain runs first on every candidate, and prodproxy runs only where plain's fixes
   fail the judge.
