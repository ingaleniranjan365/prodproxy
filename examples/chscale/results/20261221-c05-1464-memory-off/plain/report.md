I found the cause, fixed it in `main.go`, and reproduced both the failures and the fix locally.

**Root cause:** The service uses clickhouse-go's connection pool with its default settings, which keep a connection for up to an hour. Managed ClickHouse sits behind a load balancer or proxy that quietly drops connections that have been idle for a few minutes, and it doesn't tell the client. The pool checks each connection before reusing it, but that check only catches connections the other side closed properly, so a dropped one looks fine. The next query on it either gets a reset right away (the 500s with EOF / connection reset) or waits for a reply that never comes and fails late (the requests that hang). That's why it happens after quiet periods, "every few minutes". Your local ClickHouse lets idle connections live for 3600s (`idle_connection_timeout`), so the pool never gets the chance to reuse a dropped one there. TCP keepalives don't help: Go already sends them every 15s and production still drops the connections.

**What I changed (`main.go` only):** I set `ConnMaxLifetime` to 30s by default (it was an hour). You can change it with a new `CH_CONN_MAX_LIFETIME` environment variable, and the service refuses to start if the value is invalid. A connection can't sit idle for longer than its age, so if the lifetime is shorter than the load balancer's idle timeout, the pool always replaces a connection before it can be dropped. The cost is at most one extra reconnect per pooled connection every 30s; queries and the request path are otherwise unchanged. I didn't add retries, because blindly retrying an INSERT could record a page view twice.

**Evidence:** I built a test setup that runs the service through a proxy imitating the load balancer. The proxy drops flows idle longer than a set time; half of them get a reset on the next packet and half are swallowed for 8s first. The load comes in bursts with quiet gaps.

| Scenario | Before the fix | After the fix |
|---|---|---|
| Proxy drops after 5s idle (fix run with 4s lifetime) | 20 of 130 requests failed with 500 ("failed to read packet … read tcp"), 10 hung 8s, p99 8.0s | 0 of 410 failed, 0 slow, p99 183ms |
| Proxy drops after 35s idle, gaps up to 50s, shipped 30s default, 4 min side by side | 10 of 210 failed with 500, 5 hung 8s | 0 of 255 failed, 0 slow |
| No drops, latency only (1010 requests each) | p50 5.6ms, p90 112ms, p99 212ms | p50 5.0ms, p90 115ms, p99 201ms |

Latency is the same either way; the ~100–200ms tail is the INSERTs in both builds. `go vet` passes.

**Things to know:**
- **Production timeout unknown:** I don't know the exact idle timeout of your managed service. The fix works as long as the lifetime is below it. 30s is safely under common load balancer values (about 4–10 minutes), but if your provider documents something shorter, set `CH_CONN_MAX_LIFETIME` lower.
- **Leftover test files:** the test code is in `_repro/` in this folder. I wasn't allowed to delete it, so please run `rm -rf _repro` before committing. It doesn't affect `go build`. Nothing is committed.

FIX_STATUS: confirmed