# prodproxy

### Your coding agent has never seen production. prodproxy shows it.

A ticket said *"checkout hangs after a payment outage."* Claude Code, given only that ticket and prodproxy, replayed
the recorded outage against a copy of checkout, reproduced the bug, found the root cause, fixed it, and proved the fix
by replaying the same outage again:

![Checkout p95 latency in the replica, same replayed outage and load: 8,034 ms before the fix, 478 ms after](docs/img/before-after.svg)

**19 minutes, no human in the loop after the ticket, and the fix was proven rather than claimed.**

---

## Why agents need this

Coding agents check their work against unit tests and mocks. Production bugs don't live there. They live in
production's traffic, its data shapes, and the outage that happened last Tuesday. So the agent guesses, and you find
out in production whether it guessed right.

prodproxy closes that gap. It is **not another agent**. It's a **harness** around the agent you already use:
1. It reads your production observability, read-only and with your approval.
2. It builds a small **production twin** of the service on your laptop.
3. It replays production-shaped traffic and **recorded incidents** against the twin.
4. It hands the evidence to the agent over **MCP**.

The agent gets a loop it can't get anywhere else:

> **Reproduce → Diagnose → Fix → Prove**, against production's own conditions, as many times as it needs.

![The agent loop: the coding agent reads evidence and fixes code; prodproxy reads production, starts a replica, replays the incident and measures](docs/img/agent-loop.svg)

## What's inside

These are the ideas prodproxy is built on, and where each one lives in the code.

| Idea | What it means here | Where |
|---|---|---|
| **Agent harness over MCP** | Works with Claude Code, VS Code, Cursor or any MCP client. It provides 11 tools plus a playbook prompt for the loop, starting with reading a new project and drafting its own config. The agent decides what to call next. | [`mcp_server.py`](prodproxy/mcp_server.py) |
| **Closed-loop verification** | "Fixed" means the same incident, replayed under the same load, now measures healthy. The agent compares before and after numbers; it doesn't just say it's done. | `compare_with_production` |
| **Time-shifted incident replay** | An outage found in production traces is replayed through a fault proxy in front of the replica, on the load's clock. It doesn't matter if the outage was last week; prodproxy is not an on-call bot. | [`faultproxy.py`](prodproxy/faultproxy.py), [`jaeger.py`](prodproxy/sources/jaeger.py) |
| **Production twin** | The service is built from the code being changed and runs next to its real (non-prod) neighbours. It gets production-shaped traffic over HTTP or gRPC. | [`replica.py`](prodproxy/replica.py) |
| **Context engineering** | The agent gets one compact `CONTEXT.md`, not raw telemetry. It holds the traffic shape, incidents, where time goes, and replica against production. | [`context.py`](prodproxy/context.py) |
| **Telemetry as the agent's senses** | The replica's OpenTelemetry spans and log lines land in prodproxy's own store, linked by trace, so the agent can ask for the slowest traces and read what each one logged. | [`tracestore.py`](prodproxy/tracestore.py) |
| **Logs as evidence, not dumps** | Production logs come back as templates with counts: ids and numbers masked, errors first, and the lines that spiked during an incident or stayed high after it. The agent can ask follow-up questions without seeing raw production data. | [`opensearch.py`](prodproxy/sources/opensearch.py), [`logtemplates.py`](prodproxy/logtemplates.py) |
| **Guardrails and consent** | Every production read goes through an approval gate and is logged. Database and log logins are proven read-only before use (a write must be refused). Secrets are never stored. The agent gets a tool allowlist. | [`approve.py`](prodproxy/approve.py), [`db.py`](prodproxy/sources/db.py) |
| **Stateful tools** | One replica stays alive across tool calls, so the agent can edit, rebuild and replay without starting over. | [`mcp_server.py`](prodproxy/mcp_server.py) |

## Try without it first

prodproxy is for the bugs your agent can't fix by reading the code. Its loop (production signals, a replica, replays)
takes longer and uses more tokens than a normal fix, so at the start of a task your agent asks whether to go ahead
with prodproxy or try a normal fix first. The choice is yours. See [docs/PLAIN_FIRST.md](docs/PLAIN_FIRST.md).

## Go as deep as you like

