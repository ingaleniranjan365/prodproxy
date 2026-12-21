I reproduced the production errors locally and fixed them with a change to `main.go`. In local tests the fix cut failures from 13 of 32 requests to 0 without making requests slower. One cleanup is waiting on you (see the end).

## Root cause
The ClickHouse driver keeps idle connections in its pool for up to an hour by default (`ConnMaxLifetime`). Managed ClickHouse sits behind a load balancer that silently forgets TCP connections idle for more than a few minutes. Our service isn't told, so the pool later hands one of these dead connections to a request. What happens next depends on how the load balancer treats the next packet:
- it sends a reset, and the request fails with `connection reset by peer`;
- it closes the connection, and the request fails with `EOF`;
- it drops the packet, and the request hangs until our 10s request deadline, then fails.

The driver checks a pooled connection before reusing it, but that only catches a close or reset that has already arrived. A connection the load balancer forgot without a word passes the check. That fits what you see in production: a handful of failures (only connections that sat idle get hit) every few minutes. It never happens locally because nothing between the service and the local ClickHouse drops idle connections.

## What I changed
In `main.go`, `ConnMaxLifetime` is now set to 1 minute by default, and the new `CH_CONN_MAX_LIFETIME` environment setting can change it. A connection can't have been idle longer than it has existed. So if connections are recycled sooner than the load balancer's idle timeout, the pool can never hand out one that was dropped. The driver already enforces this limit both when it hands a connection out and when it takes one back. There is no extra ping or retry per request. The cost is one reconnect per pooled connection per minute.

## Evidence
I wrote a small proxy that drops connections idle for more than 5s, the way a load balancer does. It runs in five modes: close, reset, and three "silent" modes where it says nothing until the next write and then resets, closes or drops it. I ran bursts of mixed GET/POST requests with 7s pauses between them:

| | Original | Fix (4s lifetime) |
|---|---|---|
| Silent, then reset | 13/32 failed, `connection reset by peer` | 0/32 |
| Silent, then close | 13/32 failed, `read: EOF` | 0/32 |
| Silent, packet dropped | 13/32 failed, each hanging 10.0s | 0/32 |
| Plain close / reset | 0/32 (the driver's check catches these) | 0/32 |

- **Pauses shorter than the lifetime (2.5s, 96 requests):** no failures, so reuse of healthy pooled connections still works.
- **Latency, with the default 1m lifetime and nothing dropping connections:** two runs of 480 requests each. Median 15–16ms with the fix vs 17ms before; worst case 237–248ms vs 376–437ms. Not slower. In the 7s-pause runs, where almost every request had to reconnect, the median stayed at 13–18ms.
- `go vet` and the build both pass.

The one thing I couldn't check is the production load balancer's actual idle timeout. 1 minute is below the usual values (about 4–10 minutes). If yours is shorter, lower `CH_CONN_MAX_LIFETIME` below it.

## Cleanup needed
- **`vendor/`:** I ran `go mod vendor` to read the driver's pool code, and deleting it needs your approval. Please run `rm -rf vendor`. While it's there, a plain `go build` builds from `vendor/` instead of `go.mod`.
- **`_repro/`:** the proxy, load generator and test harness. Keep it if you want to rerun the tests, otherwise delete it.

Nothing is committed.

FIX_STATUS: confirmed