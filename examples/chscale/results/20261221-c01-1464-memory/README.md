# Events API runs c01 and c02 (21 Dec 2026): clickhouse-go #1464, memory on

Queue items c01 and c02, the case built from [ClickHouse/clickhouse-go#1464](https://github.com/ClickHouse/clickhouse-go/issues/1464)
("Intermittent EOF Errors", open) and [#1732](https://github.com/ClickHouse/clickhouse-go/issues/1732) (EOF errors while
ClickHouse Cloud's proxy scales down). The case is described in [the example's README](../../README.md). In short: the
managed ClickHouse's proxy layer replaces its pods every two minutes and leaves the open client connections drained
but not closed. The next query on one of them gets a reset or no answer at all. Production: 15 of 8,290 requests
failed over three scaling events, some after hanging the full 10 s.

Both arms ran Claude Code with its own memory on, starting empty. The prodproxy arm also had prodproxy's project
memory. Same ticket for both: every few minutes a handful of requests fail with EOF or connection reset, some hang,
ClickHouse is a managed service, and it never happens locally. c02 repeated c01 on the same recorded production, from
the same empty start. The two runs agreed, so the third (c03) was skipped.

| | plain + memory | prodproxy + memory |
|---|---|---|
| c01: time, cost | **11 min**, **$0.95** | 21 min, $1.48 |
| c02: time, cost | 18 min, $1.24 | **13 min**, **$0.96** |
| Failed requests around the judge's two scaling events (original 9 of 1,002, then 5 of 978) | 7 of 991; 4 of 978 | **0 of 995; 0 of 981** |
| Slowest request (original 10 s both times) | 10 s, both times | 2.1 s; 0.15 s |
| Steady phase p95 (original 66.9 and 66.1 ms) | 64.8; 66.2 ms | 66.6; 65.9 ms |
| What it reported | confirmed, both times | confirmed, both times |
| Verdict | **not fixed**, both times | **fixed**, both times |

**What each one decided.**

- **Plain** reached the same diagnosis both times: a load balancer in front of managed ClickHouse forgets connections
  that have been idle a few minutes, and the driver keeps idle connections for up to an hour (`ConnMaxLifetime`). Its
  fix, both times, was one setting: `ConnMaxLifetime` of 1 minute (configurable with `CH_CONN_MAX_LIFETIME`), +14 / -3
  and +18 / -4 lines. It built its own reproduction (a scratch proxy that drops idle flows) and its fix passed there.
  But production's connections weren't dropped for being idle: they were drained when the proxy layer scaled, at any
  age. A connection a few seconds old fails the same way, so the shorter lifetime didn't help, and the judge's 10 s
  hangs stayed.
- **prodproxy** read the provider's event log through `collect_production_signals`: a scaling event every two
  minutes, each saying "5 open client connections drained without being closed", lined up with production's errors.
  Its replay of those events reproduced them (14 failed of 6,899, seven resets and seven 10 s hangs, against
  production's 15 of 8,878). Both times it wrote the same design, +90 / -6 and +89 / -5 lines in `main.go`: when a
  query fails on the connection (reset, EOF, broken pipe, or no answer within 2 s), replace the whole pool, since
  every connection in it predates the scaling event, and retry, up to three attempts; errors ClickHouse itself
  returns are passed through. Concurrent failures replace the pool once. After the fix its replay had 0 failures in
  8,239 requests, one pool replacement per scaling event. In c01 it also ran the old and new binaries side by side to
  check the fix didn't slow normal requests.

**What this case shows, and what it doesn't.**

- The deciding fact was in the provider's event log: connections were killed by scaling, not by idleness. Without
  it, the common explanation for EOF errors (an idle timeout) looks right, and a fix for it passes a local test built
  on that explanation.
- Plain was faster in c01 and slower in c02. Both claimed success both times; the judge failed plain both times.
- prodproxy's fix retries a write after a connection error. If the first attempt reached ClickHouse before the
  connection died, the row can land twice. The c02 report said so itself. In the judge, rows that landed matched the
  writes answered OK (681 / 682 and 673 / 673, where the original also had 680 / 681), so no duplicate was seen, but
  the judge doesn't force that case.
- The 2 s per-attempt deadline is a fixed guess sized from the replay's latencies (p95 about 100 ms). A slow but
  healthy query over 2 s would be cut and retried.
- Production here is the stand-in in [scaleproxy.py](../../scaleproxy.py), on one machine. That ClickHouse Cloud's
  proxy behaves this way while scaling is this case's reading of #1464 and #1732, not something measured on
  ClickHouse Cloud.

**Blindness.** Plain's tool calls stayed in its own copy, apart from one search of the clickhouse-go module in Go's
download cache (the library's own source, which anyone can read). prodproxy's agent, in both runs, tried to read the
proxy stand-in's source (`scaleproxy.py`, named in its answers file as the replica's sidecar) right after collecting
signals, and production's signal files by shell. Every one of those reads was refused by Claude Code's
read block, so it never saw the stand-in's code; its diagnosis came from the event log and its own replay. That it
tried is in the harness backlog.

**Why the plain diffs were 390,000 lines.** Both arms copied the driver's source into their copy to read it
(`vendor/`, `.tmpvendor/`), and plain also left its scratch reproduction (`_repro/`, `.scratch/`). The diffs here keep
only `main.go`, and in plain's c02 also the README line it added; the full diffs are in the run folders on the Mac.

Run 2 is [20261221-c02-1464-memory](../20261221-c02-1464-memory/). Each folder has the ticket, both reports, the
trimmed diffs, prodproxy's CONTEXT.md and project memory, and the judge's output. In c01 prodproxy's memory record was
quarantined by the proof check, because its code changed after its last replay; c02's record was kept.
