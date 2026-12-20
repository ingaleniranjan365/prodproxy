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
  "requests": 443,
  "ok": 433,
  "error_rate": 0.023,
  "latency_ms": {
   "p50": 2,
   "p95": 5,
   "max": 26
  },
  "target_rps": 4.947,
  "code": "1428170c06d7",
  "window_ns": [
   1797764125200833702,
   1797764207770778663
  ]
 },
 "after": {
  "requests": 443,
  "ok": 443,
  "error_rate": 0.0,
  "latency_ms": {
   "p50": 2,
   "p95": 5,
   "max": 19
  },
  "target_rps": 4.947,
  "code": "f612caca5bc7",
  "window_ns": [
   1797764209483327692,
   1797764292031065824
  ]
 },
 "production": {
  "events": 733,
  "error_rate": 0.0246,
  "latency_ms": {
   "p50": 1.7,
   "p95": 3.0,
   "max": 26.7
  },
  "mean_rps": 4.947
 }
}
```

## Lessons

- Errors cluster at the start of each burst after a gap longer than the network's idle timeout

## Code

- `packages/pg-pool/index.js`
