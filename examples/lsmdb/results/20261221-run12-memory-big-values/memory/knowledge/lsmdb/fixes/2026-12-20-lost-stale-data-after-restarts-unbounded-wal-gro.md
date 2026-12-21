# Lost/stale data after restarts, unbounded WAL growth

2026-12-20 · outcome: fixed · kind: durability and restarts · commit 8e37f63

## Task

LSM-DB in production: some reads come back stale (older version than acknowledged) or empty (404 for acknowledged key), and disk usage keeps growing. Objective: reproduce, root-cause, fix without slowing it down, prove the fix.

## Symptoms

Stale reads and 404s for acknowledged keys, mostly after SIGTERM/SIGKILL restarts; disk grows (WAL 70MB vs 32MB segments).

## How it was reproduced

replay_load 240s scale 1 with answers' RESTARTS rolling@0.45,kill@0.75: before = final_check stale 1533 / missing 4001 of 13873. Merge only triggers at >10 segments: run 480s at scale 3 to reach 11 segments, wait for the minute cron.

## Root cause

Startup WAL replay read a fixed 30000-record tail with readFully; when the WAL was shorter it threw EOFException and the whole unflushed memtable was dropped (missing/stale reads). The WAL was never truncated (disk growth). Also: memtable swap raced with concurrent puts (writes landed in an already-flushed table), merge assumed sorted keys and compared segment indices as strings (older versions could win), HTTP acked writes before the WAL append ran, and segment numbering was racy between flush and merge.

## Fix

WAL rotated per memtable (wal -> wal-flushing-segment-N under an exclusive lock), deleted once segment+index are fsynced; startup replays all WAL files fully, keeps max timestamp vs segments, flushes to a segment and deletes them. Writes do WAL+put synchronously under a shared lock before ack; per-key atomic max-timestamp merge. Merge rewritten: max timestamp per id, buffered I/O, numbered+snapshotted with flushes paused, identity removal. Atomic config/index writes, orphan cleanup, synchronized getNewSegment, 500 instead of crash in failure handler.

## Evidence

```json
{
 "before": {
  "requests": 24001,
  "ok": 22728,
  "error_rate": 0.053,
  "latency_ms": {
   "p50": 1,
   "p95": 2,
   "max": 116
  },
  "target_rps": 100.002
 },
 "after": {
  "requests": 24001,
  "ok": 23497,
  "error_rate": 0.021,
  "latency_ms": {
   "p50": 1,
   "p95": 2,
   "max": 108
  },
  "target_rps": 100.002
 },
 "after-merge-3x": {
  "requests": 144000,
  "ok": 142220,
  "error_rate": 0.012,
  "latency_ms": {
   "p50": 1,
   "p95": 1,
   "max": 26
  },
  "target_rps": 300.006
 },
 "after-postmerge-3x": {
  "requests": 144001,
  "ok": 142298,
  "error_rate": 0.012,
  "latency_ms": {
   "p50": 1,
   "p95": 1,
   "max": 37
  },
  "target_rps": 300.006
 },
 "production": {
  "events": 50000,
  "error_rate": 0.0,
  "latency_ms": {
   "p50": 1.11,
   "p95": 1.68,
   "max": 354.51
  },
  "mean_rps": 100.002
 }
}
```

## Lessons

- Client timestamps are out of order: 'latest' means max timestamp, not last write; every recovery/merge path must compare timestamps.
- The workload final_check (stale/missing) is the decisive signal; latency stayed ~1ms p50 before/after.
- Merge needs >10 segments (~7000 records each); use scale 3 for 480s to exercise it.
- Replica log is appended across runs; grep for 'Recovered'/'Merged' lines to confirm the new paths ran.

## Code

- `src/main/java/com/lsmdb/LSM.java`
- `src/main/java/com/lsmdb/StateLoader.java`
- `src/main/java/com/lsmdb/entity/MemTableWrapper.java`
- `src/main/java/com/lsmdb/service/FileIOService.java`
- `src/main/java/com/lsmdb/service/LSMService.java`
- `src/main/java/com/lsmdb/service/MergeService.java`
- `src/main/java/com/lsmdb/service/SegmentService.java`
- `src/main/java/com/vertx/http/HttpRoutes.java`
- `FileIOService.rotateWal`
- `LSMService.merge`
- `MemTableWrapper.persist`
- `MemTableWrapper.recover`
- `MemTableWrapper.update`
- `MergeService.merge`
- `SegmentService.getNewSegment`
- `StateLoader.getIndices`
- `StateLoader.replayWal`
