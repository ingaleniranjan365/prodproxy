# Planted bugs for the demo

Patches against the OpenTelemetry demo repo. Applying one puts a production-style bug into
"production" (the running Astronomy Shop) and into the source the replica is built from.

| Patch | Symptom | Mirrors |
|---|---|---|
| `payment-permits.patch` | Some checkouts take seconds longer; time is lost before the payment call, not inside it | A background job holding pooled connections (HikariCP) so API requests queue |

Apply, then rebuild the shop's checkout:

```
cd ../opentelemetry-demo
git apply ../prodproxy/examples/otel-demo/bugs/payment-permits.patch
podman compose --env-file .env --env-file .env.override -f compose.yaml -f compose.observability.yaml -f compose.extras.yaml up -d --build checkout
```

Undo: `git apply -R ../prodproxy/examples/otel-demo/bugs/payment-permits.patch`, then the same `up -d --build checkout`.
