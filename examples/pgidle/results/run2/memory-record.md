# Dead idle clients handed out after a network idle timeout

2026-12-20 · outcome: fixed · kind: configuration and pools · commit 2a5850fb

## Task

Users get 'Connection terminated unexpectedly' errors from the accounts API after quiet periods; most requests are fine. Issue brianc/node-postgres#2112.

## How it was reproduced

replay production's bursts and gaps through a fault proxy with idle_timeout_s 5

## Root cause

The pool hands out idle clients without checking them. A load balancer or NAT that forgets idle connections (or a frozen process) leaves them dead, and the first query on each fails with 'Connection terminated unexpectedly'.

## Fix

pg-pool checks a client that sat idle longer than validateIdleAfterMillis with SELECT 1 before handing it out; if the check fails, it discards the client and serves the caller from another or a new one.

## Evidence

```json
{
 "before": {
  "requests": 415,
  "ok": 408,
  "error_rate": 0.017,
  "latency_ms": {
   "p50": 2,
   "p95": 3,
   "max": 21
  },
  "target_rps": 4.952,
  "code": "1428170c06d7",
  "window_ns": [
   1797764479175903335,
   1797764561392800748
  ]
 },
 "after": {
  "requests": 415,
  "ok": 415,
  "error_rate": 0.0,
  "latency_ms": {
   "p50": 2,
   "p95": 3,
   "max": 18
  },
  "target_rps": 4.952,
  "code": "f612caca5bc7",
  "window_ns": [
   1797764562662009631,
   1797764644881463369
  ]
 },
 "production": {
  "events": 729,
  "error_rate": 0.0274,
  "latency_ms": {
   "p50": 1.9,
   "p95": 4.1,
   "max": 24.6
  },
  "mean_rps": 4.952
 }
}
```

## Lessons

- Errors cluster at the start of each burst after a gap longer than the network's idle timeout

## Code

- `packages/pg-pool/index.js`
