# prodproxy

**Give your coding agent a copy of production to break, fix and prove against.**

"It works on my machine" happens because your machine isn't production. prodproxy reads your production signals
(read-only, with your approval), builds a laptop-sized replica of the service, replays production-shaped load and
recorded incidents against it, and hands the evidence to your coding agent over MCP. The agent reproduces the bug,
fixes the code, and replays the same incident to prove the fix.

![prodproxy and a coding agent](docs/img/agent-loop.svg)

## It works: a coding agent fixed a production bug it had never seen

Production is the [OpenTelemetry demo](https://github.com/open-telemetry/opentelemetry-demo) (Astronomy Shop) with a
planted bug. After a short payment-gateway outage, checkout hangs for 8 seconds and orders go "payment pending",
even after the gateway is back.

Claude Code got only that ticket and prodproxy's MCP tools. On its own, in 19 minutes, it:
1. read production's traces and found the recorded payment outage;
2. started a replica of checkout and replayed the outage with production-shaped orders: **8 s stalls reproduced**;
3. traced the stalls to a retry job that held every payment-gateway slot for a whole batch (up to 18.7 s);
4. fixed checkout's code, rebuilt the replica and replayed the same outage:

![before and after](docs/img/before-after.svg)

Full run, numbers and what the agent flagged but didn't change: [docs/OTEL_DEMO_CHECKOUT.md](docs/OTEL_DEMO_CHECKOUT.md).

**Run it yourself:** [docs/DEMO.md](docs/DEMO.md) is the whole recipe, from cloning the shop to the agent's proven fix. A person can follow it, or hand it to a coding agent.

## Quick start

```bash
git clone https://github.com/ingaleniranjan365/prodproxy && cd prodproxy && uv sync
```

**Claude Code**

```bash
claude mcp add prodproxy -- uv --directory "$PWD" run prodproxy-mcp
```

**VS Code** (`.vscode/mcp.json`)

```json
{ "servers": { "prodproxy": { "type": "stdio", "command": "uv", "args": ["--directory", "/path/to/prodproxy", "run", "prodproxy-mcp"] } } }
```

Then give your agent the ticket: *"Checkout hangs after a payment outage. Use prodproxy to reproduce it, find the root
cause, fix it and replay to prove the fix."* Tools and setup for each IDE: [docs/MCP.md](docs/MCP.md).

Without an agent, the same loop runs from the CLI:

```bash
uv run prodproxy run --answers examples/otel-demo/checkout.answers.yaml --out .prodproxy/checkout
```

It writes `.prodproxy/checkout/CONTEXT.md`: production's shape, the incidents it found, where the replica's time goes,
and replica against production.

## Explore the code

**[Open the interactive map →](https://ingaleniranjan365.github.io/prodproxy/map/#architecture)** Every file is a card. Switch between **Files** (how the repository is organised) and **Architecture** (how the running system fits together): the same cards move into place, so you can see which code makes up which part. Tap a card to read what it is for, or play a flow to watch a bug fix travel through the system step by step.

[![prodproxy architecture map: the same file cards grouped into Front door, Questions and consent, Production readers, Memory and report, Replica, Traffic and outages and Replica traces, with arrows for what flows between them](docs/img/architecture-map.png)](https://ingaleniranjan365.github.io/prodproxy/map/#architecture)

## How it works

![prodproxy on the Astronomy Shop](docs/img/prodproxy-otel-demo.svg)

| Step | What prodproxy does |
|---|---|
| **Read** | Production traces, metrics, logs and a read-only database, each read approved and logged. Secrets never stored. |
| **Replicate** | Builds the service from source and runs it next to its real (non-prod) dependencies, as a process or a container, HTTP or gRPC. |
| **Recreate the incident** | Finds dependency incidents in production traces (say, payment down for 66 s) and replays them through a fault proxy in front of the replica, on the load's clock. An outage from last week reproduces now. |
| **Replay load** | Production-shaped traffic: same rate, same request shapes, from a corpus or a script for any protocol. |
| **Measure** | The replica's traces go to prodproxy's own trace store and UI; `CONTEXT.md` compares replica and production, before and after. |

## The signals

| Signal | Programmatic | Manual |
|---|---|---|
| **Logs** (most important) | log file, or the OpenObserve search API (token via env var name) | Share a few OpenObserve links. prodproxy learns the pattern (org, stream, how the query and time window are encoded) and generates its own links for you to approve and open |
| **Metrics** | `/metrics` scrape, or Prometheus/Promxy PromQL | prodproxy lists the PromQL it needs; you approve, run and paste the results |
| **DB** | non-prod read-only login: **proven** read-only (a write must fail) before use; profiles the data shape with stats only, never row values | n/a |
| **Traces** | detects existing tracing (code, `OTEL_*` env, OTLP/Jaeger ports) and recommends the cheapest way to get more; reads production traces from Jaeger (internal or v3 API) | n/a |

Every read goes through the approval gate and is recorded. Secrets are never stored; config only holds env var names.

## Traces and load

- **Agent, no code changes:** when the answers file asks for tracing, prodproxy runs the replica under the OpenTelemetry agent: `opentelemetry-instrument` for Python, `-javaagent` for JVM services. Services that already have an OpenTelemetry SDK (Go, .NET, Rust) are only pointed at prodproxy's trace store.
- **Containers and gRPC:** replicas can be built and run as containers on the production stack's network, with gRPC or command health checks and script-based load for any protocol.
- **Its own trace store:** spans arrive over OTLP/HTTP at `/v1/traces` and are kept in SQLite.
- **Trace UI** (`prodproxy traces`, then http://127.0.0.1:4318):
  - search by service, operation, minimum duration, attribute text, or errors only
  - p50/p95 and a latency histogram
  - per-trace waterfalls with span attributes
  - deep links (`#trace=<id>`)
- **Load generator:** steady, ramp, spike, or production-shaped load, from the CLI (`prodproxy load --profile spike --rps 0.3`) or the UI panel.

First traced run against a FastAPI + LLM service: the model's `verdict` span is ~96% of a 2.3 s request, `retrieve` 84 ms, reading the job description 9 ms. Under a 5× spike, p50 went from 2.2 s to 3.7 s as requests queued behind the CPU-bound model.

## Status

Works end to end with Claude Code on the OpenTelemetry demo's checkout (Go, gRPC, containers), and with the CLI on a
FastAPI + LLM service.

Next:
- VS Code and IntelliJ agents, and a second, unrelated repository
- keep incidents found in production traces in prodproxy's own store, so short trace retention can't lose them
- discovery first: draft the answers file from the repo and the observability endpoints, and interview only for the gaps
- recording real traffic for replay, alongside the production-shaped traffic it generates now
