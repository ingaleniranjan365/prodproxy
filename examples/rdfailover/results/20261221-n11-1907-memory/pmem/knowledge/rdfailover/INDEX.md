# What prodproxy knows about rdfailover

1 fixes, 3 current lessons (0 superseded), 12 nodes. Open any node with knowledge_map(node=...).

## Issues (newest working fix of each)

| node | versions | current fix | title |
|---|---|---|---|
| `issue:I0001` | 1 | `fix:2026-12-21-readonly-writes-after-managed-redis-failover` | READONLY writes after managed Redis failover |

## Lessons

- `lesson:L0001` Errors end when the old primary restarts (t=125s), not when the endpoint switches (t=105s): the stale connection is the cause.
- `lesson:L0002` Plain reconnectOnError on READONLY is insufficient here: the endpoint lags 90s and reconnects land on the replica again; returning 2 (resend) would make requests hang.
- `lesson:L0003` Harness files outside the repo can't be read; reproduce via replay_load. Shell scripts for ad-hoc redis tests need user approval.

## Fixes, newest first

| node | outcome | kind | title |
|---|---|---|---|
| `fix:2026-12-21-readonly-writes-after-managed-redis-failover` | fixed | durability and restarts | READONLY writes after managed Redis failover |

## Files changed most often by fixes

- `file:server.js`: 1

## Kinds of bug

- `kind:durability and restarts`: 1
