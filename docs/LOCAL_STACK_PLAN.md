# Step 1: a local system with real observability (prodproxy's test bed)

Goal: a running system with enough moving parts to produce real telemetry, under gentle load, without the laptop running
any model. Checkpoint at the end; only then move on to prodproxy as a product, its own website, and the move to GCP.

```
 browser / load simulator
   │ POST /api/match {jd}                     GET /api/match/{id} (poll until explained)
   ▼
 match-gateway (Java 21, Spring Boot, OTel Java agent)
   ├─ rate limit, validate, INSERT match row (Postgres via HikariCP)
   ├─ sync: POST /score ──► slm-lab API (Python, FastAPI, OTel zero-code) ──► SLM server on GCP /score   (~1 s)
   ├─ returns {id, score, band, layers} right away
   └─ produce match.requested ──► Kafka ──► explain-worker (Python, OTel)
                                               ├─ SLM server on GCP /generate (several seconds)
                                               ├─ postprocess.py → the card
                                               └─ produce match.explained ──► Kafka ──► match-gateway consumer → UPDATE row
 ───────────────────────────────────────────────────────────────────────────────────────────────────────────
 telemetry:  Java agent + Python SDK ──OTLP──► OTel Collector ──► Jaeger (traces; one trace spans HTTP, JDBC and both Kafka hops)
                                                   └─ spanmetrics (RED + exemplars) ──► Prometheus (exemplar storage) ──► Grafana
```

Why Kafka here: matching has a fast part (the score) and a slow part (the written explanation), the same shape as an API
that records a request and lets background jobs do the heavy work. The trace context rides in Kafka headers, so one trace
follows a match through both services and both topics: the hardest kind of trace for prodproxy to reason about, on purpose.

## Why a Java gateway
The Match me backend is Python, and the OTel **Java** agent only instruments JVM services. A thin Spring Boot gateway in
front (rate limits, a request record in Postgres through HikariCP, a call to the Python service) gives:
- the real Java agent, with its knobs, as asked;
- traces that cross services (Java → Python → GCP), which is what prodproxy has to reason about;
- the failure modes from my own career (connection pools, thread pools, timeouts) available to reproduce on purpose later.

The Python service uses OpenTelemetry's zero-code instrumentation (the Python equivalent of the Java agent).

## Phases (each ends with something I can see)

| # | Phase | Done when |
|---|---|---|
| 0 | Native binaries in `~/obs-stack/bin` (otelcol-contrib, Prometheus, Jaeger, Grafana, Postgres, Kafka): pinned versions, checksums, memory caps | `obs-stack status` shows all up; total RSS < 1.5 GB |
| 1a | Stub SLM server on the laptop (canned answers, no model) so phases 2-5 can be built without any GPU time | the stack runs end to end on stubs |
| 1b | SLM server on GCP: spot L4 serving the score head + the generative LoRA; bearer token; firewall to my IP only; runs only inside a `session.sh` time box | `curl` from the laptop returns a score and text |
| 2 | slm-lab `/match` v2: score head decides the numbers, generator writes the words, `postprocess.py` builds the card; the keyword judge removed | the pipeline page's card comes from a live call |
| 3 | match-gateway (Java 21, Spring Boot): `/api/match` (score sync via Python, explanation async via Kafka), Hikari + Postgres, per-IP limits, started with the OTel Java agent; Kafka (KRaft, no ZooKeeper, 256 MB heap); explain-worker (Python) | one trace shows Java → Python → GCP, then Kafka → Python worker → GCP → Kafka → Java |
| 4 | Website locally, Match me pointed at the gateway (local-only config; the public site stays off) | a match in the browser, end to end |
| 5 | Telemetry: Collector → Jaeger + spanmetrics → Prometheus (exemplars) → Grafana dashboards, provisioned as code | the latency panel shows exemplar dots; clicking one opens the waterfall in Jaeger |
| 6 | Load: prodproxy's load generator replays the 108 real JDs at 1-3 concurrent users, with a laptop guard that pauses it if CPU > 70% or free memory < 1.5 GB | a 20-minute run with dashboards populated and the laptop responsive |
| 7 | Checkpoint: `WALKTHROUGH.md`, I run it myself end to end | my OK; then decide: prodproxy product + its website, and the GCP move |

## Keeping the laptop safe
- No model on the laptop: all SLM inference is on GCP, inside a time box (`train/session.sh`), with the VM deleted at the end.
- Memory caps: gateway JVM `-Xmx384m`; Kafka `-Xmx256m`; Prometheus 2-day retention, 15 s scrape; Jaeger in-memory with a trace cap; Grafana defaults; Postgres `shared_buffers=64MB`.
- Load is deliberately small: each match takes seconds (generation on the GPU), so 1-3 concurrent users is ~0.3-1 request/s.
- One `obs-stack down` stops everything local.

## OTel Java agent: knobs to study and set (phase 3, verified against the current docs)
- Sampling: `otel.traces.sampler` (parentbased_always_on / parentbased_traceidratio + `otel.traces.sampler.arg`).
- Export batching: `otel.bsp.schedule.delay`, `otel.bsp.max.queue.size`, `otel.bsp.max.export.batch.size`, `otel.metric.export.interval`.
- Exemplars: `otel.metrics.exemplar.filter` (trace_based / always_on / always_off).
- What gets instrumented: `otel.instrumentation.common.default-enabled`, per-library `otel.instrumentation.<name>.enabled`, `otel.instrumentation.methods.include` for custom spans without code.
- Noise and payload: captured HTTP headers, JDBC statement sanitisation, runtime (JVM) metrics.
- "Only above a threshold": the agent samples at the start of a trace; it can't know a request will be slow. Keeping only slow
  or failed traces is **tail sampling** in the Collector (`tail_sampling` processor: latency threshold, error status,
  plus a small probabilistic baseline). Trade-off: an exemplar can point to a trace that tail sampling dropped. At this load,
  start by keeping every trace (it's tiny), with the tail-sampling policy written and switchable.

## Decisions (made 2026-11-21)
1. Java first (gateway with the OTel Java agent), plus Python (slm-lab API, explain-worker) and Kafka for the async step.
2. SLM server on a spot L4 GPU, only inside a time box I grant.
3. Postgres for the gateway's request log.
