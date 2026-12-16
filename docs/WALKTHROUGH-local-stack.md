# Walkthrough: the local system with observability (step 1 checkpoint)

Run it yourself, top to bottom. Nothing here touches GCP unless you do step 6.

## 1. Start everything (~1 minute)
```bash
~/portfolio/prodproxy/stack/stack.sh up        # Postgres, Kafka, Jaeger, OTel Collector, Prometheus, Grafana, laptop guard
~/portfolio/prodproxy/stack/apps.sh up         # SLM stub, slm-lab API (Python), explain-worker (Python), match-gateway (Java + agent), website
~/portfolio/prodproxy/stack/stack.sh status    # each part's memory; total ~1.7 GB with the apps
```
First time on a new machine: `~/portfolio/prodproxy/stack/fetch.sh` downloads the pinned, checksummed binaries into `~/obs-stack`.

## 2. Use it like a visitor
Open http://127.0.0.1:8087/#match, paste a job description, press match. The website is a local copy with Match me pointed
at the Java gateway; the public site is untouched and its Match me stays off.

## 3. Put gentle load on it
```bash
cd ~/portfolio/prodproxy && uv run prodproxy load --target http://127.0.0.1:8085 --path /match --field jd \
  --corpus ~/portfolio/slm-lab/data/jds/jds.jsonl --corpus-field text --replay \
  --guard ~/obs-stack/run/guard.json --rps 0.4 --concurrency 3 --duration 900
```
Replays the 108 real JDs, at most 3 in flight. If the laptop's CPU goes over 70% or free memory under 1.5 GB, the load
pauses by itself (the guard), and resumes when it's calm.

## 4. Look at it
| What | Where |
|---|---|
| Requests end to end, with exemplars | http://127.0.0.1:3000/d/matchme-overview |
| Java gateway: HikariCP pool, JVM, HTTP | http://127.0.0.1:3000/d/matchme-gateway-jvm |
| Laptop and stack: is it safe to push more? | http://127.0.0.1:3000/d/matchme-laptop |
| Traces | http://127.0.0.1:16686 (Jaeger) |
| Raw metrics | http://127.0.0.1:9090 (Prometheus) |

On a latency panel, the dots are single requests (exemplars). Hover one, then "Open trace in Jaeger": the waterfall shows the
whole match in one trace: Java gateway → Postgres → Python → SLM → Kafka → Python worker → SLM → Kafka → Java → Postgres.
In Jaeger, "Trace Timeline" switches to "Trace Graph" for the call graph.

Things worth noticing already:
- The slowest matches spend most of their time **waiting in Kafka**: one explain-worker, so explanations queue.
- `POST /match` (the website call) **polls Postgres every 400 ms** while it waits: ~300 SELECTs a minute at this tiny load.
- The agent created spans for `MatchStore.*` methods with **no code change** (`otel.instrumentation.methods.include`).

## 5. Where the knobs are
- Java agent: `~/portfolio/slm-lab/gateway/otel-agent.properties` (every setting commented: sampling, batching, exemplars, custom spans).
- Python services: the `OTEL_*` env vars in `~/portfolio/prodproxy/stack/apps.sh` (`otel_py`).
- Collector: `~/portfolio/prodproxy/stack/config/otelcol.yaml`: span metrics + exemplars; tail sampling (keep errors, >3 s, 10% of the
  rest) is written but off, with the trade-off explained at the top.
- Gateway behaviour for experiments: env vars in `application.yml` (`POOL_SIZE`, `HTTP_THREADS`, `SITE_WAIT_MS`, …).

## 6. Use the real model instead of the stub (GCP, time-boxed)
```bash
cd ~/portfolio/slm-lab
PROJECT=<your-project> ./train/session.sh start 60            # you grant the window; GCP deletes the VM at its end
./serve/gcp_serve.sh up                                   # spot L4, ~5 min until the model is loaded
~/portfolio/prodproxy/stack/apps.sh down slm                        # stop the local stub
./serve/gcp_serve.sh tunnel                               # keep open: laptop 127.0.0.1:8095 -> VM (IAP, no public port)
```
Nothing else changes: the stack already talks to 127.0.0.1:8095. `./serve/gcp_serve.sh down` or `session.sh stop` ends it early.

## 7. Stop everything
```bash
~/portfolio/prodproxy/stack/apps.sh down && ~/portfolio/prodproxy/stack/stack.sh down
```
Data stays in `~/obs-stack/data` (Prometheus 2 days, Kafka 24 h, Postgres until you delete it). Jaeger is in memory.

## Checkpoint
When you've run 1-4 and it makes sense, say OK. Then: prodproxy as a product, its own website and demo, and the move to GCP.
