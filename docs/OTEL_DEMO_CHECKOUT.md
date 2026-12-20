# The Astronomy Shop demo: a coding agent fixes checkout through prodproxy

![prodproxy on the Astronomy Shop](img/prodproxy-otel-demo.svg)

The [OpenTelemetry demo](https://github.com/open-telemetry/opentelemetry-demo) (Astronomy Shop) plays production.
Checkout (Go, gRPC, six downstream services) carries a planted bug: Amazon-style "payment pending" orders, where a
retry job charges pending orders later ([the patch](../examples/otel-demo/bugs/README.md)). After a one-minute
payment outage, checkouts stall for 8 seconds and keep going pending even after the gateway is back.

To run it yourself, see [DEMO.md](DEMO.md).

## The run (16 Dec 2026)

Claude Code (headless, Claude Opus 5.5) got only the ticket and prodproxy over MCP
([`agent-run.sh`](../examples/otel-demo/agent-run.sh)). Its allowed tools were prodproxy, Read, Grep, Glob, Edit,
`git diff` and `git status`. It took 58 turns and 19 minutes.

What it did on its own:
1. **Read production and replayed load against a replica ("before").** It collected production signals, started a
   replica of checkout and replayed production-shaped orders. The first collection found no recorded outage, because
   the demo's Jaeger keeps only about 40 minutes of traces. So it collected again once a fresh outage was recorded
   (payment down for 66 s), and replayed that outage through a fault proxy in front of the replica.
2. **Found the root cause in the replica's traces.** The pending-payment retry job took all 4 payment-gateway slots
   for a whole batch, including the 2 s pause between charges. One batch of 10 orders held every slot for 18.7 s,
   while each charge took 4–325 ms. New checkouts waited the full 8 s for a slot and went pending without ever
   reaching the gateway, which fed the next batch.
3. **Fixed `src/checkout/main.go`.** Each retried charge now takes one slot only for the charge itself.
4. **Rebuilt the replica and replayed the same outage ("after").**

| | p50 | p95 | max |
|---|---|---|---|
| replica before | 310 ms | 8,034 ms | 8,045 ms |
| replica after | 58 ms | 478 ms | 1,102 ms |

Orders that went pending without ever reaching the gateway: 7 before, 0 after.

It also flagged three problems and left them alone:
- pending orders live only in memory, so a restart loses them;
- paid pending orders are never published to Kafka;
- the `app.payment.*` attribute names break the repo's `demo.` prefix rule.

## How the replica works here

1. **Traffic shape from Jaeger:** production's rate and latency for `PlaceOrder`, and per-dependency latency.
2. **Built from source:** the replica is built from `src/checkout` in the demo repo, so a code change is what the
   replica runs.
3. **Real neighbours:** it runs as a container on the demo's network, calling the live cart, catalog, currency,
   shipping, payment and email services.
4. **Real orders:** [`checkout_load.py`](../examples/otel-demo/checkout_load.py) adds 1–3 products to a fresh cart,
   then places a real gRPC order.
5. **Recorded incidents, replayed:** prodproxy finds dependency incidents in production's traces (for example
   `PaymentService/Charge` down for 59 s, every call failing) and replays them through
   [`faultproxy.py`](../prodproxy/faultproxy.py), on the load's clock. A slow build can't miss the outage, and no live
   incident is needed.
6. **Measured:** the replica's traces go to prodproxy's own store, and CONTEXT.md compares the replica with production.

Answers file: [`checkout.answers.yaml`](../examples/otel-demo/checkout.answers.yaml).

## Lessons that shaped prodproxy

- **A live outage is the wrong thing to depend on.** The first replica took 6 minutes to build and started after the
  outage had ended, so it stayed fast. That's why prodproxy replays recorded incidents.
- **Trace retention is short.** The demo's Jaeger forgot the first outage before the agent asked for it. Next:
  prodproxy keeps the incidents it finds in its own store.
