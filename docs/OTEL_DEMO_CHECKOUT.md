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


## Reproduce from recorded signals: no live outage needed (2026-12-16)

The first replica run missed the bug: the replica took 6 minutes to build and started after the live outage had ended.
prodproxy shouldn't depend on an incident happening while it runs, so it now replays recorded dependency incidents.

1. **Incident profile from production traces.** `collect` reads every client call checkout made in the window, whatever
   the root span (background jobs included), and for each dependency computes per-30 s calls, error rate and latency,
   a healthy baseline, and incidents: runs where the dependency was down (most calls failed) or slow. CONTEXT.md lists
   them under "Downstream incidents in production". On the traces from the 15 Dec outage it finds:
   `oteldemo.PaymentService/Charge was down from 16:36:13 to 16:41:42 UTC (~329 s, 762/762 calls failed): name resolver error`.
2. **Fault proxy.** `prodproxy/faultproxy.py` runs on the host in front of a dependency (here payment; the replica's
   `PAYMENT_ADDR` points at it). It forwards normally, except during a scheduled phase: `down` closes existing connections
   and closes new ones as they arrive (gRPC sees UNAVAILABLE), `slow` delays traffic.
3. **Schedule on the load's clock.** `schedule: from_production` turns the recorded incident into a phase that starts
   `start_after_s` into the replay and lasts the recorded duration, capped to `max_share` of the replay so recovery is
   visible. The clock starts when the load starts, so build time doesn't matter. The harness log records each phase.

Run on the laptop (the shop running, no flag changes):

```
cd ~/portfolio/prodproxy && git pull -q && uv sync -q
uv run prodproxy run --answers examples/otel-demo/checkout.answers.yaml --out .prodproxy/bug --duration 240
```

The MCP tools do the same: `start_replica` starts the fault proxy, `replay_load` replays the incident during its load.

Notes:
- The incident must still be in Jaeger: its in-memory store forgets on restart. `incident_lookback` (default 6h here) sets how far back to look.
- After a long `down` phase, gRPC clients reconnect with exponential backoff, so the replica can keep failing for a
  little while after the phase ends, as real clients do after an outage.

## Recorded-incident replay, first run on the laptop (2026-12-16)

No live outage. prodproxy found the incidents in the recorded traces:
- `PaymentService/Charge` down 01:34:22-01:35:21 UTC (~59 s, 30/30 calls failed, "name resolver error: produced zero addresses");
- two slow stretches afterwards (~96 ms and ~660 ms calls).

It replayed the outage through the fault proxy in front of the replica (`PAYMENT_ADDR=host.containers.internal:15051`):
"down from +20 s for 59 s of load", with the up -> down and down -> up switches in the harness log. The proxy and
`{podman_port:payment:50051}` worked from the replica container on Podman.

## Milestone 3 (2026-12-16): a coding agent fixes it through prodproxy

Claude Code (headless, Claude Opus 5.5) got only the ticket and prodproxy over MCP (`examples/otel-demo/agent-run.sh`).
Allowed tools: prodproxy, Read, Grep, Glob, Edit, `git diff`, `git status`. 58 turns, 19 minutes.

What it did on its own:
1. Collected production signals, started the replica, replayed load ("before"). The first collection had no recorded
   outage (the demo's Jaeger keeps only ~25,000 traces, about 40 minutes), so it re-collected once a fresh outage was in
   Jaeger (payment down 02:18:41-02:19:47 UTC, 66 s) and replayed that outage in front of the replica.
2. Root cause from the replica traces: the pending-payment retry job took all 4 payment-gateway slots for a whole batch,
   including the 2 s pause between charges; one batch of 10 orders held every slot for 18.7 s while each charge took
   4-325 ms. New checkouts waited the full 8 s for a slot and went pending without contacting the gateway, feeding the
   next batch.
3. Fixed `src/checkout/main.go`: each retried charge takes one slot only for the charge.
4. Rebuilt the replica and replayed the same outage ("after").

| | p50 | p95 | max |
|---|---|---|---|
| replica before | 310 ms | 8034 ms | 8045 ms |
| replica after | 58 ms | 478 ms | 1102 ms |

Orders pending without ever contacting the gateway: 7 before, 0 after. It also flagged, without changing them: pending orders
live only in memory (lost on restart), paid pending orders are never published to Kafka, and the `app.payment.*` attribute
names break the repo's `demo.` prefix rule.

To fix in prodproxy: keep incidents found in production traces in prodproxy's own store, so short trace retention can't lose them.
