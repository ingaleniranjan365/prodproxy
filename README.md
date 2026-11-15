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

## The signals

| Signal | Programmatic | Manual |
|---|---|---|
| **Logs** (most important) | log file, or the OpenObserve search API (token via env var name) | Share a few OpenObserve links. prodproxy learns the pattern (org, stream, how the query and time window are encoded) and generates its own links for you to approve and open |
| **Metrics** | `/metrics` scrape, or Prometheus/Promxy PromQL | prodproxy lists the PromQL it needs; you approve, run and paste the results |
| **DB** | non-prod read-only login: **proven** read-only (a write must fail) before use; profiles the data shape with stats only, never row values | n/a |
| **Traces** | detects existing tracing (code, `OTEL_*` env, OTLP/Jaeger ports) and recommends the cheapest way to get more | n/a |

Every read goes through the approval gate and is recorded. Secrets are never stored; config only holds env var names.

## Traces and load

- **Agent, no code changes:** when the answers file asks for tracing, prodproxy runs the replica under the OpenTelemetry agent: `opentelemetry-instrument` for Python, `-javaagent` for JVM services.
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
uv run prodproxy run                                          # interactive interview + approvals
```

Output goes to `.prodproxy/`: `context.db` (SQLite), `traces.db`, `CONTEXT.md`, and `replica.log`.

## Status

The first version runs end to end against [slm-lab](https://github.com/ingaleniranjan365/slm-lab).

Next:
- containers (podman/docker) for dependencies
- OpenObserve as an optional trace and log backend
- an LLM step in the harness loop to diagnose failed starts
- recording real traffic for replay, alongside the synthetic traffic it generates now
