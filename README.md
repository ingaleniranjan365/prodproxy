# prodproxy

"It works on my machine" happens because your machine isn't production. prodproxy closes that gap:
- It **interviews you** about your production signals.
- It **reads them only with your approval**.
- It **builds a laptop-sized replica** of production and hits it with production-shaped load.
- It writes a **`CONTEXT.md`** that you, or your coding agent, can use to build features, optimise, or reproduce and fix bugs.

```
interview ─▶ approval gate ─▶ logs · metrics · DB · traces ─▶ SQLite context store
                                                                   │
                         CONTEXT.md ◀─ harness loop: run locally, retry until healthy, replay prod-shaped load
```

## Use it from your coding agent (MCP)

prodproxy runs as an MCP server, so VS Code, Claude Code or Cursor can drive it from a task you type:
"checkout is slow after a payment outage: reproduce it with prodproxy, fix it, replay to prove the fix".

```json
{ "servers": { "prodproxy": { "type": "stdio", "command": "uv", "args": ["--directory", "/path/to/prodproxy", "run", "prodproxy-mcp"] } } }
```

Tools, setup for each IDE and an example task: [docs/MCP.md](docs/MCP.md).

## Demo: the OpenTelemetry Astronomy Shop

![prodproxy on the Astronomy Shop](docs/img/prodproxy-otel-demo.svg)

The [OpenTelemetry demo](https://github.com/open-telemetry/opentelemetry-demo) plays production: 15+ microservices with a load generator acting as shoppers.
prodproxy replicates its checkout service (Go, gRPC, six downstream services) on a laptop:
- reads production's traffic shape from Jaeger, read-only;
- builds checkout from source and runs it next to the live services;
- replays production-shaped gRPC orders through it and captures its traces;
- writes `CONTEXT.md` comparing replica and production.

Planted bug for the agent to find (`examples/otel-demo/bugs/`): Amazon-style "payment pending" orders, with a retry job that reserves
every payment-gateway slot for its whole batch. A payment outage makes it hold the slots for up to 28 s, blocking live checkouts.

Incidents reproduce from recorded signals: prodproxy finds dependency incidents in production traces (for example a
5-minute payment outage) and replays them through a fault proxy in front of the replica during the load, so an outage
from last week reproduces now, without anything happening live.

Walkthrough, commands and results: [docs/OTEL_DEMO_CHECKOUT.md](docs/OTEL_DEMO_CHECKOUT.md).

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

First traced run against slm-lab: the model's `verdict` span is ~96% of a 2.3 s request, `retrieve` 84 ms, reading the job description 9 ms. Under a 5× spike, p50 went from 2.2 s to 3.7 s as requests queued behind the CPU-bound model.

## Run

```bash
uv sync
uv run prodproxy run --answers examples/slm-lab.answers.yaml   # repeatable run against slm-lab
uv run prodproxy run --answers examples/otel-demo/checkout.answers.yaml --out .prodproxy/checkout   # OpenTelemetry demo checkout
uv run prodproxy run                                          # interactive interview + approvals
```

Output goes to `.prodproxy/`: `context.db` (SQLite), `traces.db`, `CONTEXT.md`, and `replica.log`.

## Status

Runs end to end against slm-lab (a FastAPI + LLM service) and the OpenTelemetry demo's checkout (Go, gRPC, containers).

Next:
- discovery first: draft the answers file from the repo and the observability endpoints, and interview only for the gaps
- OpenObserve as an optional trace and log backend
- an LLM step in the harness loop to diagnose failed starts
- recording real traffic for replay, alongside the synthetic traffic it generates now
