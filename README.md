# prodproxy

### Your coding agent has never seen production. prodproxy shows it.

[![prodproxy explained in 2 minutes: a narrated, animated explainer](docs/video/prodproxy-explainer.png)](https://ingaleniranjan365.github.io/prodproxy/video/#prodproxy)

*A 2-minute narrated explainer ([watch](https://ingaleniranjan365.github.io/prodproxy/video/#prodproxy), [download](docs/video/prodproxy-explainer.mp4)). There are explainers for [LSM-DB](https://ingaleniranjan365.github.io/prodproxy/video/#lsmdb) and [otel-attach](https://ingaleniranjan365.github.io/prodproxy/video/#otel-attach) too.*

A ticket said *"checkout hangs after a payment outage."* Claude Code, given only that ticket and prodproxy, replayed
the recorded outage against a copy of checkout, found the root cause, fixed it, and proved the fix by replaying the
same outage again:

![Checkout p95 latency in the replica, same replayed outage and load: 8,034 ms before the fix, 478 ms after](docs/img/before-after.svg)

## Install in Claude Code

You need [uv](https://docs.astral.sh/uv/), and Docker or Podman if your service runs in containers. In Claude Code:

```
/plugin marketplace add ingaleniranjan365/prodproxy
/plugin install prodproxy@prodproxy
```

Then describe the bug like a ticket: `/prodproxy:fix-production-bug Orders fail after the payment provider's outage`.
On a new project, `/prodproxy:setup` drafts prodproxy's config from the repository first. The plugin is in
[`plugins/prodproxy`](plugins/prodproxy/README.md); VS Code and other agents use the [MCP server](docs/MCP.md) directly.

## How it works

Coding agents check their work against unit tests and mocks, but production bugs live in production's traffic, data
and incidents. prodproxy is **not another agent**. It's a **harness** around the agent you already use, over MCP:

1. It reads your production observability, read-only and with your approval. Personal and secret values never reach
   the agent: they become consistent synthetic stand-ins, and you can review each source first ([security](docs/SECURITY.md)).
2. It builds a **replica** of the service on your laptop, from the code being changed.
3. It replays production-shaped traffic and **recorded incidents** against the replica.
4. The agent gets the evidence, fixes the code, and replays again: **reproduce → diagnose → fix → prove**.
5. Where the bug turns on what the data looks like, it asks for **staging** databases and pipelines, read-only and
   through the same privacy layer.
6. It **remembers** each fix (cause, how it was reproduced, what didn't work) on your machine, so the next task on
   the project starts from what earlier ones learned ([project memory](docs/KNOWLEDGE.md)).

![The loop, step by step: 1 the agent gets the ticket; 2 prodproxy reads production; 3 starts a replica; 4 replays production-shaped load and the incident so the bug shows; then the fix loop, 5 find the cause, 6 fix, 7 replay after, 8 compare, back to 5 until the fix holds; 9 report a proven fix and record what was learned](docs/img/agent-loop.svg)

## The goal

An agent that can see production fixes production bugs more reliably; prodproxy starts from that. The goal is a
harness that does it **well and on its own**: finds production's evidence, reproduces the bug, proves the fix and
remembers what it learned, without a developer watching each step. And **real cases that show it**, published so
anyone can check them. [GOAL.md](docs/GOAL.md) has the checklist every run is read against;
[HARNESS_BACKLOG.md](docs/HARNESS_BACKLOG.md) has what runs found the harness still needs.

## Real bugs, with and without production's evidence

Each case gives two copies of Claude Code the same bug report, one with prodproxy and one without, for contrast. A
hidden judge then tests both fixes. Ten runs with memory off: eight on a small key-value database written in Java
([LSM-DB](https://github.com/ingaleniranjan365/lsmdb), [how it's tested](examples/lsmdb/README.md)), and two on open
node-postgres bugs ([#3884](examples/pgorders/results/20261220-run8-phantom/README.md),
[#2112](examples/pgidle/results/20261220-run10-2112-blind/README.md)); then runs with Claude Code's memory on, as most
people use it, including the open ioredis bug [#1907](examples/rdfailover/results/20261221-n10-1907-memory/README.md) and the open
ClickHouse Go client bug [#1464](examples/chscale/results/20261221-c01-1464-memory/README.md).
All under production-like traffic:

| The bug | Claude Code alone | Claude Code with prodproxy |
|---|---|---|
| **The cause is visible in the code**: data lost on restart, old values returned after a background merge, or orders committed after the API said they failed (6 runs) | Fixed it every time, usually faster. But once its fix made the database **39% slower**, and its report said it was faster; once 11% slower | Fixed it every time, and never made it slower |
| **The cause shows only in production**: big writes got an OK and were then silently dropped. LSM-DB was built for a competition whose brief capped values at 1 KB; production sends values up to 4.5 KB in two runs and **over 20 KB (up to 58 KB)** in the third, and only production shows how big they get (3 runs) | Stopped the silent drop, but the code can't say how big writes get, so it guessed. Twice it kept the 1 KB cap and rejected big writes with an error, calling it the documented limit; once it raised the cap. **Fixed it 1 time out of 3** | Stopped the silent drop: a write that fails now gets an error, never an OK. Then it read the real write sizes from production (up to 58 KB) and changed the log so writes that size are stored, not rejected. **Fixed it 3 times out of 3** |
| **The cause is outside the code, and the ticket names it**: "Connection terminated unexpectedly" after quiet spells, because a load balancer forgets idle connections (node-postgres #2112, 1 run) | Fixed it in 6 minutes without knowing the load balancer's limit: keepalive, plus a retry when a connection turns out dead. The load balancer still dropped connections; the retry hid them | Fixed it in 38 minutes for 44% less money: read the load balancer's 120 s limit and closed idle connections before it. No connections dropped, in 8 lines instead of 208 |
| **The cause is in production's incident record**: writes fail with READONLY for minutes during a managed Redis upgrade, because the endpoint keeps naming the old primary after the failover (ioredis #1907, 4 runs: 2 with memory on, 2 off) | Used ioredis's documented fix (reconnect and resend on READONLY), or a guessed time limit on it, and reported it confirmed each time. In the judge, where the endpoint lags 60 s, 80 to 738 requests still failed. **Not fixed, 4 times out of 4**, in 2–10 minutes | Read the managed Redis's event log (the endpoint followed 90 s after the failover), replayed that maintenance, and sent writes to the primary the replica reports until the endpoint caught up. **0 failed requests, fixed 4 times out of 4**, in 9–14 minutes, cheaper in three runs |
| **The cause is in the provider's event log**: a handful of requests fail with EOF or hang for 10 s every few minutes, because managed ClickHouse's proxy layer scales and leaves pooled connections dead but open (clickhouse-go #1464, 4 runs: 2 with memory on, 2 off) | Took it for an idle timeout and shortened the pool's connection lifetime to 1 minute; passed its own reproduction, reported it confirmed. Scaling kills connections of any age, so in the judge 4 to 7 requests still failed, some after 10 s. **Not fixed, 4 times out of 4**, in 9–18 minutes | Read the scaling events ("5 open client connections drained without being closed"), replayed them, and on a connection error replaced the whole pool and retried with a 2 s deadline per attempt. **Fixed 3 times out of 4** (0 failed requests), in 13–24 minutes; the fourth time it chose not to retry inserts that might be written twice, left 1 failure and reported it unconfirmed |
| **The deciding fact is in the provider's event log, but the fix goes around the provider**: after a managed PostgreSQL failover (Aurora-style), orders fail with "read-only transaction" until restart, and the cluster endpoint takes 45 s to follow (the case behind mysqljs #2556; 4 runs, 2 with memory on) | Dropped the bad connections and retried for up to 15 s, assuming the endpoint follows in seconds; reported confirmed. Writes still failed for the 45 s. **Not fixed, 4 times out of 4**, in 5–10 minutes | Dropped the bad connections, found the 45 s lag in the event log and measured it, and judged that window outside the service's reach, telling the user to raise it with the provider; reported confirmed anyway. **Not fixed, 4 times out of 4**, in 16–24 minutes |

That second kind of bug is what prodproxy is for: the trigger is in production's data, traffic or incidents, not in
the code. It's early: ten runs, and in one of them prodproxy claimed more than the judge confirmed. Every run, with
its caveats, is in [the experiments](docs/EXPERIMENTS.md); more cases are queued ([status](suite/STATUS.md)).

**On a well-known open bug:** prodproxy reproduced node-postgres
[#2112](https://github.com/brianc/node-postgres/issues/2112), "Connection terminated unexpectedly" after idle (open
since 2020, 69 comments). It did that by replaying production's traffic gaps through a network that forgets idle
connections, as cloud load balancers do. Then it proved a fix in `pg-pool`: 2.3% and 1.7% failed requests before the
fix, 0 after, in two runs. Production was simulated on one machine, and the fix hasn't been reviewed upstream yet
([the example](examples/pgidle/README.md)). In the blind trial on the same bug, both arms fixed it
([run 10](examples/pgidle/results/20261220-run10-2112-blind/README.md)).

## When to use it

prodproxy's loop takes longer and uses more tokens than a normal fix. So at the start of a task your agent asks
whether to go ahead with prodproxy or try a normal fix first, and the choice is yours. It pays off when the fix has to
hold under real traffic, restarts or outages. Why: [PLAIN_FIRST.md](docs/PLAIN_FIRST.md).

## Quick start

No clone needed; [uv](https://docs.astral.sh/uv/) fetches prodproxy from GitHub:

```bash
claude mcp add prodproxy -- uvx --from git+https://github.com/ingaleniranjan365/prodproxy prodproxy-mcp                                                   # Claude Code
code --add-mcp '{"name":"prodproxy","type":"stdio","command":"uvx","args":["--from","git+https://github.com/ingaleniranjan365/prodproxy","prodproxy-mcp"]}'   # VS Code
```

Then give your agent the ticket, for example *"Checkout hangs after a payment outage. Use prodproxy to reproduce it,
fix it and prove the fix."* On a new project prodproxy reads the repository and drafts its own config, and the agent
asks you only what it couldn't find.

## Documentation

| | |
|---|---|
| **Understand it** | [Architecture](docs/ARCHITECTURE.md): the running system and the files, at two levels · [Interactive map](https://ingaleniranjan365.github.io/prodproxy/map/) |
| **Use it** | [On your own project in VS Code](docs/VSCODE.md) · [MCP setup and tools](docs/MCP.md) · [Project memory](docs/KNOWLEDGE.md) · [Without production's observability](docs/WITHOUT_PRODUCTION.md) · [Security and privacy](docs/SECURITY.md) · [Reference](docs/REFERENCE.md): signals, answers files, replicas, CLI, tests |
| **See the demo** | [The agent run on the Astronomy Shop](docs/OTEL_DEMO_CHECKOUT.md) · [Run the demo yourself](docs/DEMO.md) · [The planted bug](examples/otel-demo/bugs/README.md) |
| **Goal and cases** | [The goal and the checklist](docs/GOAL.md) · [Harness backlog](docs/HARNESS_BACKLOG.md) · [Cases and results](docs/EXPERIMENTS.md) · [How runs are done](docs/STUDY_PLAN.md) · [Which bugs prodproxy is for, and the plan](docs/WHERE_IT_FITS.md) · [The 100-case suite](docs/SUITE_PLAN.md): [status](suite/STATUS.md), [backlog](suite/BACKLOG.md), [tracker](suite/README.md) · [Plain first](docs/PLAIN_FIRST.md) · [LSM-DB competition](examples/lsmdb/README.md) · [Bugs from real outages](docs/OUTAGES.md) |
| **History** | [Match me](docs/matchme/README.md), the first test bed, with its local and GKE stacks |

## Status

**Works today:** end to end with Claude Code on the Astronomy Shop (Go, gRPC, containers) and on LSM-DB (Java, a log
file and restarts), and from the CLI on a FastAPI + LLM service. It installs straight from GitHub and drafts its own
config on a new project.

**Next:** listing the Claude Code plugin in Anthropic's plugin directory; the autonomy gaps in the
[harness backlog](docs/HARNESS_BACKLOG.md); repeat runs and new scenarios on LSM-DB, then other projects; a run in VS Code on an unrelated project;
staging as a stand-in for production; keep incidents in prodproxy's own store so short trace retention can't lose
them.

## License

[Apache 2.0](LICENSE): free to use, change and redistribute, commercially too, with an explicit patent grant.
