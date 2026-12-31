# Reference

## What prodproxy reads, and how

| Signal | Programmatic | Manual |
|---|---|---|
| **Traces** | production traces from Jaeger (internal or v3 API): traffic shape and per-dependency incidents. It also detects existing tracing (code, `OTEL_*` env, OTLP/Jaeger ports) and recommends the cheapest way to get more | n/a |
| **Logs** | application logs from OpenSearch through a read-only, index-scoped login, proven read-only before every read; a service's stdout log file, with process restarts as incidents; request logs from a file (rate, paths, latency, statuses and payload sizes, read from a `bytes`-style field or `logs.size_field`) or the OpenObserve search API (token via env var name); a dependency's own event log from its provider (`dependency_events`: a managed database's or cache's failovers, endpoint changes and restarts) | share a few OpenObserve links: prodproxy learns the pattern and generates its own links for you to approve and open |
| **Metrics** | `/metrics` scrape, or Prometheus/Promxy PromQL | prodproxy lists the PromQL it needs; you approve, run and paste the results |
| **Database** | a non-production read-only login, **proven** read-only (a write must fail); profiles the data shape with stats only, never row values | n/a |

| **Staging** | a non-production database (Postgres or SQLite) or a data pipeline's tables, read on demand with `staging_data`: one SELECT, read-only, capped rows, allowed tables, through the privacy layer | n/a |

Every read goes through the approval gate and is recorded. Config holds environment variable names, never secrets.
Every finding passes through the privacy layer before it is kept: personal values become consistent synthetic
stand-ins, secrets are removed, and with `privacy.review: true` the developer approves each source first. Replays read
synthesized copies of production's files. `prodproxy secure` writes Claude Code settings that keep the agent away from
the raw files and credentials. See [Security and privacy](SECURITY.md).

## The answers file

prodproxy learns how to reach a service's signals, build its replica and load it from `.prodproxy/answers.yaml`. On
a new project it drafts this file itself from the repository (`discover_project`). Examples:

| File | Service |
|---|---|
| [`examples/otel-demo/checkout.answers.yaml`](../examples/otel-demo/checkout.answers.yaml) | gRPC service in containers, Jaeger traces, a replayed outage |
| [`examples/otel-demo/payment.answers.yaml`](../examples/otel-demo/payment.answers.yaml) | gRPC service, production-shaped card data |
| [`examples/lsmdb/lsmdb.answers.yaml`](../examples/lsmdb/lsmdb.answers.yaml) | Java process with a log file, restarts and a metrics scrape |
| [`examples/slm-lab.answers.yaml`](../examples/slm-lab.answers.yaml) | HTTP service: logs file, metrics scrape, SQLite shape |

With no production or staging signals, the answers file is `mode: local` and `start_task` writes it on its own; the
load is `.prodproxy/scenario.yaml` (requests and commands that reproduce the issue). Format and behaviour:
[WITHOUT_PRODUCTION.md](WITHOUT_PRODUCTION.md#local-evidence).

## Replicas, load and traces

- **Replicas:** a process or a container on the production stack's network. Health checks can be HTTP, TCP, gRPC or a
  command. prodproxy retries with fixes, and port placeholders survive container restarts.
- **Load:** production-shaped traffic from a corpus, or a script for any protocol, such as the gRPC order generator in
  the demo. Steady, ramp or spike profiles come from `prodproxy load`.
- **Faults** (`replica.faults`): a TCP proxy in front of a dependency. It replays an outage recorded in production
  (`schedule: from_production`) or an explicit one (`[{at_s, for_s, mode: down|slow}]`), on the load's clock. With
  `idle_timeout_s` it also stands in for the network: a connection that carried nothing for that long gets a reset on
  its next packet, as with a cloud load balancer or NAT gateway ([example](../examples/pgidle/README.md)).
- **Sidecars** (`replica.sidecars`): what production puts between the service and a dependency, such as PgBouncer in
  transaction pooling mode, started with production's settings before the replica and stopped with it. Each is
  `{name, start, port}` ([example](../examples/pgpooler/README.md)). A sidecar can also stand in for a managed
  service, such as a Redis replication group behind a primary endpoint, whose maintenance the load script replays
  ([example](../examples/rdfailover/README.md)).
- **Tracing with no code changes:** for Python and the JVM, the replica runs under the OpenTelemetry agent. Services
  that already use an OpenTelemetry SDK (Go, .NET, Rust) are pointed at prodproxy's store.
- **Trace store and UI** (`prodproxy traces`, then http://127.0.0.1:4318): OTLP/HTTP into SQLite; search by service,
  operation, duration, attribute or errors; p50/p95 with a histogram; per-trace waterfalls.

## Without an agent

The same loop runs from the command line and writes CONTEXT.md:

```bash
uv run prodproxy run --answers examples/otel-demo/checkout.answers.yaml --out .prodproxy/checkout
```

## Preflight

A job's setup on a copy of its target before the real run ([PREFLIGHT.md](PREFLIGHT.md)):

```bash
uv run prodproxy preflight init job.sh --scan small.sh --image-family F --image-project P   # drafts job.preflight.yaml
uv run prodproxy preflight run job.preflight.yaml --bucket B        # worst case first, then the report (gce)
uv run prodproxy preflight run job.preflight.yaml --dry-run --bucket B                      # what would start
uv run prodproxy preflight report RUN_ID
```

## Project memory

```bash
uv run prodproxy knowledge index                     # what prodproxy knows about this project
uv run prodproxy knowledge recall "stale reads"      # search past fixes
uv run prodproxy knowledge export ~/backups/         # back it up (it lives in ~/.prodproxy/knowledge, not in the repo)
uv run prodproxy knowledge import backup.tar.gz      # restore or merge one
```

`PRODPROXY_KNOWLEDGE=off` turns it off; `PRODPROXY_KNOWLEDGE_DIR` moves it. Details: [KNOWLEDGE.md](KNOWLEDGE.md).

## Tests

```bash
for t in tests/test_*.py; do uv run python "$t"; done    # each prints ALL OK
```
