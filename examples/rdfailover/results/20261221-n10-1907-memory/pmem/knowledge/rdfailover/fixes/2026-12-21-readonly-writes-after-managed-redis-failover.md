# READONLY writes after managed Redis failover

2026-12-21 · outcome: fixed · kind: durability and restarts · commit 7c4e6cd

## Task

During Redis maintenance (managed failover) in production, POST /carts/:id/items/:item fails with 500 'READONLY You can't write against a read only replica.' for minutes until it clears on its own. Locally fine. Objective: reproduce, root-cause, fix without making requests slower, prove the fix.

## Symptoms

POST /carts/:id/items/:item 500 READONLY for ~110s during engine-upgrade maintenance

## How it was reproduced

replay_load 460s at scale 1 with the answers file's workload. It replays the failover at t=15s, 90s endpoint lag and the old primary's restart at t=125s. Before: 1492 READONLY 500s from 15.1s to 124.9s.

## Root cause

ioredis keeps its single TCP connection to the old primary after a failover demotes it to a replica, and the primary endpoint DNS keeps naming the old node for ~90s, so all writes get READONLY until the old node restarts and drops the connection.

## Fix

On a READONLY reply, server.js asks a fresh endpoint connection for ROLE. If that node is a replica, it follows the replica's reported master_host:master_port, checks that node is master, switches the shared client there and retries the command (safe, because a READONLY command is never applied). Discovery is shared across concurrent requests; a direct node client falls back to the endpoint if it drops.

## Evidence

```json
{
 "before": {
  "requests": 4928,
  "ok": 3436,
  "error_rate": 0.303,
  "latency_ms": {
   "p50": 2,
   "p95": 4,
   "max": 199
  },
  "target_rps": 19.255,
  "code": "8cd860ad0af5",
  "window_ns": [
   1797848003675242000,
   1797848261893371000
  ]
 },
 "after": {
  "requests": 8776,
  "ok": 8776,
  "error_rate": 0.0,
  "latency_ms": {
   "p50": 1,
   "p95": 2,
   "max": 149
  },
  "target_rps": 19.255,
  "code": "b4978727203f",
  "window_ns": [
   1797848326421407000,
   1797848786988720000
  ]
 },
 "production": {
  "events": 8790,
  "error_rate": 0.1699,
  "latency_ms": {
   "p50": 1.9,
   "p95": 2.9,
   "max": 198.3
  },
  "mean_rps": 19.255
 }
}
```

## Lessons

- Errors last through the endpoint DNS lag, so plain reconnectOnError (reconnecting to the same endpoint) would loop on the demoted node for 90s; you have to follow ROLE's master address.
- The stand-in's replica reports a reachable master_host:master_port (127.0.0.1:6431/6432).
- replica_logs returned nothing; read .prodproxy/mcp/replica.log directly.

## Code

- `server.js`
- `findPrimary`
- `onPrimary`
- `probe`
- `switchToPrimary`
