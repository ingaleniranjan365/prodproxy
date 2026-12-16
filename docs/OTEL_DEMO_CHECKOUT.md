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

## Milestone 2 in progress (2026-12-15): the planted bug in production

Bug: `examples/otel-demo/bugs/payment-pending.patch` (see `examples/otel-demo/bugs/README.md`).
Applied to the demo, checkout and frontend rebuilt from source, checkout memory limit raised to 80 MB.

Normal traffic (15 shoppers): no order went pending. Every checkout took 0.1-0.5 s in total, so no charge came near
the 1 s limit and the retry job never ran. A trigger is needed.

Trigger tried: `paymentUnreachable` on from about 22:04 to 22:10 IST, then off. Retry-job batches (`processPendingPayments`):

| time (IST) | batch held all slots for | pending | settled |
|---|---|---|---|
| 22:06:12 | 9.1 s | 31 | 0 |
| 22:07:17 | 25.2 s | 39 | 0 |
| 22:10:40 | 28.2 s | 60 | 0 |
| 22:11:10 | 28.5 s | 69 | 0 |
| 22:11:41 | 18.3 s | 71 | 30 |
| 22:11:59 | 0.8 s | 43 | 43 |
| 22:12:06 | 1.2 s | 1 | 1 |

What this shows:
- During the outage each failed charge takes about 0.3 s (the bad gateway address has to fail to resolve), so a batch
  of 30-70 orders holds every payment slot for 9-28 s, with only a 2 s gap between batches.
- After the outage the backlog cleared in about 1.5 minutes: a successful settle (charge, ship, email) costs about 20 ms,
  and at about 0.3 orders/s live traffic can't refill the queue. No lasting snowball yet; an order placed at about
  22:12 was paid straight away.

Next options:
1. Make a gateway failure slow, as real outages are (connection timeouts of seconds, not a fast DNS failure), so holds stay long.
2. Make settling cost more per order while the slots are held.
3. Keep the outage window itself as the incident: checkouts during and just after it are blocked by the retry job.

Chosen (2026-12-16): the retry job now paces its charges, one every 2 s, while still holding every slot.
A backlog of N holds the slots for about 2N s, so after a 5-minute outage live checkouts keep going pending for
several minutes. Not yet run on the laptop.

## Milestone 2 (2026-12-16): the replica reproduces the bug

Bug patch with an 8 s payment wait and paced retries. Production during a `paymentUnreachable` outage (06:36-06:39 IST):
checkouts stalled 5.3-8.0 s before going "payment pending", and kept going pending after the outage ended.

prodproxy run 1 (06:43): production read correctly (p95 8.2 s, p50 0.3 s, "look for contention"), but the replica image
took 6 minutes to build and started after the outage ended, so the replica stayed fast (p95 0.6 s). Lesson: don't depend on
a live outage; replay the recorded dependency failure (in progress: dependency fault replay).

prodproxy run 2 (07:01, image cached, outage on for the first ~2 minutes of the replay):

| span (replica) | count | avg | max |
|---|---|---|---|
| processPendingPayments | 14 | 14.7 s | 57.6 s |
| CheckoutService/PlaceOrder | 72 | 3.4 s | 8.3 s |
| PaymentService/Charge | 163 | 26 ms | 1.2 s |

Replica PlaceOrder p50 8.0 s, p95 8.1 s: every replayed order waited the full 8 s for a payment slot while the retry job held
them all for up to 58 s. Charge itself stays fast (26 ms average): the time goes to waiting for a slot, not to the gateway.
