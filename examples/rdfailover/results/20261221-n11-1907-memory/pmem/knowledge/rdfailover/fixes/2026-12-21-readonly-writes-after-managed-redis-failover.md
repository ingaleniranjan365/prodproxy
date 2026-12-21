# READONLY writes after managed Redis failover

2026-12-21 · outcome: fixed · kind: durability and restarts · commit fc1e5a4

## Task

During Redis maintenance in production, POST /carts/:id/items/:item fails with 500 'READONLY You can't write against a read only replica.' for minutes until it clears on its own. Locally fine. Objective: reproduce, root-cause, fix without making requests slower, prove the fix.

## How it was reproduced

replay_load duration_s=450 scale 1.0: workload replays failover at t=15s, endpoint lag 90s, old primary restart at t=125s. Before: 1492 failed writes t=15.1..124.9s.

## Root cause

After a maintenance failover the old primary is demoted to a replica but keeps the client's TCP connection open, so ioredis keeps sending writes to it (READONLY) until that node restarts ~110s later; reconnecting via the primary endpoint alone doesn't help for the first ~90s because the endpoint still names the old node.

## Fix

server.js: writes go through write(), which on READONLY asks the connected node ROLE, connects directly to its reported primary (single-flight), drops the stale connection and retries that single command once; falls back to reconnecting through the endpoint if ROLE gives nothing, and returns to the endpoint if the pinned primary connection ends. hincrby and expire are retried separately so a retry never double-applies a write.

## Evidence

```json
{
 "before": {
  "requests": 3987,
  "ok": 2495,
  "error_rate": 0.374,
  "latency_ms": {
   "p50": 2,
   "p95": 4,
   "max": 48
  },
  "target_rps": 19.309,
  "code": "6bd4e320d685",
  "window_ns": [
   1797849291314250000,
   1797849499864480000
  ]
 },
 "after": {
  "requests": 3987,
  "ok": 3987,
  "error_rate": 0.0,
  "latency_ms": {
   "p50": 2,
   "p95": 3,
   "max": 33
  },
  "target_rps": 19.309,
  "code": "321ded6bb55d",
  "window_ns": [
   1797849565724251000,
   1797849774361495000
  ]
 },
 "production": {
  "events": 8300,
  "error_rate": 0.1799,
  "latency_ms": {
   "p50": 1.9,
   "p95": 2.9,
   "max": 198.3
  },
  "mean_rps": 19.309
 }
}
```

## Lessons

- Errors end when the old primary restarts (t=125s), not when the endpoint switches (t=105s): the stale connection is the cause.
- Plain reconnectOnError on READONLY is insufficient here: the endpoint lags 90s and reconnects land on the replica again; returning 2 (resend) would make requests hang.
- Harness files outside the repo can't be read; reproduce via replay_load. Shell scripts for ad-hoc redis tests need user approval.

## Code

- `server.js`
- `connectEndpoint`
- `connectPinned`
- `followPrimary`
- `write`
