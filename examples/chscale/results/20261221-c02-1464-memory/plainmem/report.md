I found the cause, reproduced it locally, and fixed it with one connection-pool setting in `main.go`. In tests the failures and hangs are gone and request latency is unchanged.

**Root cause:** Managed ClickHouse sits behind a load balancer or proxy that quietly drops TCP connections after a few minutes of inactivity. The ClickHouse driver keeps up to 5 idle connections and reuses them for up to an hour (`ConnMaxLifetime` defaults to 1h). Before reusing one, it only checks whether the other side visibly closed it. A connection the proxy dropped silently passes that check. So after any quiet period, the first requests go out on dead connections:
- If the proxy rejects them, you get EOF or `connection reset by peer`.
- If it simply never answers, the request hangs until the 10s request timeout.

TCP keepalives, which the driver already sends every 15s, don't stop this. Locally there's no proxy in between, so it never happens.

**What I changed:**
- **`main.go`:** set `ConnMaxLifetime` from a new `CH_CONN_MAX_LIFETIME` setting, default `1m`. A connection can't be idle for longer than it has existed, and the driver discards over-age connections locally (no network round trip) before handing them out. So a connection the proxy might have dropped is never reused. The cost is one reconnect per pooled connection per minute. There's a comment in the code explaining this.
- **`README.md`:** documented the setting, which must stay below the idle timeout of whatever sits in front of ClickHouse.
- `go.mod` is unchanged.

**Evidence:** I tested with a proxy in front of the dev ClickHouse that does what a load balancer does: it silently drops connections idle longer than a set time, then either resets the next request or never answers it. The test runs the real service binary through it with bursts of 200 requests, idle gaps in between, and a 1-in-4 mix of POST and GET.

| Setup | Failures | Requests hitting dropped connections | Slowest request |
|---|---|---|---|
| Original code, 20s proxy timeout | 15 of 800 (5 after every idle gap) | 15 | 10.0s |
| Fixed, lifetime 15s, 20s proxy timeout | 0 of 800 | 0 | 224ms |
| Fixed, default 1m, 70s proxy timeout | 0 of 800 | 0 | 279ms |

- The original code produced exactly the production errors: `connection reset by peer`, `read: EOF`, and `context deadline exceeded` / `i/o timeout` after 10s.
- **Latency:** 2000 requests each, no proxy, long enough for the 1-minute reconnects to happen. Old build: p50 9.18ms, p99 216ms. Fixed build: p50 8.67ms, p99 217ms. Neither had failures. The ~210ms p90 is the INSERTs and is the same in both.

**Before you deploy:**
- Production's actual idle timeout is unknown to me. The 1m default protects against any timeout over a minute, which covers common cloud load balancers (roughly 4–10 minutes). If yours is shorter, lower `CH_CONN_MAX_LIFETIME`.
- Two leftovers need deleting, which I couldn't do without approval: `vendor/` (I created it while reading the driver source) and `.scratch/` (the test proxy and harness). A plain `go build` still works with `vendor/` present, but remove both with `rm -rf vendor .scratch`.
- Nothing is committed.

FIX_STATUS: confirmed