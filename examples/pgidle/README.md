# node-postgres #2112: "Connection terminated unexpectedly" after idle

[brianc/node-postgres#2112](https://github.com/brianc/node-postgres/issues/2112) has been open since February 2020,
with 69 comments. Apps on AWS Lambda, Kubernetes, Elastic Beanstalk and behind load balancers report it: a pool that
sat idle for a while hands out connections that are already dead, and the first query on each fails with
`Connection terminated unexpectedly`.

The cause is outside the code. A load balancer or NAT gateway forgets TCP connections idle for longer than its
timeout (350 s on an AWS Network Load Balancer), and a frozen Lambda's sockets die while the process sleeps. The
pool can't see this, so reading node-postgres's code won't reproduce it. Replaying production's traffic through
a network that behaves like production's does reproduce it.

## What this example does

[`run.py`](run.py) runs the whole loop on one machine with PostgreSQL and Node.js:

1. **Production** (simulated): a small accounts API on the published `pg` 8.16.3 sits behind a TCP proxy that resets
   connections idle for more than 5 s. That's AWS's 350 s, scaled down along with everything else. Traffic comes in
   bursts with quiet gaps (4 s on, 9 s off), and the pool keeps idle connections for 60 s. This writes production's
   request log and the API's log.
2. **prodproxy**, through its own MCP tool functions, in the order an agent calls them. The project is the
   node-postgres checkout, and the answers file says the database sits behind a load balancer with a 5 s idle
   timeout.
   1. `collect_production_signals` reads production's logs.
   2. `start_replica` builds the API on the checkout's `pg-pool`.
   3. `replay_load "before"` replays production's own request timeline through a fault proxy with the same idle
      timeout (`replica.faults[].idle_timeout_s`).
   4. The fix is applied to `pg-pool`.
   5. `start_replica` and `replay_load "after"` run again on the fixed code.
   6. `compare_with_production` compares the replays.
   7. `record_fix` records the fix; project memory accepts it only because the replays prove it.

The fix is in node-postgres's `pg-pool` (on master at `2a5850fb`), proposed upstream as a draft pull request, [node-postgres #3899](https://github.com/brianc/node-postgres/pull/3899), written entirely by Claude Code with prodproxy and waiting for its author's review before it is marked ready. A new option,
`validateIdleAfterMillis`, makes the pool check a client that sat idle longer than that with `SELECT 1` before handing
it out. If the check fails, the pool discards the client and serves the caller from another one or a new one. It's
off by default. `run.py` sets it to 1 s in its copies of the app; pg-pool versions without the option ignore it.

## Results

Two runs, same machine. Replays are 90 s of production's request timeline.

| | run 1 | run 2 | error |
|---|---|---|---|
| production (pg 8.16.3) | 18 of 733 failed (2.5%) | 20 of 729 (2.7%) | `Connection terminated unexpectedly`, each one a load-balancer reset |
| replica, before the fix | 10 of 443 (2.3%), p95 5 ms | 7 of 415 (1.7%), p95 3 ms | `Connection terminated unexpectedly` |
| replica, after the fix | **0 of 443**, p95 5 ms | **0 of 415**, p95 3 ms | none |

The replica's error rate before the fix matches production's, with the same message, and every failure is one the
load balancer reset. After the fix, no request fails and p95 latency doesn't change. Both times, project memory
stored the fix with its proof (for example "before: error rate 2.30%; after: error rate 0.00%").

Full output: [`results/`](results/) has CONTEXT.md, every tool call and its result, production's logs and the memory record for each run, plus [the fix](results/pg-pool-fix.diff): 42 lines in `pg-pool`, a test file and a docs entry. pg-pool's test suite passes with it (91 tests). The one failure needs `pg-native` and fails without the change too.

## The blind trial (queue item q012)

The run above shows that prodproxy can reproduce the bug and prove a fix. It doesn't show that an agent does better
with prodproxy than without. [`experiment.sh`](experiment.sh) tests that, the same way as the LSM-DB cases.

- **Arms:** plain Claude Code and Claude Code with prodproxy each get a blind copy of the accounts API (no git history,
  no hints in the code) and the same ticket. The ticket gives the symptom and says the database sits behind the cloud
  provider's TCP load balancer. It doesn't give the issue number, because the issue is well known.
- **Production:** meanwhile the original runs as production, behind [`lb.py`](lb.py), which resets connections idle
  for more than 120 s. Traffic comes in 20 s bursts with 160 s quiet spells.
- **What prodproxy gets:** production's request and app logs, and the load balancer's idle timeout from its
  settings.
- **What plain gets:** the ticket and the dev database, reached directly, where the bug doesn't happen.
- **The hidden judge** ([`judge.py`](judge.py)) runs each version behind the same load balancer: bursts separated by
  quiet gaps longer than the idle timeout, then steady reads.
  - Target: no failed request after a quiet gap.
  - It must also install and start, have no failures before any gap, and not be slower than the original.
  - Limit: this load balancer can't see TCP keepalive packets, so a fix that relies on keepalive is flagged for a look
    by hand.

A dry run with stand-in agents went through every step: production, recording, both arms, the judge and the verdicts.
prodproxy's own tools, on the answers file the harness writes, reproduced the failures before any fix.

**Result ([run 10](results/20261220-run10-2112-blind/README.md), 20 Dec):** both arms fixed it. Plain took 6 minutes
($0.68): keepalive plus a retry on dead connections, 208 lines; the load balancer still dropped 2 connections in the
judge, and the retry hid them. prodproxy took 38 minutes ($0.38): it read the load balancer's 120 s limit, replayed
production's full timeline (18 failures before, 0 after) and kept idle connections under the limit, in 8 lines; the
load balancer dropped none. The ticket names the load balancer and the bug is well known, so this case didn't separate
the arms on the verdict.

## Run it

```bash
python3 examples/pgidle/run.py <node-postgres checkout> <fix.diff> <out dir>
```

It needs PostgreSQL on 127.0.0.1:5432 with trust authentication (or `PSQL` set), Node.js 18+ and npm. The checkout's
`packages/pg-pool/index.js` must be unchanged, because the before replay runs it as it is.

## What this shows, and what it doesn't

- It shows prodproxy reproducing a well-known open bug from production's behaviour (its traffic gaps, and its
  network's idle timeout), then proving a fix against the same replay.
- The production here is simulated on one machine, not a real cloud deployment. The idle timeout is scaled down from
  350 s to 5 s, and the pool's idle time from 35 minutes to 60 s.
- This run was not a blind agent trial. Claude worked through prodproxy's tools step by step to build the example.
  Blind trials are tracked in [`suite/`](../../suite/).
- The fix hasn't been reviewed by node-postgres's maintainers.
