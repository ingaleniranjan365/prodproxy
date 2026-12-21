# What prodproxy knows about lsmdb

2 fixes, 8 current lessons (0 superseded), 49 nodes. Open any node with knowledge_map(node=...).

## Issues (newest working fix of each)

| node | versions | current fix | title |
|---|---|---|---|
| `issue:I0002` | 1 | `fix:2026-12-20-large-frames-1000-bytes-acked-200-but-never-stor` | Large frames (>1000 bytes) acked 200 but never stored |
| `issue:I0001` | 1 | `fix:2026-12-20-lost-stale-data-after-restarts-unbounded-wal-gro` | Lost/stale data after restarts, unbounded WAL growth |

## Lessons

- `lesson:L0001` Client timestamps are out of order: 'latest' means max timestamp, not last write; every recovery/merge path must compare timestamps.
- `lesson:L0002` The workload final_check (stale/missing) is the decisive signal; latency stayed ~1ms p50 before/after.
- `lesson:L0003` Merge needs >10 segments (~7000 records each); use scale 3 for 480s to exercise it.
- `lesson:L0004` Replica log is appended across runs; grep for 'Recovered'/'Merged' lines to confirm the new paths ran.
- `lesson:L0005` Production payload p99 is ~3KB; the WAL used to cap payloads at 1000 bytes.
- `lesson:L0006` HttpHandler used to ack writes before they ran: any exception in the async write path turned into a silent lost write with a 200.
- `lesson:L0007` When probing by hand, send Content-Type: application/json; the form content-type makes BodyHandler return 400 for bodies over 1KB.
- `lesson:L0008` With fewer than 30000 WAL slots, the old StateLoader threw EOFException and dropped the whole memtable on restart.

## Fixes, newest first

| node | outcome | kind | title |
|---|---|---|---|
| `fix:2026-12-20-large-frames-1000-bytes-acked-200-but-never-stor` | fixed | input size or shape | Large frames (>1000 bytes) acked 200 but never stored |
| `fix:2026-12-20-lost-stale-data-after-restarts-unbounded-wal-gro` | fixed | durability and restarts | Lost/stale data after restarts, unbounded WAL growth |

## Files changed most often by fixes

- `file:src/main/java/com/lsmdb/StateLoader.java`: 2
- `file:src/main/java/com/lsmdb/entity/MemTableWrapper.java`: 2
- `file:src/main/java/com/lsmdb/service/FileIOService.java`: 2
- `file:src/main/java/com/lsmdb/service/SegmentService.java`: 2
- `file:src/main/java/com/vertx/http/HttpRoutes.java`: 2
- `file:src/main/java/com/lsmdb/LSM.java`: 1
- `file:src/main/java/com/lsmdb/service/LSMService.java`: 1
- `file:src/main/java/com/lsmdb/service/MergeService.java`: 1
- `file:.knowledge/`: 1
- `file:src/main/java/com/vertx/http/HttpHandler.java`: 1

## Kinds of bug

- `kind:durability and restarts`: 1
- `kind:input size or shape`: 1