| You have | Do this |
|---|---|
| **2 minutes** | **[Open the interactive map →](https://ingaleniranjan365.github.io/prodproxy/map/#architecture)** Every file is a card. Switch between **Files** and **Architecture**, and watch the same cards regroup. Or play *"an agent fixes a bug"* step by step. |
| **10 minutes** | Read the full agent run: what Claude Code did, the numbers, and what it flagged but left alone. See [docs/OTEL_DEMO_CHECKOUT.md](docs/OTEL_DEMO_CHECKOUT.md). |
| **An hour** | Run the whole demo on your laptop: the shop, the outage, the agent, the proven fix. [docs/DEMO.md](docs/DEMO.md) is written so a person can follow it, or hand it to a coding agent. |
| **Your own service** | Use the quick start below. |

[![prodproxy architecture map: the same file cards grouped into Front door, Questions and consent, Production readers, Memory and report, Replica, Traffic and outages and Replica traces, with arrows for what flows between them](docs/img/architecture-map.png)](https://ingaleniranjan365.github.io/prodproxy/map/#architecture)

## The demo, in short

"Production" is the [OpenTelemetry demo](https://github.com/open-telemetry/opentelemetry-demo) (Astronomy Shop) with
Amazon-style "payment pending" orders added to checkout, carrying a planted bug. After a one-minute payment outage,
checkouts stall for 8 seconds and orders go pending even after the gateway is back.

Claude Code, with only the ticket and prodproxy:
1. found the recorded payment outage in production's traces;
2. replayed it in front of a checkout replica, with production-shaped gRPC orders: **8 s stalls reproduced**;
3. traced the stalls to a retry job holding every payment-gateway slot for a whole batch, up to 18.7 s;
4. fixed checkout's code, rebuilt, replayed the same outage: **p95 8,034 → 478 ms; 7 orders stranded before, 0 after**.

## Quick start

No clone needed; [uv](https://docs.astral.sh/uv/) fetches prodproxy from GitHub:

```bash
code --add-mcp '{"name":"prodproxy","type":"stdio","command":"uvx","args":["--from","git+https://github.com/ingaleniranjan365/prodproxy","prodproxy-mcp"]}'   # VS Code
claude mcp add prodproxy -- uvx --from git+https://github.com/ingaleniranjan365/prodproxy prodproxy-mcp                                                   # Claude Code
```

Open your project, and give your agent the ticket, for example: *"Checkout hangs after a payment outage. Use prodproxy
to reproduce it, find the root cause, fix it and replay to prove the fix."* On a new project, prodproxy first reads the
repository and drafts its own config (`.prodproxy/answers.yaml`), and your agent asks you only what it couldn't find.
Step by step: [docs/VSCODE.md](docs/VSCODE.md). Other clients: [docs/MCP.md](docs/MCP.md).

prodproxy learns how to reach your signals from an answers file. See
[`examples/otel-demo/checkout.answers.yaml`](examples/otel-demo/checkout.answers.yaml) for a gRPC service in
containers, or [`examples/slm-lab.answers.yaml`](examples/slm-lab.answers.yaml) for an HTTP service. The same loop
also runs without an agent:

```bash
uv run prodproxy run --answers examples/otel-demo/checkout.answers.yaml --out .prodproxy/checkout   # writes CONTEXT.md
```

## Reference

<details><summary><b>What prodproxy reads, and how</b></summary>

| Signal | Programmatic | Manual |
|---|---|---|
| **Traces** | production traces from Jaeger (internal or v3 API): traffic shape and per-dependency incidents. It also detects existing tracing (code, `OTEL_*` env, OTLP/Jaeger ports) and recommends the cheapest way to get more | n/a |
| **Logs** | application logs from OpenSearch through a read-only, index-scoped login, proven read-only before every read; request logs from a file or the OpenObserve search API (token via env var name) | share a few OpenObserve links. prodproxy learns the pattern and generates its own links for you to approve and open |
| **Metrics** | `/metrics` scrape, or Prometheus/Promxy PromQL | prodproxy lists the PromQL it needs; you approve, run and paste the results |
| **Database** | non-prod read-only login, **proven** read-only (a write must fail); profiles the data shape with stats only, never row values | n/a |

Every read goes through the approval gate and is recorded. Config holds env var names, never secrets.
</details>

<details><summary><b>Replicas, load and traces</b></summary>

- **Replicas:** a process or a container on the production stack's network. Health checks can be HTTP, TCP, gRPC or a
  command. prodproxy retries with fixes, and port placeholders survive container restarts.
- **Load:** production-shaped traffic from a corpus, or a script for any protocol, such as the gRPC order generator in
  the demo. Steady, ramp or spike profiles come from `prodproxy load`.
- **Tracing with no code changes:** for Python and the JVM, the replica runs under the OpenTelemetry agent. Services
  that already use an OpenTelemetry SDK (Go, .NET, Rust) are pointed at prodproxy's store.
- **Trace store and UI** (`prodproxy traces`, then http://127.0.0.1:4318):
  - OTLP/HTTP into SQLite;
  - search by service, operation, duration, attribute or errors;
  - p50/p95 with a histogram;
  - per-trace waterfalls and deep links.
- **First traced run** was against a FastAPI + LLM service. The model's `verdict` span was about 96% of a 2.3 s
  request. Under a 5× spike, p50 went from 2.2 s to 3.7 s as requests queued behind the CPU-bound model.
</details>

## Status and roadmap

**Works today:** end to end with Claude Code on the OpenTelemetry demo's checkout (Go, gRPC, containers), and with the CLI on a
FastAPI + LLM service. Application logs work on the real shop: prodproxy reads them through a read-only OpenSearch
login it proves can't write, and around a real payment outage it picks out checkout's "payment pending" line (0% of
lines before, a third during, still there after payment recovered). Next up: a full agent run with logs. It installs straight from GitHub
(`uvx`, no clone), and on a new project it drafts its own config from the repository: on the Astronomy Shop the draft for
checkout matched the hand-written one, apart from what only a person knows.

**Next:**
- a run in VS Code on a second, unrelated project, then IntelliJ
- discovery from the observability endpoints too, not only the repository
- keep incidents in prodproxy's own store, so short trace retention can't lose them
- record real traffic for replay, alongside the production-shaped traffic it generates now
