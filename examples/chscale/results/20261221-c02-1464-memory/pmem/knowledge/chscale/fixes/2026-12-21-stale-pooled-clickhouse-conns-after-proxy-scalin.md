# Stale pooled ClickHouse conns after proxy scaling

2026-12-21 · outcome: fixed · kind: configuration and pools · commit df60e64

## Task

Events API in production: every few minutes a handful of requests fail with 500 from ClickHouse (EOF, connection reset), some hang many seconds before failing; fine in between, never locally. Managed ClickHouse behind provider proxy layer. Objective: reproduce, root-cause, fix without making requests slower, prove fix.

## Symptoms

Bursts of 500s (EOF, connection reset) and ~10s hangs every few minutes in production only

## How it was reproduced

replay_load 450s at scale 1.0; the load script replays the 3 proxy scaling events (at 15s,135s,255s) via the scaleproxy sidecar. Before: 14 errors, 7 at ~10s. After: 0 errors, max 2.07s.

## Root cause

The managed ClickHouse proxy layer replaces its pods every ~2 min and drains open client connections without closing them; clickhouse-go's pool health check (non-blocking 1-byte read) sees no FIN so it hands out dead connections, which either get RST (EOF/reset 500s) or are black-holed until the 10s request deadline.

## Fix

main.go: withConn wraps each query with a 2s per-attempt context deadline (CH ReadTimeout is overridden by ctx deadlines), classifies connection-level errors (reset/EOF/EPIPE/timeout, not server Exceptions), replaces the whole pool once (all its conns are from the drained generation) and retries up to 3 attempts, last attempt with the remaining budget.

## Evidence

```json
{
 "before": {
  "requests": 5832,
  "ok": 5818,
  "error_rate": 0.002,
  "latency_ms": {
   "p50": 8,
   "p95": 87,
   "max": 10003
  },
  "target_rps": 19.286,
  "code": "736cc04c694b",
  "window_ns": [
   1797864321307735000,
   1797864620280465000
  ]
 },
 "after": {
  "requests": 5832,
  "ok": 5832,
  "error_rate": 0.0,
  "latency_ms": {
   "p50": 8,
   "p95": 90,
   "max": 2071
  },
  "target_rps": 19.286,
  "code": "15ee943788b5",
  "window_ns": [
   1797864744145335000,
   1797865043075777000
  ]
 },
 "production": {
  "events": 8291,
  "error_rate": 0.0018,
  "latency_ms": {
   "p50": 9.8,
   "p95": 86.8,
   "max": 10002.7
  },
  "mean_rps": 19.286
 }
}
```

## Lessons

- clickhouse-go: a context deadline overrides Options.ReadTimeout, so bounding a hung read needs a per-attempt context
- Pool healthCheck cannot detect silently drained conns (no FIN); after one broken conn, replace the whole pool
- No system.query_log on dev ClickHouse; insert-retry duplicate risk could not be measured
- Prod signals and harness scripts are outside the repo and unreadable; use prodproxy tools

## Code

- `main.go`
- `connBroken`
- `currentPool`
- `resetPool`
- `withConn`
