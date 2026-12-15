# Planted bugs for the demo

Patches against the OpenTelemetry demo repo. Applying one puts a production-style bug into
"production" (the running Astronomy Shop) and into the source the replica is built from.

| Patch | Symptom | Mirrors |
|---|---|---|
| `order-slots.patch` | Some checkouts take seconds longer; the time is lost at the start of PlaceOrder, before any downstream call | A background job that takes every pooled slot, then makes one slow downstream call per recent order (calls in a loop), so API requests queue (HikariCP incident) |

Apply, then rebuild the shop's checkout:

```
cd ../opentelemetry-demo
git apply ../prodproxy/examples/otel-demo/bugs/order-slots.patch
podman compose --env-file .env --env-file .env.override -f compose.yaml -f compose.observability.yaml -f compose.extras.yaml up -d --build checkout
```

Undo: `git apply -R ../prodproxy/examples/otel-demo/bugs/order-slots.patch`, then the same `up -d --build checkout`.
