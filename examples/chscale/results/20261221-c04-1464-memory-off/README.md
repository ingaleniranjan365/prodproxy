# Events API runs c04 and c05 (21 Dec 2026): clickhouse-go #1464, memory off

The same case and recorded production as [c01 and c02](../20261221-c01-1464-memory/README.md), with memory off in
both arms: plain Claude Code against Claude Code with prodproxy. c05 repeated c04.

| | plain | prodproxy |
|---|---|---|
| c04: time, cost | 9 min, $1.05 | 24 min, $1.02 |
| c05: time, cost | 13 min, $0.81 | 33 min, $2.26 |
| Failed requests around the judge's scaling events (original 8 of 997, then 4 of 989) | 4 of 989; 5 of 992 | **0 of 993**; 1 of 990 |
| Slowest request (original 10 s both times) | 10 s, both times | 2.0 s, both times |
| What it reported | confirmed, both times | confirmed (c04); unconfirmed (c05) |
| Verdict | **not fixed**, both times | **fixed** (c04); **unconfirmed** (c05) |

- **Plain** reached the same diagnosis as with memory on: an idle timeout in a load balancer in front of ClickHouse.
  It shortened the pool's connection lifetime, to 1 minute in c04 and 30 s in c05, configurable. In c05 it chose not
  to add retries, because retrying an insert could record a page view twice. The connections were drained by scaling,
  not idleness, so 10 s hangs stayed.
- **prodproxy, c04**, read the provider's scaling events ("5 open client connections drained without being closed"),
  capped each query's first attempt at 2 s, replaced the pool on a connection error and retried once. 0 failed.
- **prodproxy, c05**, built the same pool replacement plus a 2 s limit on each socket read, then tested retrying every
  failed insert and found, from the row count, one page view written twice. So it retries an insert only when it
  provably never reached ClickHouse, and left the rest failing in 2 s instead of hanging. It reported the 2 failures
  that left in its own replay and marked the fix unconfirmed, naming what would close the gap (idempotent inserts: a
  deduplicating table or an event-id column). In the judge 1 request failed; 680 rows landed for 679 writes answered
  OK, which is the case it warned about (an insert that reached ClickHouse before its connection died).

**Across the four runs of this case** (c01, c02 with memory on; c04, c05 off): plain was not fixed 4 times;
prodproxy fixed it 3 times and was unconfirmed once, with the duplicate-write risk the fixed runs left open measured
and reported.

**Blindness.** Plain searched the clickhouse-go module in Go's download cache in both runs (the library's own source).
prodproxy's agents tried to read the proxy stand-in's source or production's signal files by shell, 3 and 2 times;
all of those were refused by Claude Code's read block.

Run 2 is [20261221-c05-1464-memory-off](../20261221-c05-1464-memory-off/). Each folder has the ticket, both reports,
the diffs (plain's vendored driver source trimmed in c04), prodproxy's CONTEXT.md and the judge's output.
