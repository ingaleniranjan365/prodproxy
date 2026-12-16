# Planted bugs for the demo

Patches against the OpenTelemetry demo repo. Applying one puts a production-style bug into
"production" (the running Astronomy Shop) and into the source the replica is built from.

## payment-pending.patch

A feature with a bug in it, the way bugs usually arrive.

The feature (Amazon-style payments):
- Checkout tries to charge the card, but waits for the payment gateway for at most 1 second.
- If the gateway is busy, slow or unreachable, the order is accepted with payment "pending" instead of failing.
  The confirmation page says so; the email goes out once the payment goes through.
- A background job charges pending orders, ships them and sends the confirmation email.

The bug: the background job reserves every payment-gateway slot for its whole batch
("so retries aren't starved by live checkouts") and charges, ships and emails each order in turn
while holding them. It also paces its charges (one every 2 s, so a recovering gateway isn't flooded),
so a batch of N orders holds every slot for about 2N seconds. Live checkouts can't get a slot, hit the 1 second limit, and go pending too,
so the next batch is bigger and holds the slots longer. Under peak load it snowballs (a retry storm).

The trigger: a short payment-gateway outage, using the demo's own `paymentUnreachable` flag (flagd UI at
http://localhost:8080/feature/). Turn it on for about a minute, then off. Orders taken during the outage pile up as
pending; when the gateway is back, the retry job takes every slot to work through them, live checkouts time out and go
pending, and the queue refills. The outage is over but checkout takes minutes to recover: a metastable failure.
With a backlog of 70 and about 0.3 orders/s of live traffic, each batch holds the slots for about 2 s per order, so
holds of roughly 140 s, 84 s, 50 s, 30 s... and live checkouts go "payment pending" for several minutes after the outage.

Symptoms in production: checkouts slow to about 1 s more than usual, more and more orders "payment pending",
confirmation emails arriving late. Mirrors a background job holding pooled connections (HikariCP) so API requests queue.

It touches `pb/demo.proto` (new `OrderResult.payment_status`), checkout (Go), the generated Go and TypeScript
code, and the frontend confirmation page.

## Apply

Checkout built from source needs more memory than the demo's 20 MB limit (the release image fits, the source build gets OOM-killed).
Raise it once in the demo's compose.yaml, in the checkout section only:

```
sed -i '' '/^  checkout:/,/^  [a-z]/{s/memory: 20M/memory: 80M/;s/GOMEMLIMIT=16MiB/GOMEMLIMIT=64MiB/;}' compose.yaml
```

Build checkout and frontend one at a time with `--no-deps`. `up --build checkout frontend` also rebuilds every service
they depend on (the whole shop, including the Java ad service), which runs a 16 GB laptop out of memory.

```
cd ../opentelemetry-demo
git apply ../prodproxy/examples/otel-demo/bugs/payment-pending.patch
C="podman compose --env-file .env --env-file .env.override -f compose.yaml -f compose.observability.yaml -f compose.extras.yaml"
$C build checkout && $C up -d --no-deps --no-build checkout
$C build frontend && $C up -d --no-deps --no-build frontend
```

Peak load makes it visible: raise the load generator's users in its UI (http://localhost:8080/loadgen/).

Undo: `git apply -R` with the same patch, then the same build and up commands.
