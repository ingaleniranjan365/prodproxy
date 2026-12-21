# What prodproxy knows about lsmdb

1 fixes, 4 current lessons (0 superseded), 35 nodes. Open any node with knowledge_map(node=...).

## Issues (newest working fix of each)

| node | versions | current fix | title |
|---|---|---|---|
| `issue:I0001` | 1 | `fix:2026-12-20-lost-stale-data-after-restarts-unbounded-wal-gro` | Lost/stale data after restarts, unbounded WAL growth |

## Lessons

- `lesson:L0001` Client timestamps are out of order: 'latest' means max timestamp, not last write; every recovery/merge path must compare timestamps.
- `lesson:L0002` The workload final_check (stale/missing) is the decisive signal; latency stayed ~1ms p50 before/after.
- `lesson:L0003` Merge needs >10 segments (~7000 records each); use scale 3 for 480s to exercise it.
- `lesson:L0004` Replica log is appended across runs; grep for 'Recovered'/'Merged' lines to confirm the new paths ran.

## Fixes, newest first

| node | outcome | kind | title |
|---|---|---|---|
| `fix:2026-12-20-lost-stale-data-after-restarts-unbounded-wal-gro` | fixed | durability and restarts | Lost/stale data after restarts, unbounded WAL growth |

## Files changed most often by fixes

- `file:src/main/java/com/lsmdb/LSM.java`: 1
- `file:src/main/java/com/lsmdb/StateLoader.java`: 1
- `file:src/main/java/com/lsmdb/entity/MemTableWrapper.java`: 1
- `file:src/main/java/com/lsmdb/service/FileIOService.java`: 1
- `file:src/main/java/com/lsmdb/service/LSMService.java`: 1
- `file:src/main/java/com/lsmdb/service/MergeService.java`: 1
- `file:src/main/java/com/lsmdb/service/SegmentService.java`: 1
- `file:src/main/java/com/vertx/http/HttpRoutes.java`: 1

## Kinds of bug

- `kind:durability and restarts`: 1
