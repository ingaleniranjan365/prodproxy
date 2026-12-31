# prodproxy

<!-- mcp-name: io.github.ingaleniranjan365/prodproxy -->

### ~~Attention~~ Observability is all your AI agent needs.

**[Website and results](https://ingaleniranjan365.github.io/prodproxy/)** · [PyPI](https://pypi.org/project/prodproxy/) · [VS Code](https://marketplace.visualstudio.com/items?itemName=ingaleniranjan365.prodproxy) ·
[JetBrains](https://plugins.jetbrains.com/plugin/37600-prodproxy) · [The post behind it: bugs that only exist in production](https://niranjan-ingale.web.app/writing/production-bugs/)

<a href="https://glama.ai/mcp/servers/ingaleniranjan365/prodproxy"><img width="380" height="200" src="https://glama.ai/mcp/servers/ingaleniranjan365/prodproxy/badge" alt="prodproxy MCP server on Glama" /></a>

prodproxy gives your coding agent what engineers use to fix production bugs: **observability** (traces, logs,
metrics, a provider's incident log) and **the data behind it** (staging databases and pipelines). Then it runs a copy
of your service on your laptop, so the agent can reproduce the bug, fix it, and prove the fix under the same traffic
and the same incident.

![prodproxy in 50 seconds: Attention, struck through; Observability is all your AI agent needs. The real outage replayed on a laptop, the fix proven, and the scores](docs/video/prodproxy-reel.gif)

*prodproxy in 50 seconds. With music: [on the website](https://ingaleniranjan365.github.io/prodproxy/) or [download the MP4](docs/video/prodproxy-reel.mp4). There are explainers for [LSM-DB](https://ingaleniranjan365.github.io/prodproxy/video/#lsmdb) and [otel-attach](https://ingaleniranjan365.github.io/prodproxy/video/#otel-attach) too.*

A ticket said *"checkout hangs after a payment outage."* Claude Code, given only that ticket and prodproxy, replayed
the recorded outage against a copy of checkout, found the root cause, fixed it, and proved the fix by replaying the
same outage again:

![Checkout p95 latency in the replica, same replayed outage and load: 8,034 ms before the fix, 478 ms after](docs/img/before-after.svg)

## Before you install

| You need | Why | Check |
|---|---|---|
| [uv](https://docs.astral.sh/uv/getting-started/installation/) | runs prodproxy; it fetches Python 3.11+ itself if you don't have it | `uv --version` |
| [Docker](https://docs.docker.com/get-started/get-docker/) or [Podman](https://podman.io/docs/installation), running | only if your service builds or runs in containers | `docker ps` or `podman ps` |
| What your service needs to build and run (Node, a JDK, Go...) | the replica is your service, built from your working copy | the build command in your README |
| Read-only access to your observability, if you have it (Jaeger, OpenSearch, Prometheus, log files, a provider's event log) | the evidence. Without it, prodproxy attaches OpenTelemetry to a local run and works from that ([what it supports](#what-it-works-with)) | |

You don't have to get the last three right up front. `/prodproxy:setup` reads your repository, and if a tool the
replica needs is missing, your agent tells you what to install, with a link, before it builds anything. It never
installs anything itself. Without uv the server can't start at all, so install it first.

## Install in Claude Code

In a Claude Code session in your project:

```
/plugin marketplace add ingaleniranjan365/prodproxy
/plugin install prodproxy@prodproxy
```

If Claude Code says `Run /reload-plugins to apply`, do that. To check it worked, type `/prodproxy:` and you should see
`fix-production-bug` and `setup`; `/mcp` should list `prodproxy` as connected. From your shell instead:
`claude plugin install prodproxy --marketplace ingaleniranjan365/prodproxy`.

Then:

1. `/prodproxy:setup` drafts prodproxy's config (`.prodproxy/answers.yaml`) from the repository and asks you only what
   it couldn't find.
2. Describe the bug like a ticket: `/prodproxy:fix-production-bug Orders fail after the payment provider's outage`.

The plugin is in [`plugins/prodproxy`](plugins/prodproxy/README.md); VS Code and other agents use the
[MCP server](docs/MCP.md) directly (below).

## How it works

Coding agents check their work against unit tests and mocks. Production bugs show up in observability (what happened:
traffic, latency, errors, a provider's failover) and turn on data (what it happened to: the shape of real records). An
agent needs both. prodproxy is **not another agent**. It's a **harness** around the agent you already use, over MCP:

1. It reads your **observability**: traces, logs, metrics and a provider's incident log, read-only and with your approval. Personal and secret values never reach
   the agent: they become consistent synthetic stand-ins, and you can review each source first ([security](docs/SECURITY.md)).
2. It builds a **replica** of the service on your laptop, from the code being changed.
3. It replays production-shaped traffic and **recorded incidents** against the replica.
4. The agent gets the evidence, fixes the code, and replays again: **reproduce → diagnose → fix → prove**.
5. It reads the **data**: where the bug turns on what records look like, it asks for staging databases and pipelines,
   read-only and through the same privacy layer. Observability with staging data often explains what neither does alone.
6. It **remembers** each fix (cause, how it was reproduced, what didn't work) on your machine, so the next task on
   the project starts from what earlier ones learned ([project memory](docs/KNOWLEDGE.md)).

![The loop, step by step: 1 the agent gets the ticket; 2 prodproxy reads production; 3 starts a replica; 4 replays production-shaped load and the incident so the bug shows; then the fix loop, 5 find the cause, 6 fix, 7 replay after, 8 compare, back to 5 until the fix holds; 9 report a proven fix and record what was learned](docs/img/agent-loop.svg)

## The goal

An agent that can see production fixes production bugs more reliably; prodproxy starts from that. The goal is a
harness that does it **well and on its own**: finds production's evidence, reproduces the bug, proves the fix and
remembers what it learned, without a developer watching each step. And **real cases that show it**, published so
anyone can check them. [GOAL.md](docs/GOAL.md) has the checklist every run is read against;
[HARNESS_BACKLOG.md](docs/HARNESS_BACKLOG.md) has what runs found the harness still needs.

## Real bugs, with and without observability

Each case gives two copies of Claude Code the same bug report, one with prodproxy and one without. A hidden judge then
tests both fixes under production-like traffic. Scored the way the [K Prize](https://www.kaggle.com/competitions/konwinski-prize)
scores coding agents: the K Prize is Andy Konwinski's $1M competition on Kaggle for AI that fixes real GitHub issues,
and it counts a wrong fix against an agent as much as a right fix counts for it. Across every run so far:

| | Fixed | Wrong | Unconfirmed | Score |
|---|---|---|---|---|
| Claude Code alone | 16 | 18 | 9 | **−0.05** |
| Claude Code with prodproxy | 36 | 5 | 4 | **0.69** |

The gap comes from one kind of bug. When the cause is visible in the code, both fix it. When the trigger shows only in
observability or data (how big real writes get, how long a provider's endpoint takes to follow a failover, what a
scaling event does to pooled connections) the agent alone guesses, passes its own test, and reports the fix confirmed:

| The bug | Alone | With prodproxy |
|---|---|---|
| Cause visible in the code (LSM-DB restarts and merges, node-postgres #3884) | fixed, once 39% slower while claiming faster | fixed, never slower |
| Size of production's writes decides the fix (LSM-DB big values) | guessed the size; fixed 1 of 3 | fixed 3 of 3, from production's sizes |
| Managed Redis upgrade leaves writes READONLY for minutes ([ioredis #1907](examples/rdfailover/results/20261221-n10-1907-memory/README.md)) | used the documented fix; not fixed, 4 of 4 | read the provider's event log; fixed 4 of 4 |
| Managed ClickHouse scaling leaves pooled connections dead ([clickhouse-go #1464](examples/chscale/results/20261221-c01-1464-memory/README.md)) | not fixed, 4 of 4 | fixed 3 of 4; the fourth honestly unconfirmed |
| Managed PostgreSQL failover, endpoint follows 45 s later ([before](examples/pgfailover/results/20261221-p01-aurora-memory/README.md), [after the harness changes](examples/pgfailover/results/20261222-p06-aurora-memory/README.md)) | not fixed, 6 of 6 (plus 1 unconfirmed) | first 4 runs: found the 45 s, called it out of scope. After the harness changes: fixed 2 of 2 |

The last row lost for both until the harness changed: told that a symptom left anywhere in its own replay means the ask isn't met, prodproxy kept going and fixed it twice, with a caveat it stated itself (its writer lookup suits streaming replication, not Aurora's shared storage). Every run, with its caveats, cost and
timing, is in [the experiments](docs/EXPERIMENTS.md); more cases are queued ([status](suite/STATUS.md)).

### The open-source issues

Every fix below was written entirely by Claude Code (Opus 5.5) with prodproxy; no person edited the code. Where the
fix belongs in the library, it goes upstream as a **draft** pull request that says so, and I review each one before
marking it ready for the maintainers.

| Issue | prodproxy's fix | Upstream |
|---|---|---|
| [node-postgres #2112](https://github.com/brianc/node-postgres/issues/2112): "Connection terminated unexpectedly" after idle, behind a load balancer (open since 2020) | An opt-in pool option that checks a long-idle client with `SELECT 1` before handing it out; failed requests went from 2.3% and 1.7% to 0 in two runs ([details](examples/pgidle/README.md)) | Draft: [node-postgres #3899](https://github.com/brianc/node-postgres/pull/3899) |
| [node-postgres #3884](https://github.com/brianc/node-postgres/issues/3884): orders committed after the API said they failed | In the application: a server-side `statement_timeout`, and a connection goes back to the pool only after a successful ROLLBACK ([run 8](examples/pgorders/results/20261220-run8-phantom/README.md)). Then in node-postgres itself: an opt-in `destroyOnQueryTimeout` that cancels a timed-out query and closes its connection, so the transaction rolls back; 38 phantom orders to 0 ([run u04](examples/pgorders/results/20261222-u03-3884-library/README.md)) | Draft: [node-postgres #3900](https://github.com/brianc/node-postgres/pull/3900) |
| [ioredis #1907](https://github.com/redis/ioredis/issues/1907): writes fail with READONLY for minutes during a managed Redis upgrade | In the application: on READONLY, ask the node for its primary and write there ([runs n10, n11](examples/rdfailover/results/20261221-n10-1907-memory/README.md)). Then in ioredis itself, opt-in: on reaching a replica, connect to the primary it reports ([runs u05, u06](examples/rdfailover/results/20261222-u05-1907-library/README.md), fixed 2 of 2) | Draft: [ioredis #2374](https://github.com/redis/ioredis/pull/2374) |
| [clickhouse-go #1464](https://github.com/ClickHouse/clickhouse-go/issues/1464): EOF and 10 s hangs while managed ClickHouse scales | In the application: replace the whole pool on a connection error and retry with a deadline ([run c01](examples/chscale/results/20261221-c01-1464-memory/README.md)) | Application code; a library change isn't drafted yet |
| [mysqljs #2556](https://github.com/mysqljs/mysql/issues/2556): read-only errors after a managed PostgreSQL or Aurora failover | Not fixed in the first 4 runs; after the harness changes, fixed 2 of 2 in the application: on a read-only error, find the writer the reader replicates from and write there until the endpoint follows ([p06, p07](examples/pgfailover/results/20261222-p06-aurora-memory/README.md)). Suits streaming replication, not Aurora's shared storage | Application code |

## What it works with

prodproxy runs the same loop (reproduce, diagnose, fix, prove) at three levels of evidence, and says which one each
result rests on:

| What your project has | Where the evidence comes from | How it's labelled |
|---|---|---|
| **Production observability**: Jaeger traces, logs (OpenSearch, OpenObserve, JSON log files), Prometheus metrics, a provider's incident log; staging databases and pipelines | Measured: traffic shape, payload sizes, per-dependency latency, log templates and recorded incidents, replayed against the replica | Production data, read-only, with personal values replaced |
| **Facts you know, nothing connected** | What you state in the answers file: rate, sizes, latency, symptoms, incidents | "Stated by the developer, not measured" |
| **Nothing at all** | Automatic, no questions: [otel-attach](https://github.com/ingaleniranjan365/otel-attach) works out how to run the service, OpenTelemetry is attached to a local run, and the agent writes a scenario from the issue (requests and/or the failing test) that runs before and after the fix | "Local evidence, not production data" |

Without production, prodproxy can reproduce and prove a fix on the conditions it's given, but it can't discover a
trigger nobody described ([why](docs/WITHOUT_PRODUCTION.md)).

| | Supported |
|---|---|
| **Tracing with no code changes** | Java and Kotlin (the OpenTelemetry Java agent, through otel-attach); Python and Node/TypeScript (auto-instrumentation installed in prodproxy's cache, never in your project or its dependencies) |
| **Tracing through your own SDK** | Go, .NET, Rust and others: prodproxy points the SDK at its trace store. Without an SDK these run untraced; requests and commands still run and are judged |
| **Services** | HTTP (built-in load generator); gRPC, queues and anything else through a load script; libraries, CLIs and compilers through commands, such as the failing test |
| **Where the replica runs** | Your machine: as a process, or in Docker or Podman when the service runs in containers |
| **Agents** | Claude Code (plugin), VS Code, JetBrains IDEs, Cursor, any MCP client |

## When to use it

prodproxy's loop takes longer and uses more tokens than a normal fix. So at the start of a task your agent asks
whether to go ahead with prodproxy or try a normal fix first, and the choice is yours. It pays off when the fix has to
hold under real traffic, restarts or outages. Why: [PLAIN_FIRST.md](docs/PLAIN_FIRST.md).

## Before a job runs on a rented machine: preflight

The same idea, a replica before the real thing, applied to a deployment. A training run on a GPU machine or a container
on Cloud Run usually fails first on its setup, and on the real machine only the first failure shows. `prodproxy
preflight` runs the job's setup on a cheap copy of its target: the same image, no GPU, a few cents. It keeps going
after each failure and checks compilers, CUDA's host compiler, the build's own downloads, binaries' flags and Python
imports, so one run lists every setup failure with the lines that explain it. It came from a GPU job whose build failed
on three setup problems, one per try, over most of a day ([the case](examples/gpujob/README.md)). On the
`target-preflight` branch. On real spot copies of that machine, one run of under two minutes showed all three on the
job before its fixes and none on the job after them ([how it works](docs/PREFLIGHT.md)).

## Other agents: VS Code, Cursor, any MCP client

Same prerequisites. prodproxy is on [PyPI](https://pypi.org/project/prodproxy/) and in the
[MCP Registry](https://registry.modelcontextprotocol.io/v0.1/servers?search=io.github.ingaleniranjan365/prodproxy) as
`io.github.ingaleniranjan365/prodproxy`; uv fetches it the first time:

```bash
# Any MCP client: the command is `uvx prodproxy mcp`
claude mcp add prodproxy -- uvx prodproxy mcp                                                   # Claude Code
code --add-mcp '{"name":"prodproxy","type":"stdio","command":"uvx","args":["prodproxy","mcp"]}'   # VS Code
```

VS Code: the [prodproxy extension on the VS Code Marketplace](https://marketplace.visualstudio.com/items?itemName=ingaleniranjan365.prodproxy) (search "prodproxy" in Extensions)
registers the server for every folder you open, with no setup, and adds *prodproxy: Set Up for Claude Code*. To add only the
server, in one click: [Install in VS Code](https://insiders.vscode.dev/redirect/mcp/install?name=prodproxy&config=%7B%22type%22%3A%22stdio%22%2C%22command%22%3A%22uvx%22%2C%22args%22%3A%5B%22prodproxy%22%2C%22mcp%22%5D%7D). The extension's source is in [`vscode/`](vscode/).

JetBrains AI Assistant: Settings > Tools > AI Assistant > Model Context Protocol > Add, then paste
`{"mcpServers": {"prodproxy": {"command": "uvx", "args": ["prodproxy", "mcp"]}}}`. GitHub Copilot in VS Code and
JetBrains can also install it from the MCP Registry. The [prodproxy plugin on the JetBrains Marketplace](https://plugins.jetbrains.com/plugin/37600-prodproxy)
(source in [`jetbrains/`](jetbrains/)) adds *Tools > Set Up prodproxy*, which writes the server into the project for
Claude Code and Junie and readies it for AI Assistant. Install it from Settings > Plugins > Marketplace, searching
for prodproxy.

Then give your agent the ticket, for example *"Checkout hangs after a payment outage. Use prodproxy to reproduce it,
fix it and prove the fix."* On a new project prodproxy reads the repository and drafts its own config, and the agent
asks you only what it couldn't find.

## Documentation

| | |
|---|---|
| **Understand it** | [Architecture](docs/ARCHITECTURE.md): five layers, from one picture down to the files · [Interactive map](https://ingaleniranjan365.github.io/prodproxy/map/) |
| **Use it** | [On your own project in VS Code](docs/VSCODE.md) · [MCP setup and tools](docs/MCP.md) · [Project memory](docs/KNOWLEDGE.md) · [Preflight a job on a copy of its target](docs/PREFLIGHT.md) · [Without production's observability](docs/WITHOUT_PRODUCTION.md) · [Security and privacy](docs/SECURITY.md) · [Reference](docs/REFERENCE.md): signals, answers files, replicas, CLI, tests |
| **Website** | [ingaleniranjan365.github.io/prodproxy](https://ingaleniranjan365.github.io/prodproxy/) ([source](site/README.md)) |
| **See the demo** | [The agent run on the Astronomy Shop](docs/OTEL_DEMO_CHECKOUT.md) · [Run the demo yourself](docs/DEMO.md) · [The planted bug](examples/otel-demo/bugs/README.md) |
| **Goal and cases** | [The goal and the checklist](docs/GOAL.md) · [Harness backlog](docs/HARNESS_BACKLOG.md) · [Cases and results](docs/EXPERIMENTS.md) · [How runs are done](docs/STUDY_PLAN.md) · [Which bugs prodproxy is for, and the plan](docs/WHERE_IT_FITS.md) · [The 100-case suite](docs/SUITE_PLAN.md): [status](suite/STATUS.md), [backlog](suite/BACKLOG.md), [tracker](suite/README.md) · [Plain first](docs/PLAIN_FIRST.md) · [LSM-DB competition](examples/lsmdb/README.md) · [Bugs from real outages](docs/OUTAGES.md) |
| **Read more** | [Bugs that only exist in production](https://niranjan-ingale.web.app/writing/production-bugs/): where they hide, and how to bring production to your laptop · [model-terrarium](https://github.com/ingaleniranjan365/model-terrarium): the same idea for what happens inside a language model |
| **History** | [Match me](docs/matchme/README.md), the first test bed, with its local and GKE stacks |

## Status

**Works today:** end to end with Claude Code on the Astronomy Shop (Go, gRPC, containers), LSM-DB (Java), and Node
and Go services against PostgreSQL, Redis and ClickHouse failures; from the CLI on a FastAPI + LLM service. Production's
personal values are replaced before the agent sees them, with an optional review step ([security](docs/SECURITY.md)). It installs straight from GitHub and drafts its own
config on a new project. A project with no observability at all works with no questions, from local evidence
(23 Dec 2026: tested end to end on a Python service, Node tracing checked on its own; being measured on the
SWE-rebench control).

**Next:** listing the Claude Code plugin in Anthropic's plugin directory; the autonomy gaps in the
[harness backlog](docs/HARNESS_BACKLOG.md); more open-source cases from the [backlog](suite/BACKLOG.md); a run in VS Code on an unrelated project; keep incidents in prodproxy's own store so short trace retention can't lose
them.

## License

[Apache 2.0](LICENSE): free to use, change and redistribute, commercially too, with an explicit patent grant.
Made by [Niranjan Ingale](https://niranjan-ingale.web.app/).
