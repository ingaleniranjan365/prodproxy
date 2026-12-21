# What prodproxy knows about rdfailover

1 fixes, 3 current lessons (0 superseded), 12 nodes. Open any node with knowledge_map(node=...).

## Issues (newest working fix of each)

| node | versions | current fix | title |
|---|---|---|---|
| `issue:I0001` | 1 | `fix:2026-12-21-readonly-writes-after-managed-redis-failover` | READONLY writes after managed Redis failover |

## Lessons

- `lesson:L0001` Errors last through the endpoint DNS lag, so plain reconnectOnError (reconnecting to the same endpoint) would loop on the demoted node for 90s; you have to follow ROLE's master address.
- `lesson:L0002` The stand-in's replica reports a reachable master_host:master_port (127.0.0.1:6431/6432).
- `lesson:L0003` replica_logs returned nothing; read .prodproxy/mcp/replica.log directly.

## Fixes, newest first

| node | outcome | kind | title |
|---|---|---|---|
| `fix:2026-12-21-readonly-writes-after-managed-redis-failover` | fixed | durability and restarts | READONLY writes after managed Redis failover |

## Files changed most often by fixes

- `file:server.js`: 1

## Kinds of bug

- `kind:durability and restarts`: 1
