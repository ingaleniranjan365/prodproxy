# prodproxy on the OpenTelemetry demo: checkout

![prodproxy on the Astronomy Shop](img/prodproxy-otel-demo.svg)

The OpenTelemetry demo (Astronomy Shop) plays production. prodproxy replicates its checkout service
(Go, gRPC, six downstream services) on the same laptop and replays production-shaped orders through it.

## Setup
- Demo cloned next to this repo (`../opentelemetry-demo`), running under Podman in its minimal mode:
  `compose.yaml` + `compose.observability.yaml` + `compose.extras.yaml`.
- Answers file: `examples/otel-demo/checkout.answers.yaml`.

```
uv run prodproxy run --answers examples/otel-demo/checkout.answers.yaml --out .prodproxy/checkout --duration 60
```

## What happens
1. Production shape from Jaeger (v3 API): rate, latency and per-dependency latency of `PlaceOrder`.
2. The replica is built from `src/checkout` in the demo repo, so a code change is what the replica runs.
3. It runs as a container on the demo's network, calling the live cart, catalog, currency, shipping, payment and email.
4. `examples/otel-demo/checkout_load.py` adds 1-3 products to a fresh cart, then places a real gRPC order.
5. The replica's traces go to prodproxy's own trace store; CONTEXT.md compares replica and production.

## Milestone 1 (2026-12-15): checkout replicated
- Production (Jaeger, last hour): 77 orders, p50 2972 ms, p95 13149 ms, error rate 0.013.
- Replica: built, healthy in about 1 s, orders placed with no errors, traces captured.
- Replica p50 199 ms, p95 7340 ms. The slow order spent 4.3 s in `ProductCatalogService/GetProduct`,
  a live shared dependency, not in checkout itself.

Fixes needed to get here, all in this repo: gRPC health checks, env-only tracing for services with their own SDK,
build and cleanup steps, Podman port placeholders, script-based load, and a Jaeger source that falls back to the v3 API.

## Next
Plant a bottleneck in checkout, let a coding agent find it from CONTEXT.md and the replica traces,
fix it, and replay the same load to prove the fix.
