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

## Run

```bash
uv sync
uv run prodproxy run --answers examples/slm-lab.answers.yaml   # repeatable run against slm-lab
uv run prodproxy run                                          # interactive interview + approvals
```

Output goes to `.prodproxy/`: `context.db` (SQLite), `CONTEXT.md`, and `replica.log`.

## Status

The first version runs end to end against [slm-lab](https://github.com/ingaleniranjan365/slm-lab).

Next:
- containers (podman/docker) for dependencies
- an LLM step in the harness loop to diagnose failed starts
- recording real traffic for replay, alongside the synthetic traffic it generates now
